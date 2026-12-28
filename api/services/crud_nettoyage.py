"""
Cohérence des données quand une entité disparaît.

Les fonctions de détachement modifient la session sans valider : l'appelant supprime l'entité puis fait le commit.
Ce module ne dépend que des modèles (crud, crud_conflits et crud_personnages peuvent l'importer).

- Civilisation : alliances (le chef de file est remplacé, ou l'alliance dissoute), invitations, guerres, civilisations
  dirigées, livres, résidences des personnages.
- Religion : guerres de religion.
- Ville / quartier : religions, magasins, résidences des personnages.
- Magasin : articles de son catalogue (supprimés avec lui par crud ; rattrapés ici au démarrage).
- Zone commerciale, ville, utilisateur : jours de marché, foires et fermes (crud_marches, crud_fermes ; rattrapés ici).
- Ville, personnage, utilisateur : événements du calendrier et inscriptions (l'organisateur disparu garde son nom).
- Personnage : liens de parenté, tête de sa maison ; civilisation : rattachement des maisons nobles.
- Élections (crud_elections) : les scrutins disparaissent avec leur civilisation, religion ou alliance ; les postes de
  gouvernement avec leur civilisation ou leur ville. Un personnage supprimé libère ses postes, et ses candidatures
  gardent son nom ; une religion supprimée efface la foi de ses fidèles.
- Journal : messages signés par des personnages, liens du journal (table journauxliens, voir crud_livres), co-auteurs.
- Livre, journal : retirés des recueils (recueils.py) ; un compte supprimé emporte ses recueils privés.
- Livre : ses chapitres et ses co-auteurs (supprimés avec lui par crud ; rattrapés ici au démarrage).
- Livre, civilisation, religion, commerce, alliance, guerre, personnage : liens des livres (table livresliens, voir crud_livres),
  et des journaux pour ces entités (table journauxliens).
- Utilisateur : adhésions, comptes liés, sessions, personnages ; refusé tant qu'il est fondateur. Ses modifications
  restent dans l'historique des fiches, sous le nom qu'il avait.
- Civilisation, ville, quartier, religion, commerce, alliance, personnage : historique des modifications (crud_historique).
- Abonnements : disparaissent avec la fiche suivie ou le joueur ; petites annonces et relevés avec la civilisation (les contrats qui y répondaient sont clos ou gardés sans elle), ventes
  avec le commerce. Contrats : gardés sans la ville, le personnage ou le joueur disparus.
- Score RP : une ville emporte ses bâtiments (avec leurs alimentations, items donnés et cessions) et ses connexions ;
  une religion supprimée laisse ses bâtiments religieux sans religion (ils ne comptent plus jusqu'au choix d'une
  autre) ; une civilisation supprimée perd ses cessions et ses occupations (lot 8 : table scoreoccupations aussi).

Guerres : une déclaration non validée dont un chef de camp disparaît est retirée ; une guerre commencée reste archivée
(nom de l'entité conservé dans entity_title). En cours, un autre engagé du camp prend la tête, sinon la guerre se termine.
Troupes (crud_troupes) : démobilisées quand le belligérant qui les commande quitte la guerre ou que la guerre se termine ;
une ville disparue leur laisse son nom ; une zone de conflit effacée met en mouvement, sans destination, celles qui s'y
trouvaient. Compagnies de mercenaires : rendues à leur civilisation quand elle entre dans la guerre, dissoutes avec elle.
"""
import datetime as dt

from sqlmodel import Session, select

from ..db import models
from . import fichiers, salons_lecture
from .temporalite import date_rp_du_jour


def _all(db: Session, model, *conditions):
    return db.exec(select(model).where(*conditions)).all()


#region Personnages

def vider_residence(db: Session, residence: str, ID: int):
    # Un personnage qui perd sa civilisation perd aussi sa ville et son quartier (et la ville son quartier)
    column = getattr(models.Personnages, f"{residence}_id")
    for personnage in _all(db, models.Personnages, column == ID):
        if residence == "civilisation":
            personnage.civilisation_id = None
        if residence in ("civilisation", "ville"):
            personnage.ville_id = None
        personnage.quartier_id = None
        db.add(personnage)

def supprimer_liens_journal(db: Session, journalID: int):
    for link in _all(db, models.PersonnageMessages, models.PersonnageMessages.journal_id == journalID):
        db.delete(link)
    for lien in _all(db, models.JournauxLiens, models.JournauxLiens.journal_id == journalID):
        db.delete(lien)
    supprimer_abonnements(db, "journal", journalID)
    for repere in _all(db, models.JournauxSuivis, models.JournauxSuivis.journal_id == journalID):
        db.delete(repere)

def supprimer_personnages_utilisateur(db: Session, userID: int):
    for personnage in _all(db, models.Personnages, models.Personnages.user_id == userID):
        for link in _all(db, models.PersonnageMessages, models.PersonnageMessages.personnage_id == personnage.id):
            db.delete(link)
        supprimer_liens_livres(db, "personnage", personnage.id)
        detacher_personnage(db, personnage.id)
        fichiers.supprimer("personnages", personnage.image_fichier)
        fichiers.supprimer("personnages", personnage.skin_fichier)
        db.delete(personnage)

def detacher_personnage(db: Session, personnageID: int):
    # Inscriptions aux événements : le joueur reste inscrit, sans personnage
    for inscription in _all(db, models.EvenementInscriptions, models.EvenementInscriptions.personnage_id == personnageID):
        inscription.personnage_id = None
        db.add(inscription)
    # Lignées : ses liens de parenté disparaissent ; sa maison perd son chef (un gestionnaire en désignera un autre)
    for lien in _all(db, models.PersonnageLiens, (models.PersonnageLiens.source_id == personnageID) | (models.PersonnageLiens.cible_id == personnageID)):
        db.delete(lien)
    for contrat in _all(db, models.Contrats, (models.Contrats.auteur_personnage_id == personnageID) | (models.Contrats.preneur_personnage_id == personnageID)):
        for cote in ("auteur_personnage_id", "preneur_personnage_id"):
            if getattr(contrat, cote) == personnageID:
                setattr(contrat, cote, None)
        db.add(contrat)
    for maison in _all(db, models.Maisons, models.Maisons.chef_id == personnageID):
        maison.chef_id = None
        db.add(maison)
    # Élections : ses postes sont libérés, ses candidatures et ses votes gardés sans lui
    for model in (models.GouvernementPostes, models.ScrutinCandidats, models.ScrutinVotants):
        for row in _all(db, model, model.personnage_id == personnageID):
            row.personnage_id = None
            db.add(row)
    supprimer_historique(db, "personnage", personnageID)

def supprimer_liens_livres(db: Session, entity_type: str, entity_id: int):
    # Liens des livres et des journaux vers l'entité supprimée ; entity_type "livre" : tous les liens du livre
    condition = models.LivresLiens.livre_id == entity_id if entity_type == "livre" else (
        (models.LivresLiens.entity_type == entity_type) & (models.LivresLiens.entity_id == entity_id))
    for lien in _all(db, models.LivresLiens, condition):
        db.delete(lien)
    if entity_type != "livre":
        for lien in _all(db, models.JournauxLiens, models.JournauxLiens.entity_type == entity_type, models.JournauxLiens.entity_id == entity_id):
            db.delete(lien)

def detacher_sources_commerce(db: Session, commerceID: int):
    """Les sources qu'un commerce supprimé exploitait restent à leur ville, sans exploitant."""
    B = models.ScoreBatiments
    for batiment in _all(db, B, B.commerce_id == commerceID):
        batiment.commerce_id = None
        db.add(batiment)
    db.flush()

def supprimer_historique(db: Session, entity_type: str, entity_id: int):
    # Historique des modifications de la fiche supprimée (crud_historique)
    for entree in _all(db, models.HistoriqueModifications, models.HistoriqueModifications.entity_type == entity_type, models.HistoriqueModifications.entity_id == entity_id):
        db.delete(entree)

def supprimer_scrutins(db: Session, entity_type: str, entity_id: int):
    for scrutin in _all(db, models.Scrutins, models.Scrutins.entity_type == entity_type, models.Scrutins.entity_id == entity_id):
        for model in (models.ScrutinBulletins, models.ScrutinVotants, models.ScrutinCandidats):
            for row in _all(db, model, model.scrutin_id == scrutin.id):
                db.delete(row)
        db.delete(scrutin)

def supprimer_postes(db: Session, entity_type: str, entity_id: int):
    for poste in _all(db, models.GouvernementPostes, models.GouvernementPostes.entity_type == entity_type, models.GouvernementPostes.entity_id == entity_id):
        for scrutin in _all(db, models.Scrutins, models.Scrutins.poste_id == poste.id):
            scrutin.poste_id = None
            db.add(scrutin)
        db.delete(poste)

def supprimer_abonnements(db: Session, entity_type: str, entity_id: int):
    # Joueurs qui suivaient la fiche supprimée (services/abonnements.py)
    for abonnement in _all(db, models.Abonnements, models.Abonnements.entity_type == entity_type, models.Abonnements.entity_id == entity_id):
        db.delete(abonnement)

def supprimer_annonces_civilisation(db: Session, civilisationID: int):
    A, R = models.AnnoncesCommerce, models.AnnoncesReponses
    for reponse in _all(db, R, R.civilisation_id == civilisationID):
        db.delete(reponse)
    for annonce in _all(db, A, A.civilisation_id == civilisationID):
        for reponse in _all(db, R, R.annonce_id == annonce.id):
            db.delete(reponse)
        for contrat in _all(db, models.Contrats, models.Contrats.annonce_id == annonce.id):
            if contrat.status == "ouvert":
                contrat.status, contrat.note, contrat.clos_at = "annule", "La civilisation de l'annonce a disparu", dt.datetime.now()
            contrat.annonce_id = None
            db.add(contrat)
        db.flush()
        db.delete(annonce)

#endregion
#region Alliances

def _dissoudre_alliance(db: Session, allianceID: int):
    supprimer_abonnements(db, "alliance", allianceID)
    for invitation in _all(db, models.AllianceInvitations, models.AllianceInvitations.alliance_id == allianceID):
        db.delete(invitation)
    for belligerant in _all(db, models.GuerreBelligerants, models.GuerreBelligerants.alliance_id == allianceID):
        belligerant.alliance_id = None
        db.add(belligerant)
    supprimer_scrutins(db, "alliance", allianceID)
    alliance = db.get(models.Alliances, allianceID)
    if alliance:
        db.delete(alliance)

def retirer_civilisation_des_alliances(db: Session, civilisationID: int):
    for invitation in _all(db, models.AllianceInvitations, models.AllianceInvitations.civilisation_id == civilisationID):
        db.delete(invitation)
    for membre in _all(db, models.AllianceMembres, models.AllianceMembres.civilisation_id == civilisationID):
        allianceID, was_chef = membre.alliance_id, membre.role == "Chef de file"
        db.delete(membre)
        if not was_chef:
            continue
        # Nouveau chef de file : le membre le plus ancien, à défaut l'observateur le plus ancien
        restants = [m for m in _all(db, models.AllianceMembres, models.AllianceMembres.alliance_id == allianceID) if m.id != membre.id]
        restants.sort(key=lambda m: ({"Membre": 0, "Observateur": 1}.get(m.role, 2), m.joined_at))
        if restants:
            restants[0].role = "Chef de file"
            db.add(restants[0])
        else:
            _dissoudre_alliance(db, allianceID)

#endregion
#region Guerres

def employeur(troupe: models.GuerreTroupes):
    # Belligérant qui commande la troupe : celui qui a engagé la compagnie de mercenaires, sinon la civilisation qui l'a levée
    if troupe.employeur_id is not None:
        return troupe.employeur_type or "civilisation", troupe.employeur_id
    return "civilisation", troupe.civilisation_id

def demobiliser(db: Session, troupe: models.GuerreTroupes):
    troupe.status = "demobilisee"
    troupe.demobilisee_at = troupe.updated_at = dt.datetime.now()
    db.add(troupe)
    # Fin du contrat : la compagnie revient sur le marché avec les soldats qui lui restent
    compagnie = db.get(models.Mercenaires, troupe.mercenaire_id) if troupe.mercenaire_id else None
    if compagnie and compagnie.status == "sous_contrat":
        compagnie.status = "disponible"
        compagnie.effectif = troupe.effectif
        compagnie.updated_at = dt.datetime.now()
        db.add(compagnie)

def demobiliser_troupes(db: Session, guerreID: int, entity_type: str | None = None, entity_id: int | None = None):
    # Toutes les troupes mobilisées de la guerre, ou celles que commande un belligérant qui la quitte
    conditions = [models.GuerreTroupes.guerre_id == guerreID, models.GuerreTroupes.status == "mobilisee"]
    for troupe in _all(db, models.GuerreTroupes, *conditions):
        if entity_id is None or employeur(troupe) == (entity_type, entity_id):
            demobiliser(db, troupe)

def rompre_contrats(db: Session, civilisationID: int, guerreID: int | None = None):
    # Compagnies d'une civilisation rendues à leur civilisation : quand elle entre dans la guerre, ou disparaît
    conditions = [models.GuerreTroupes.civilisation_id == civilisationID, models.GuerreTroupes.mercenaire_id.is_not(None), models.GuerreTroupes.status == "mobilisee"]
    if guerreID is not None:
        conditions.append(models.GuerreTroupes.guerre_id == guerreID)
    for troupe in _all(db, models.GuerreTroupes, *conditions):
        demobiliser(db, troupe)

def liberer_zone(db: Session, zoneID: int):
    # Zone de conflit effacée : les troupes qui s'y trouvaient ou s'y rendaient sont en mouvement, sans destination
    for troupe in _all(db, models.GuerreTroupes, models.GuerreTroupes.zone_id == zoneID):
        troupe.position = "en_mouvement"
        troupe.zone_id = None
        troupe.updated_at = dt.datetime.now()
        db.add(troupe)

OCCUPATIONS_OUVERTES = ("active", "contestee")

def liberer_cible_occupee(db: Session, occupation: models.ScoreOccupations):
    # Le bâtiment ou la connexion n'est plus marqué comme occupé (le calcul du score ne lit que ces marques)
    if occupation.batiment_id:
        batiment = db.get(models.ScoreBatiments, occupation.batiment_id)
        if batiment and batiment.occupe_par is not None:
            batiment.occupe_par = batiment.occupe_guerre_id = batiment.occupe_at = None
            db.add(batiment)
    if occupation.connexion_id:
        connexion = db.get(models.ScoreConnexions, occupation.connexion_id)
        if connexion and (connexion.occupe_par is not None or connexion.status == "occupee"):
            connexion.occupe_par = connexion.occupe_guerre_id = None
            if connexion.status == "occupee":
                connexion.status = "ouverte"
            db.add(connexion)

def lever_occupations(db: Session, guerreID: int, civilisationID: int | None = None, raison: str = "fin de la guerre") -> set[int]:
    """Occupations encore ouvertes d'une guerre (ou celles d'une civilisation qui la quitte, comme occupante ou
    occupée) : levées, cibles libérées. Sans commit. Renvoie les civilisations dont le score change."""
    O = models.ScoreOccupations
    conditions = [O.guerre_id == guerreID, O.status.in_(OCCUPATIONS_OUVERTES)]
    if civilisationID:
        conditions.append((O.occupant_id == civilisationID) | (O.proprietaire_id == civilisationID))
    touchees = set()
    for occupation in _all(db, O, *conditions):
        liberer_cible_occupee(db, occupation)
        occupation.status = "levee"
        occupation.levee_at = dt.datetime.now()
        occupation.levee_raison = raison
        db.add(occupation)
        touchees.add(occupation.proprietaire_id)
        if occupation.connexion_id:
            connexion = db.get(models.ScoreConnexions, occupation.connexion_id)
            for villeID in ((connexion.ville_a, connexion.ville_b) if connexion else ()):
                ville = db.get(models.Villes, villeID)
                if ville and ville.civilisation_id:
                    touchees.add(ville.civilisation_id)
    return touchees

def lever_occupations_ville(db: Session, villeID: int) -> set[int]:
    """Ville passée à une autre civilisation : les occupations ouvertes de ses bâtiments et de ses connexions tombent
    (la nouvelle civilisation n'est pas forcément en guerre). Sans commit."""
    O = models.ScoreOccupations
    batiments = [b.id for b in _all(db, models.ScoreBatiments, models.ScoreBatiments.ville_id == villeID)]
    connexions = [c.id for c in _all(db, models.ScoreConnexions, (models.ScoreConnexions.ville_a == villeID) | (models.ScoreConnexions.ville_b == villeID))]
    touchees = set()
    for occupation in _all(db, O, O.status.in_(OCCUPATIONS_OUVERTES)):
        if occupation.batiment_id in batiments or occupation.connexion_id in connexions:
            liberer_cible_occupee(db, occupation)
            occupation.status, occupation.levee_at, occupation.levee_raison = "levee", dt.datetime.now(), "ville passée à une autre civilisation"
            db.add(occupation)
            touchees.add(occupation.proprietaire_id)
    return touchees

def _retirer_declaration(db: Session, guerre: models.Guerres):
    for troupe in _all(db, models.GuerreTroupes, models.GuerreTroupes.guerre_id == guerre.id):
        db.delete(troupe)
    for belligerant in _all(db, models.GuerreBelligerants, models.GuerreBelligerants.guerre_id == guerre.id):
        db.delete(belligerant)
    for evenement in _all(db, models.GuerreEvenements, models.GuerreEvenements.guerre_id == guerre.id):
        db.delete(evenement)
    for zone in _all(db, models.Cartographie, models.Cartographie.type == "guerre", models.Cartographie.type_id == guerre.id):
        liberer_zone(db, zone.id)
        db.delete(zone)
    supprimer_liens_livres(db, "guerre", guerre.id)
    db.delete(guerre)

def retirer_des_guerres(db: Session, entity_type: str, entity_id: int, title: str | None):
    statement = (models.GuerreBelligerants.entity_type == entity_type, models.GuerreBelligerants.entity_id == entity_id)
    for belligerant in _all(db, models.GuerreBelligerants, *statement):
        guerre = db.get(models.Guerres, belligerant.guerre_id)
        if not guerre:
            db.delete(belligerant)
            continue

        if guerre.status in ("en_attente", "refusee"):
            # Jamais validée : rien à archiver
            if belligerant.is_leader:
                _retirer_declaration(db, guerre)
            else:
                db.delete(belligerant)
            continue

        if belligerant.status != "engage":
            # Appel aux armes resté sans réponse
            db.delete(belligerant)
            continue

        belligerant.entity_title = belligerant.entity_title or title
        db.add(belligerant)
        if guerre.status == "en_cours":
            demobiliser_troupes(db, guerre.id, entity_type, entity_id)
            if entity_type == "civilisation":
                lever_occupations(db, guerre.id, entity_id, "civilisation disparue")
        if guerre.status != "en_cours" or not belligerant.is_leader:
            continue

        # Chef de camp disparu pendant la guerre : relève par un autre engagé du camp, sinon fin de la guerre
        relève = [
            b for b in _all(db, models.GuerreBelligerants, models.GuerreBelligerants.guerre_id == guerre.id)
            if b.id != belligerant.id and b.camp == belligerant.camp and b.status == "engage"
            and not (b.entity_type == entity_type and b.entity_id == entity_id)
        ]
        if relève:
            relève.sort(key=lambda b: b.joined_at)
            belligerant.is_leader = False
            relève[0].is_leader = True
            db.add(relève[0])
        else:
            vainqueurs = "défenseurs" if belligerant.camp == "attaquant" else "attaquants"
            guerre.status = "terminee"
            guerre.issue = f"Victoire des {vainqueurs} : {title or 'le camp adverse'} a disparu"
            guerre.date_fin = date_rp_du_jour()  # date RP du jour (temporalite.py)
            guerre.ended_at = dt.datetime.now()
            db.add(guerre)
            db.add(models.GuerreEvenements(guerre_id=guerre.id, type="fin", title=guerre.issue, is_auto=True))
            demobiliser_troupes(db, guerre.id)

#endregion
#region Lieux et entités

def detacher_quartier(db: Session, quartierID: int):
    vider_residence(db, "quartier", quartierID)
    supprimer_historique(db, "quartier", quartierID)

def detacher_ville(db: Session, villeID: int):
    for link in _all(db, models.VillesReligions, models.VillesReligions.ville_id == villeID):
        db.delete(link)
    C = models.ScoreCessions  # cessions qui partaient de son réseau ou y arrivaient
    for cession in _all(db, C, (C.cedant_ville_id == villeID) | (C.acheteur_ville_id == villeID)):
        db.delete(cession)
    for magasin in _all(db, models.CommerceMagasins, models.CommerceMagasins.ville_id == villeID):
        magasin.ville_id = None
        db.add(magasin)
    # Les événements gardent leur lieu en texte, les troupes le nom de leur ville
    for evenement in _all(db, models.Evenements, models.Evenements.ville_id == villeID):
        evenement.ville_id = None
        db.add(evenement)
    for troupe in _all(db, models.GuerreTroupes, models.GuerreTroupes.ville_id == villeID):
        troupe.ville_id = None
        db.add(troupe)
    for compagnie in _all(db, models.Mercenaires, models.Mercenaires.ville_id == villeID):
        compagnie.ville_id = None
        db.add(compagnie)
    for batiment in _all(db, models.ScoreBatiments, models.ScoreBatiments.ville_id == villeID):
        supprimer_batiment_score(db, batiment.id)
    for connexion in _all(db, models.ScoreConnexions, (models.ScoreConnexions.ville_a == villeID) | (models.ScoreConnexions.ville_b == villeID)):
        for occupation in _all(db, models.ScoreOccupations, models.ScoreOccupations.connexion_id == connexion.id):
            db.delete(occupation)
        db.delete(connexion)
    for contrat in _all(db, models.Contrats, models.Contrats.ville_id == villeID):
        contrat.ville_id = None
        db.add(contrat)
    vider_residence(db, "ville", villeID)
    supprimer_postes(db, "ville", villeID)
    supprimer_historique(db, "ville", villeID)

def detacher_religion(db: Session, religionID: int, title: str | None):
    retirer_des_guerres(db, "religion", religionID, title)
    supprimer_liens_livres(db, "religion", religionID)
    supprimer_scrutins(db, "religion", religionID)
    for personnage in _all(db, models.Personnages, models.Personnages.religion_id == religionID):
        personnage.religion_id = None
        db.add(personnage)
    for batiment in _all(db, models.ScoreBatiments, models.ScoreBatiments.religion_id == religionID):
        batiment.religion_id = None
        db.add(batiment)
    supprimer_historique(db, "religion", religionID)
    supprimer_abonnements(db, "religion", religionID)

def detacher_civilisation(db: Session, civilisationID: int, title: str | None):
    retirer_civilisation_des_alliances(db, civilisationID)
    # Ses compagnies de mercenaires sont dissoutes (les contrats en cours s'achèvent, les troupes restent archivées)
    rompre_contrats(db, civilisationID)
    for compagnie in _all(db, models.Mercenaires, models.Mercenaires.civilisation_id == civilisationID):
        compagnie.status = "dissoute"
        db.add(compagnie)
    retirer_des_guerres(db, "civilisation", civilisationID, title)
    vider_residence(db, "civilisation", civilisationID)
    for dirigee in _all(db, models.Civilisations, models.Civilisations.dirigeante_civilisation_id == civilisationID):
        dirigee.is_civilisation_dirigeante = True
        dirigee.dirigeante_civilisation_id = 0
        db.add(dirigee)
    supprimer_liens_livres(db, "civilisation", civilisationID)
    for maison in _all(db, models.Maisons, models.Maisons.civilisation_id == civilisationID):
        maison.civilisation_id = None
        db.add(maison)
    supprimer_scrutins(db, "civilisation", civilisationID)
    supprimer_postes(db, "civilisation", civilisationID)
    supprimer_historique(db, "civilisation", civilisationID)
    supprimer_abonnements(db, "civilisation", civilisationID)
    supprimer_annonces_civilisation(db, civilisationID)
    for releve in _all(db, models.CivilisationReleves, models.CivilisationReleves.civilisation_id == civilisationID):
        db.delete(releve)
    detacher_civilisation_score(db, civilisationID)

#endregion
#region Score RP

def supprimer_batiment_score(db: Session, batimentID: int):
    # Le bâtiment, ce qu'il produit et ce qu'il reçoit (les cessions portent sur des items de l'inventaire, pas sur lui)
    P, R = models.ScoreProductions, models.ScoreReceptions
    for ligne in _all(db, P, P.batiment_id == batimentID):
        db.delete(ligne)
    for ligne in _all(db, R, R.receveur_id == batimentID):
        db.delete(ligne)
    for occupation in _all(db, models.ScoreOccupations, models.ScoreOccupations.batiment_id == batimentID):
        db.delete(occupation)
    batiment = db.get(models.ScoreBatiments, batimentID)
    if batiment:
        db.delete(batiment)

def supprimer_cession_score(db: Session, cessionID: int):
    cession = db.get(models.ScoreCessions, cessionID)
    if cession:
        db.delete(cession)

def detacher_civilisation_score(db: Session, civilisationID: int):
    C = models.ScoreCessions
    for cession in _all(db, C, (C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID)):
        supprimer_cession_score(db, cession.id)
    O = models.ScoreOccupations
    for occupation in _all(db, O, (O.occupant_id == civilisationID) | (O.proprietaire_id == civilisationID)):
        liberer_cible_occupee(db, occupation)
        db.delete(occupation)
    for model in (models.ScoreBatiments, models.ScoreConnexions):
        for ligne in _all(db, model, model.occupe_par == civilisationID):
            ligne.occupe_par = ligne.occupe_guerre_id = None
            if model is models.ScoreBatiments:
                ligne.occupe_at = None
            elif ligne.status == "occupee":
                ligne.status = "ouverte"
            db.add(ligne)

def nettoyer_score_rp(db: Session) -> int:
    # Rattrapage au démarrage : bâtiments sans ville, liens vers des bâtiments disparus, connexions sans ville
    corrections = 0
    exists = lambda model, ID: ID is not None and db.get(model, ID) is not None
    for batiment in _all(db, models.ScoreBatiments):
        if not exists(models.Villes, batiment.ville_id):
            supprimer_batiment_score(db, batiment.id)
            corrections += 1
    db.flush()
    for production in _all(db, models.ScoreProductions):
        if not exists(models.ScoreBatiments, production.batiment_id):
            db.delete(production)
            corrections += 1
    for reception in _all(db, models.ScoreReceptions):
        if not exists(models.ScoreBatiments, reception.receveur_id):
            db.delete(reception)
            corrections += 1
    for connexion in _all(db, models.ScoreConnexions):
        if not exists(models.Villes, connexion.ville_a) or not exists(models.Villes, connexion.ville_b):
            db.delete(connexion)
            corrections += 1
    for cession in _all(db, models.ScoreCessions):
        if cession.item is None or not exists(models.Villes, cession.cedant_ville_id) or not exists(models.Villes, cession.acheteur_ville_id) \
                or not exists(models.Civilisations, cession.cedant_id) or not exists(models.Civilisations, cession.acheteur_id):
            supprimer_cession_score(db, cession.id)
            corrections += 1
    return corrections

#endregion
#region Utilisateurs

MEMBERSHIPS = (
    (models.CivilisationMembers, "civilisation_id", models.Civilisations, "la civilisation"),
    (models.ReligionMembers, "religion_id", models.Religions, "la religion"),
    (models.CommerceMembers, "commerce_id", models.Commerces, "le commerce"),
)

def fondations_utilisateur(db: Session, userID: int):
    # « la civilisation X », « le commerce Y »… dont l'utilisateur est encore fondateur
    result = []
    for member_model, fk, entity_model, label in MEMBERSHIPS:
        for member in _all(db, member_model, member_model.user_id == userID, member_model.role == "Fondateur"):
            entity = db.get(entity_model, getattr(member, fk))
            if entity:
                result.append(f"{label} {entity.title}")
    return result

def detacher_utilisateur(db: Session, user: models.Users):
    for member_model, _fk, _entity, _label in MEMBERSHIPS:
        for member in _all(db, member_model, member_model.user_id == user.id):
            db.delete(member)
    for model, column in ((models.UserPlatforms, models.UserPlatforms.user_id), (models.OAuthStates, models.OAuthStates.user_id)):
        for row in _all(db, model, column == user.id):
            db.delete(row)
    for session in _all(db, models.ActiveSession, models.ActiveSession.username == user.username):
        db.delete(session)
    for inscription in _all(db, models.EvenementInscriptions, models.EvenementInscriptions.user_id == user.id):
        db.delete(inscription)
    for notification in _all(db, models.Notifications, models.Notifications.user_id == user.id):
        db.delete(notification)
    for model in (models.Abonnements, models.NotificationPreferences, models.PushAppareils):
        for row in _all(db, model, model.user_id == user.id):
            db.delete(row)
    # Contrats : ceux qu'il proposait sont annulés, ceux qu'il avait acceptés redeviennent ouverts ; les autres restent
    C = models.Contrats
    for contrat in _all(db, C, (C.auteur_id == user.id) | (C.preneur_id == user.id), C.status.in_(("ouvert", "en_cours", "a_confirmer"))):
        if contrat.auteur_id == user.id:
            contrat.status, contrat.note, contrat.clos_at = "annule", "Le compte de l'auteur a été supprimé", dt.datetime.now()
        elif contrat.annonce_id:
            # Réponse à une annonce, conclue depuis : personne ne peut le reprendre
            contrat.status, contrat.note, contrat.clos_at = "annule", "Le compte de l'autre joueur a été supprimé", dt.datetime.now()
        else:
            contrat.status, contrat.pris_at = "ouvert", None
        db.add(contrat)
    # Réponses aux petites annonces données en son nom ; celles d'une civilisation restent
    for reponse in _all(db, models.AnnoncesReponses, models.AnnoncesReponses.created_by == user.id, models.AnnoncesReponses.civilisation_id.is_(None)):
        db.delete(reponse)
    # Ses places de co-auteur (livres, journaux)
    for coauteur in _all(db, models.EcritsCoauteurs, models.EcritsCoauteurs.user_id == user.id):
        db.delete(coauteur)
    supprimer_personnages_utilisateur(db, user.id)
    from . import recueils
    recueils.detacher_utilisateur(db, user.id)

    # Écrits et archives conservés, sans auteur
    for model, attribute in (
        (models.Journaux, "user_id"), (models.Livres, "user_id"), (models.AllianceInvitations, "created_by"),
        (models.Guerres, "declared_by"), (models.Guerres, "moderator_id"), (models.PersonnageMessages, "linked_by"),
        (models.Evenements, "created_by"), (models.ChroniquesFaits, "created_by"),
        (models.Maisons, "created_by"), (models.PersonnageLiens, "demande_par"),
        (models.Scrutins, "created_by"), (models.ScrutinCandidats, "user_id"), (models.ScrutinVotants, "user_id"),
        (models.HistoriqueModifications, "user_id"), (models.AnnoncesCommerce, "created_by"),
        (models.AnnoncesReponses, "created_by"), (models.CommerceVentes, "created_by"),
        (models.Contrats, "auteur_id"), (models.Contrats, "preneur_id"),
    ):
        for row in _all(db, model, getattr(model, attribute) == user.id):
            setattr(row, attribute, None)
            db.add(row)

#endregion
#region Références déjà orphelines (démarrage)

def nettoyer_references_orphelines(db: Session):
    # Rattrape les suppressions faites avant ce module ; renvoie le nombre de corrections par catégorie
    counts = {"personnages": 0, "messages": 0, "alliances": 0, "belligerants": 0, "articles": 0, "marches": 0, "fermes": 0, "livres": 0, "evenements": 0, "lignees": 0, "troupes": 0, "score_rp": 0}
    exists = lambda model, ID: ID is not None and db.get(model, ID) is not None

    for personnage in _all(db, models.Personnages):
        before = (personnage.civilisation_id, personnage.ville_id, personnage.quartier_id)
        if personnage.quartier_id and not exists(models.Quartiers, personnage.quartier_id):
            personnage.quartier_id = None
        if personnage.ville_id and not exists(models.Villes, personnage.ville_id):
            personnage.ville_id = personnage.quartier_id = None
        if personnage.civilisation_id and not exists(models.Civilisations, personnage.civilisation_id):
            personnage.civilisation_id = personnage.ville_id = personnage.quartier_id = None
        if before != (personnage.civilisation_id, personnage.ville_id, personnage.quartier_id):
            db.add(personnage)
            counts["personnages"] += 1

    for link in _all(db, models.PersonnageMessages):
        # Message d'un journal supprimé, ou d'un salon que la bibliothèque ne lit plus
        lieu_disparu = link.salon not in salons_lecture.SALONS if link.salon else not exists(models.Journaux, link.journal_id)
        if not exists(models.Personnages, link.personnage_id) or lieu_disparu:
            db.delete(link)
            counts["messages"] += 1

    for article in _all(db, models.MagasinArticles):
        if not exists(models.CommerceMagasins, article.magasin_id):
            db.delete(article)
            counts["articles"] += 1

    modeles_lies = {"civilisation": models.Civilisations, "religion": models.Religions, "commerce": models.Commerces, "alliance": models.Alliances, "guerre": models.Guerres, "personnage": models.Personnages}
    for lien in _all(db, models.LivresLiens):
        if not exists(models.Livres, lien.livre_id) or lien.entity_type not in modeles_lies or not exists(modeles_lies[lien.entity_type], lien.entity_id):
            db.delete(lien)
            counts["livres"] += 1
    for lien in _all(db, models.JournauxLiens):
        if not exists(models.Journaux, lien.journal_id) or lien.entity_type not in modeles_lies or not exists(modeles_lies[lien.entity_type], lien.entity_id):
            db.delete(lien)
            counts["livres"] += 1
    for contenu in _all(db, models.LivresContenus):
        if not exists(models.Livres, contenu.livre_id):
            db.delete(contenu)
            counts["livres"] += 1
    ecrits = {"livre": models.Livres, "journal": models.Journaux}
    for citation in _all(db, models.ChroniquesCitations):
        if citation.support not in ecrits or not exists(ecrits[citation.support], citation.ecrit_id) or not exists(models.ChroniquesFaits, citation.fait_id):
            db.delete(citation)
            counts["livres"] += 1
    for coauteur in _all(db, models.EcritsCoauteurs):
        if coauteur.support not in ecrits or not exists(ecrits[coauteur.support], coauteur.ecrit_id) or not exists(models.Users, coauteur.user_id):
            db.delete(coauteur)
            counts["livres"] += 1

    for marche in _all(db, models.MarcheJours):
        if not exists(models.Cartographie, marche.cartographie_id):
            db.delete(marche)
            counts["marches"] += 1
    for foire in _all(db, models.Foires):
        if not exists(models.Villes, foire.ville_id):
            db.delete(foire)
            counts["marches"] += 1
        elif foire.zone_id and not exists(models.Cartographie, foire.zone_id):
            foire.zone_id = None
            db.add(foire)
            counts["marches"] += 1
    for ferme in _all(db, models.Fermes):
        if not exists(models.Users, ferme.user_id):
            db.delete(ferme)  # la photo reste sur le disque : sans conséquence, son nom n'est plus cité nulle part
            counts["fermes"] += 1
        elif ferme.ville_id and not exists(models.Villes, ferme.ville_id):
            ferme.ville_id = None
            db.add(ferme)
            counts["fermes"] += 1

    for evenement in _all(db, models.Evenements):
        if evenement.ville_id and not exists(models.Villes, evenement.ville_id):
            evenement.ville_id = None
            db.add(evenement)
            counts["evenements"] += 1
    for inscription in _all(db, models.EvenementInscriptions):
        if not exists(models.Evenements, inscription.evenement_id) or not exists(models.Users, inscription.user_id):
            db.delete(inscription)
            counts["evenements"] += 1
        elif inscription.personnage_id and not exists(models.Personnages, inscription.personnage_id):
            inscription.personnage_id = None
            db.add(inscription)
            counts["evenements"] += 1

    for lien in _all(db, models.PersonnageLiens):
        if not exists(models.Personnages, lien.source_id) or not exists(models.Personnages, lien.cible_id):
            db.delete(lien)
            counts["lignees"] += 1
    for maison in _all(db, models.Maisons):
        if (maison.chef_id and not exists(models.Personnages, maison.chef_id)) or (maison.civilisation_id and not exists(models.Civilisations, maison.civilisation_id)):
            maison.chef_id = maison.chef_id if exists(models.Personnages, maison.chef_id) else None
            maison.civilisation_id = maison.civilisation_id if exists(models.Civilisations, maison.civilisation_id) else None
            db.add(maison)
            counts["lignees"] += 1
    for personnage in _all(db, models.Personnages, models.Personnages.maison_id.is_not(None)):
        if not exists(models.Maisons, personnage.maison_id):
            personnage.maison_id = None
            db.add(personnage)
            counts["lignees"] += 1

    for troupe in _all(db, models.GuerreTroupes):
        if not exists(models.Guerres, troupe.guerre_id):
            db.delete(troupe)
            counts["troupes"] += 1
            continue
        if troupe.ville_id and not exists(models.Villes, troupe.ville_id):
            troupe.ville_id = None
            db.add(troupe)
            counts["troupes"] += 1
        if troupe.zone_id and not exists(models.Cartographie, troupe.zone_id):
            liberer_zone(db, troupe.zone_id)
            counts["troupes"] += 1
    for compagnie in _all(db, models.Mercenaires, models.Mercenaires.status != "dissoute"):
        if not exists(models.Civilisations, compagnie.civilisation_id):
            rompre_contrats(db, compagnie.civilisation_id)
            compagnie.status = "dissoute"
            db.add(compagnie)
            counts["troupes"] += 1
        elif compagnie.ville_id and not exists(models.Villes, compagnie.ville_id):
            compagnie.ville_id = None
            db.add(compagnie)
            counts["troupes"] += 1

    civilisations = {m.civilisation_id for m in _all(db, models.AllianceMembres)} | {i.civilisation_id for i in _all(db, models.AllianceInvitations)}
    for civilisationID in civilisations:
        if not exists(models.Civilisations, civilisationID):
            retirer_civilisation_des_alliances(db, civilisationID)
            counts["alliances"] += 1

    entity_models = {"civilisation": models.Civilisations, "religion": models.Religions}
    orphelins = {
        (b.entity_type, b.entity_id) for b in _all(db, models.GuerreBelligerants)
        if b.entity_type in entity_models and not b.entity_title and not exists(entity_models[b.entity_type], b.entity_id)
    }
    for entity_type, entity_id in orphelins:
        retirer_des_guerres(db, entity_type, entity_id, None)
        counts["belligerants"] += 1

    counts["score_rp"] = nettoyer_score_rp(db)

    if any(counts.values()):
        db.commit()
    return counts

#endregion
