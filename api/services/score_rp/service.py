"""
Score RP côté base de données : lecture des scores et déclaration des bâtiments (PLAN_SCORE_RP.md), avec le système
de production (docs/PLAN_PRODUCTION.md, lot 4).

- Lecture : le score d'une ville (ses bâtiments, ses totaux) et celui d'une civilisation (villes et groupes de villes
  reliées). La liste des bâtiments et les totaux suivent la visibilité de la ville ; les productions, réceptions,
  l'inventaire, les alertes et les anomalies sont réservés aux membres de la civilisation, à ses dirigeants, aux
  modérateurs RP et aux administrateurs.
- Déclaration : les dirigeants de la civilisation (Fondateur, Admin), les modérateurs RP et les administrateurs
  ajoutent, modifient et suppriment les bâtiments, déclarent ce que produit un bâtiment à bonus (une quantité) ou un
  pâturage (une répartition), et ce que reçoit un bâtiment civil, militaire ou religieux (2 items au plus). Aucune
  validation : tout compte aussitôt. Les bâtiments ne sont pas reliés entre eux : tout passe par l'inventaire du réseau
  de villes reliées (calcul.py).
- Chaque modification est faite dans la session, recalculée, puis refusée si elle crée une anomalie (règle enfreinte,
  voir calcul.nouvelles_anomalies) ou si l'inventaire ne suffit pas (calcul.manques : une déclaration qui demande plus
  qu'il n'y a, ou une cession en cours qui ne serait plus servie) ; sinon validée et inscrite dans l'historique de la
  ville (action « batiments »). Une modification qui prive d'autres demandes d'items (forge qui produit moins, source
  supprimée) les fait passer en manque, signalé sur le site, plutôt que d'être refusée.

Commerce exploitant : une source peut être confiée à un commerce (`commerce_id`, facultatif, sans effet sur le score).
Il faut diriger à la fois la civilisation de la source et le commerce (tout est permis aux modérateurs RP et aux
administrateurs) ; les autres dirigeants du commerce sont prévenus et peuvent s'en retirer (`retirer_commerce`). La fiche du commerce liste ses sources (`sources_commerce`).

Le type d'un bâtiment ne change pas (le supprimer et en déclarer un autre), ni sa ville.

Connexions (lot 6) : route ou liaison maritime entre deux villes, déclarée par les dirigeants de l'une d'elles.
- Entre deux villes d'une même civilisation : ouverte aussitôt, elle réunit leurs points et leur inventaire.
- Entre deux civilisations : proposée, puis acceptée ou refusée par les dirigeants de l'autre (notification) ; elle
  ne réunit pas de points et sert au commerce. Un modérateur RP qui agit pour les deux côtés l'ouvre aussitôt.
- Coupée par l'un des deux côtés (`coupe_par`), seul ce côté la rouvre. Une connexion occupée (lot 8) ne se coupe ni ne
  se supprime. Coupée ou occupée, ce qui passait par elle reste en alerte quelques jours RP (plus avec un entrepôt),
  puis est suspendu (`fins_alerte`).
- Les règles (ports, phares, bateaux) sont vérifiées aux deux bouts : `_appliquer` charge aussi les
  civilisations voisines, pour qu'un port dont dépend une connexion ne puisse pas être supprimé.

Commerce : une civilisation cède à une autre, reliée par une liaison commerciale (route avec caravanier, ou liaison
maritime avec un bateau dans son port), des items de l'inventaire d'un de ses réseaux, jusqu'à une date RP qu'elle fixe
(`temporalite.fin_de_jour_rp` en donne l'instant réel).
- Les items quittent aussitôt l'inventaire du cédant (réservés avant ses propres demandes) et entrent dans celui du
  réseau de la ville d'arrivée de l'acheteur, qui s'en sert comme des siens.
- Chacune des deux civilisations peut révoquer la cession à tout moment, en expliquant pourquoi : l'autre en est
  prévenue (`revoquer_cession`). Une cession faite, révoquée ou terminée paraît dans le salon Discord « marches »
  (`_annoncer_cession`), sans le motif. Tant qu'elle court, le cédant ne peut pas supprimer ce qui la fournit.
- À son terme, la cession est close au passage suivant (`cloturer_echues`, appelée à la lecture des scores : pas de
  tâche planifiée) ; d'ici là, le calcul l'ignore déjà (`charger` ne lit que les cessions en cours). Les deux
  civilisations sont prévenues.
- Le calcul charge ensemble toutes les civilisations liées par des cessions en cours (de proche en proche), pour que
  le score de chacune tienne compte de ce qu'elle a cédé ou acheté.

Effets sur le reste du site (lot 5) — le score remplace l'ancien comptage des lits :
- population d'une ville = ses UC (arrondies à l'unité inférieure), écrite dans `villes.population` à chaque
  modification de ses bâtiments et au démarrage (`synchroniser`) : toutes les pages qui lisent la population lisent donc
  les UC ; elle ne se saisit plus nulle part ;
- religions d'une ville = celles de ses bâtiments religieux, influence = part de leurs UR (en %), écrite dans
  `villesreligions` de la même façon (les quartiers gardent leur saisie manuelle : ils n'ont pas de bâtiments) ;
- armée autorisée d'une ville = ses UM retenues (`armee_ville`, pour crud_troupes) ;
- capitale : seule une ville qui a un hôtel de ville ou une maison du conseil peut le devenir (`peut_etre_capitale`).
"""
import datetime as dt
import json
import math
from dataclasses import replace
from types import SimpleNamespace

from fastapi import HTTPException
from sqlmodel import Session, select, col

from ...db import models
from .. import annonces, crud, crud_historique, crud_nettoyage, crud_notifications, temporalite
from ..crud_conflits import can_manage_entity, is_moderateur
from . import catalogue as cat, conseils
from .calcul import Batiment, Cession, Connexion, Etat, Production, Reception, calculer, etage, items_manquants, manques, nouvelles_anomalies

NOM_MAX = 100
ANIMAUX_MAX = 10000
CONNEXIONS_ACTIVES = ("proposee", "ouverte", "coupee", "occupee")
PRIX_MAX = 1_000_000                # petits tetras, cession ou annonce : garde-fou de saisie
PETITS_PAR_TETRA = 8                # monnaie du serveur (crud_catalogue)
MOTIF_CESSION_MAX = 500             # explication d'une cession révoquée
CESSION_MAX = 100                   # items d'une cession : garde-fou de saisie


#region Chargement

def lire_animaux(texte: str | None) -> dict:
    try:
        animaux = json.loads(texte) if texte else {}
    except (TypeError, ValueError):
        return {}
    return {espece: int(nombre) for espece, nombre in animaux.items() if isinstance(nombre, (int, float))} if isinstance(animaux, dict) else {}

def _villes(db: Session, civilisationID: int) -> list[models.Villes]:
    return crud.get_villes_by_civilisation_id(db, civilisationID, limit=100000)

def _batiments_db(db: Session, villeIDs: list[int]) -> list[models.ScoreBatiments]:
    if not villeIDs:
        return []
    return db.exec(select(models.ScoreBatiments).where(col(models.ScoreBatiments.ville_id).in_(villeIDs))
                   .order_by(models.ScoreBatiments.id)).all()

def cessions_en_cours(db: Session, civilisationID: int | None = None) -> list[models.ScoreCessions]:
    """Cessions actives et pas encore échues (de la civilisation, comme cédante ou acheteuse, si elle est donnée)."""
    C = models.ScoreCessions
    conditions = [C.status == "active", col(C.item).is_not(None),
                  col(C.fin_at).is_(None) | (col(C.fin_at) > dt.datetime.now())]
    if civilisationID:
        conditions.append((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID))
    return db.exec(select(C).where(*conditions).order_by(C.id)).all()

def debut_interruption(db: Session, c: models.ScoreConnexions) -> dt.datetime | None:
    """Depuis quand une connexion est coupée (coupe_at) ou occupée (déclaration de l'occupation active)."""
    if c.status == "coupee":
        return c.coupe_at
    if c.status == "occupee":
        O = models.ScoreOccupations
        occupation = db.exec(select(O).where(O.connexion_id == c.id, col(O.status).in_(("active", "contestee")))
                             .order_by(col(O.id).desc())).first()
        return occupation.declared_at if occupation else None
    return None

def jours_rp_depuis(instant: dt.datetime | None) -> float | None:
    if instant is None:
        return None
    return (dt.datetime.now() - instant) / temporalite.duree_jours_rp(1)

def fins_alerte(db: Session, c: models.ScoreConnexions) -> dict | None:
    """Jusqu'à quand ce qui passait par une connexion coupée ou occupée reste en alerte, sans et avec entrepôt dans la
    ville qui le reçoit (None si elle n'est pas interrompue, ou si on ne sait pas depuis quand)."""
    debut = debut_interruption(db, c)
    if debut is None:
        return None
    return {"alerte_jusqu_a": debut + temporalite.duree_jours_rp(cat.ALERTE_JOURS_RP),
            "alerte_entrepot_jusqu_a": debut + temporalite.duree_jours_rp(cat.ALERTE_ENTREPOT_JOURS_RP)}

def rafraichir_catalogue(db: Session) -> None:
    """Relit dans le catalogue, avant un calcul ou une lecture, les réglages des administrateurs (bâtiments, taux et
    items complexes, score_rp/admin.py) puis les monuments retenus (score_rp/monuments.py)."""
    cat.appliquer_reglages(db.exec(select(models.ScoreCatalogueBatiments)).all(), db.exec(select(models.ScoreReglages)).all(),
                           db.exec(select(models.ScoreCatalogueItems)).all(), db.exec(select(models.ScoreCatalogueInactifs)).all())
    M = models.ScoreMonuments
    cat.enregistrer_monuments(db.exec(select(M).where(M.status == "retenu").order_by(M.id)).all())

def catalogue_joueurs(db: Session) -> dict:
    """Le catalogue public : sans ce qui est désactivé, sauf ce que des villes ont encore."""
    batiments = db.exec(select(models.ScoreBatiments)).all()
    utilises = {*db.exec(select(models.ScoreProductions.item)).all(), *db.exec(select(models.ScoreReceptions.item)).all(),
                *(c.item for c in cessions_en_cours(db))}
    choisies = set(db.exec(select(models.ScoreProductions.batiment_id)).all())
    for b in batiments:
        if cat.produit_sans_source(b.type):
            utilises.add(cat.item_fini(b.type))
        elif b.id not in choisies:
            utilises.add(_item_source(b.type, lire_animaux(b.animaux)))
    return cat.catalogue_public({b.type for b in batiments}, utilises)

def _item_source(type_: str, animaux: dict) -> str | None:
    """Ce que produit une source sans choix déclaré : le premier de ses items (calcul.py)."""
    return next(iter(cat.items_bruts_produits(type_, animaux)), None)

def charger(db: Session, civilisationID: int, avec=()):
    """(etat, villes, batiments) d'une civilisation (et des civilisations `avec`, pour vérifier une connexion entre
    elles, et de celles qui lui sont liées par des cessions en cours, de proche en proche) : l'état pour le calcul, et
    les lignes de la base par identifiant. `villes` contient donc aussi celles des autres civilisations chargées."""
    rafraichir_catalogue(db)
    civilisations = list(dict.fromkeys([civilisationID, *[c for c in avec if c]]))
    cessions = {}
    a_voir = list(civilisations)
    while a_voir:
        for cession in cessions_en_cours(db, a_voir.pop()):
            cessions[cession.id] = cession
            for autre in (cession.cedant_id, cession.acheteur_id):
                if autre not in civilisations:
                    civilisations.append(autre)
                    a_voir.append(autre)
    villes = {}
    for civID in civilisations:
        villes.update({ville.id: ville for ville in _villes(db, civID)})
    batiments = {b.id: b for b in _batiments_db(db, list(villes))}
    ids = list(batiments)
    P, R = models.ScoreProductions, models.ScoreReceptions
    productions = db.exec(select(P).where(col(P.batiment_id).in_(ids)).order_by(P.id)).all() if ids else []
    receptions = db.exec(select(R).where(col(R.receveur_id).in_(ids)).order_by(R.id)).all() if ids else []
    connexions = db.exec(select(models.ScoreConnexions).where(
        (col(models.ScoreConnexions.ville_a).in_(list(villes))) | (col(models.ScoreConnexions.ville_b).in_(list(villes))),
        col(models.ScoreConnexions.status).in_(CONNEXIONS_ACTIVES),
    )).all() if villes else []
    etat = Etat(
        villes={villeID: ville.civilisation_id for villeID, ville in villes.items()},
        batiments=[Batiment(id=b.id, ville_id=b.ville_id, type=b.type, religion_id=b.religion_id,
                            animaux=lire_animaux(b.animaux), occupe=b.occupe_par is not None) for b in batiments.values()],
        productions=[Production(id=p.id, batiment_id=p.batiment_id, item=p.item, quantite=p.quantite) for p in productions],
        receptions=[Reception(id=r.id, receveur_id=r.receveur_id, item=r.item) for r in receptions],
        connexions=[Connexion(id=c.id, ville_a=c.ville_a, ville_b=c.ville_b, etat=c.status, type=c.type, longueur=c.longueur,
                              relais=c.relais or 0, bateau_a=bool(c.bateau_a), bateau_b=bool(c.bateau_b),
                              caravanier=bool(c.caravanier), depuis_jours_rp=jours_rp_depuis(debut_interruption(db, c)))
                    for c in connexions],
        cessions=[Cession(id=c.id, cedant_id=c.cedant_id, acheteur_id=c.acheteur_id, item=c.item,
                          cedant_ville_id=c.cedant_ville_id, acheteur_ville_id=c.acheteur_ville_id, nombre=c.nombre)
                  for c in cessions.values()],
    )
    return etat, villes, batiments

#endregion
#region Droits

def peut_modifier(db: Session, user, civilisationID: int | None) -> bool:
    if not user or user.is_disabled or not civilisationID:
        return False
    return is_moderateur(user) or can_manage_entity(db, user, "civilisation", civilisationID)

def peut_voir_details(db: Session, user, civilisationID: int | None) -> bool:
    if not user or user.is_disabled or not civilisationID:
        return False
    if peut_modifier(db, user, civilisationID):
        return True
    return crud.get_member_of_civilisation(db, civilisationID, user.id) is not None

def _ville_visible(db: Session, user, ville: models.Villes) -> bool:
    return crud_historique.peut_voir(db, user, "ville", ville)

def _require_ville(db: Session, user, villeID: int) -> models.Villes:
    ville = crud.get_ville_by_id(db, villeID)
    if not ville or not _ville_visible(db, user, ville):
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    return ville

def _require_modifier(db: Session, user, civilisationID: int | None):
    if not peut_modifier(db, user, civilisationID):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation et les modérateurs RP peuvent déclarer ses bâtiments")

def _require_batiment(db: Session, user, batimentID: int) -> tuple[models.ScoreBatiments, models.Villes]:
    batiment = db.get(models.ScoreBatiments, batimentID)
    ville = crud.get_ville_by_id(db, batiment.ville_id) if batiment else None
    if not batiment or not ville:
        raise HTTPException(status_code=404, detail="Le bâtiment n'existe pas")
    _require_modifier(db, user, ville.civilisation_id)
    return batiment, ville

#endregion
#region Lecture

def label_batiment(b) -> str:
    return (cat.batiment(b.type) or {}).get("label", b.type)

def label_item(item: str | None) -> str:
    if item in cat.ITEMS_BRUTS:
        return cat.ITEMS_BRUTS[item]
    return (cat.item(item or "") or {}).get("label", item or "?")

def _religions(db: Session, ids) -> dict:
    religions = {}
    for religionID in {i for i in ids if i}:
        religion = crud.get_religion_by_id(db, religionID)
        if religion:
            religions[religionID] = {"id": religion.id, "title": religion.title, "color": religion.color, "icon": religion.icon}
    return religions

def _commerces(db: Session, user, ids) -> dict:
    """Commerces exploitants que l'utilisateur peut voir (un commerce privé reste caché aux autres)."""
    commerces = {}
    for commerceID in {i for i in ids if i}:
        commerce = crud.get_commerce_by_id(db, commerceID)
        if commerce and crud_historique.peut_voir(db, user, "commerce", commerce):
            commerces[commerceID] = {"id": commerce.id, "title": commerce.title}
    return commerces

def _anomalies_par_batiment(resultat: dict, etat: Etat) -> dict:
    # Une anomalie de production est rattachée à son bâtiment, celle d'une réception au bâtiment qui reçoit
    productions = {p.id: p.batiment_id for p in etat.productions}
    receptions = {r.id: r.receveur_id for r in etat.receptions}
    par_batiment = {}
    for anomalie in resultat["anomalies"]:
        batimentID = anomalie.get("batiment_id") or productions.get(anomalie.get("production_id")) or receptions.get(anomalie.get("reception_id"))
        if batimentID:
            par_batiment.setdefault(batimentID, []).append(anomalie["message"])
    return par_batiment

def _batiment_infos(b: models.ScoreBatiments, resultat: dict, etat: Etat, religions: dict, villes: dict, details: bool, anomalies: dict, db: Session | None = None, commerces: dict | None = None) -> dict:
    info = cat.batiment(b.type) or {}
    calcul = resultat["batiments"].get(b.id, {})
    infos = {
        "id": b.id,
        "nom": b.nom,
        "type": b.type,
        "label": label_batiment(b),
        "categorie": info.get("categorie"),
        "ville_id": b.ville_id,
        "ville": villes[b.ville_id].title if b.ville_id in villes else None,
        "religion": religions.get(b.religion_id),
        "commerce": (commerces or {}).get(b.commerce_id),
        "animaux": lire_animaux(b.animaux) or None,
        "nombre": b.nombre,
        "interieur_remparts": b.interieur_remparts,
        "occupe": b.occupe_par is not None,
        "occupe_par": _civilisation_courte(db, b.occupe_par) if b.occupe_par and db else None,
        "actif": calcul.get("actif", False),
        "points": calcul.get("points") or {},
    }
    if info.get("categorie") in ("source", "bonus"):
        infos["cout_civil"] = cat.cout_civil(b.type)
    if details:
        if "production" in calcul:
            # Source : ce qu'elle produit dans l'inventaire (le type choisi) et ce qu'elle pourrait produire
            infos["production"] = calcul["production"]
        if info.get("categorie") == "source":
            infos["produits_possibles"] = [{"item": i, "label": label_item(i)}
                                           for i in cat.items_bruts_produits(b.type, lire_animaux(b.animaux))]
        if info.get("categorie") == "bonus":
            declarees = {p.item: p for p in etat.productions if p.batiment_id == b.id}
            recettes = []
            for produit, besoins in cat.recettes(b.type).items():
                ligne = declarees.get(produit)
                detail = resultat["productions"].get(ligne.id, {}) if ligne else {}
                recettes.append({"item": produit, "label": label_item(produit), "complexe": cat.est_complexe(produit),
                                 "points": cat.valeur_item(produit), "unite": (cat.item(produit) or {}).get("unite"),
                                 "entrees": [{"ingredient": ing, "label": cat.label_ingredient(ing), "nombre": n}
                                             for ing, n in besoins.items()],
                                 "quantite": ligne.quantite if ligne else 0, "produits": detail.get("produits", 0),
                                 "statut": detail.get("statut")})
            statuts = [r["statut"] for r in recettes if r["statut"]]
            pire = next((st for st in ("manque", "suspendue", "partielle", "alerte") if st in statuts), "servie" if statuts else None)
            infos.update({"recettes": recettes, "quantite": calcul.get("quantite", 0), "produits": calcul.get("produits", 0),
                          "production_max": calcul.get("production_max", cat.production_max(b.type)), "statut": pire})
        if cat.produit_sans_source(b.type):
            infos["item"] = cat.item_fini(b.type)
        if b.type in cat.receveurs():
            infos["emplacements"] = cat.emplacements(b.type)
            infos["items_recus"] = calcul.get("items_recus", 0)
            infos["receptions"] = [{"id": r.id, "item": r.item, "label": label_item(r.item),
                                    **{cle: resultat["receptions"].get(r.id, {}).get(cle) for cle in ("statut", "points", "unite", "degrade")}}
                                   for r in etat.receptions if r.receveur_id == b.id]
        if b.id in anomalies:
            infos["anomalies"] = anomalies[b.id]
    return infos

def _religions_score(score: dict, religions: dict) -> list:
    return sorted(
        [{"religion": religions.get(religionID) or {"id": religionID, "title": "Sans religion"}, "UR": valeur}
         for religionID, valeur in score["UR"].items()],
        key=lambda r: -r["UR"],
    )

def _inventaire_infos(reseau: dict, villes: dict) -> dict:
    """Un réseau de l'inventaire pour le site : ses villes et chaque item (produit, acheté, pris, cédé, libre)."""
    return {
        "reseau": reseau["reseau"],
        "villes": [{"id": v, "title": villes[v].title} for v in reseau["villes"] if v in villes],
        "items": [{"item": item, "label": label_item(item), "etage": etage(item), **compte}
                  for item, compte in reseau["items"].items()],
    }

def _manque_infos(besoins: dict[str, int]) -> list[dict]:
    return [{"ingredient": i, "label": cat.label_ingredient(i), "nombre": n} for i, n in besoins.items()]

def _inventaire_detaille(db: Session, resultat: dict, reseau: dict, villes: dict, batiments: dict, manquants: dict) -> dict:
    """L'inventaire d'un réseau avec, pour chaque item, ce qui le fournit (`de`), ce qui le prend (`vers`) et ce qui en
    manque ; un item demandé que rien ne produit y figure aussi."""
    infos = _inventaire_infos(reseau, villes)
    manque = {}
    for batimentID, besoins in manquants.items():
        if batiments[batimentID].ville_id in reseau["villes"]:
            for ingredient, n in besoins.items():
                item = cat.alternatives(ingredient)[0]
                manque[item] = manque.get(item, 0) + n
    presents = {i["item"] for i in infos["items"]}
    infos["items"] += [{"item": item, "label": label_item(item), "etage": etage(item), "produit": 0, "achete": 0, "pris": 0, "cede": 0, "libre": 0}
                       for item in manque if item not in presents]

    def bout(cle: tuple, nombre: int, achat: bool) -> dict:
        genre, ident = cle
        if genre == "batiment":
            b = batiments[ident]
            return {"genre": genre, "id": ident, "nom": b.nom, "type": b.type, "label": label_batiment(b),
                    "ville": villes[b.ville_id].title, "nombre": nombre}
        cession = db.get(models.ScoreCessions, ident)
        autre = crud.get_civilisation_by_id(db, cession.cedant_id if achat else cession.acheteur_id) if cession else None
        return {"genre": genre, "id": ident, "nom": autre.title if autre else "Une civilisation", "nombre": nombre}

    trajets = resultat["mouvements"].get(reseau["reseau"], {})
    for infos_item in infos["items"]:
        trajet = trajets.get(infos_item["item"], {"de": {}, "vers": {}})
        infos_item["manque"] = manque.get(infos_item["item"], 0)
        infos_item["sans_source"] = bool((cat.ITEMS_FINIS.get(infos_item["item"]) or {}).get("sans_source"))
        infos_item["de"] = [bout(cle, n, True) for cle, n in trajet["de"].items()]
        infos_item["vers"] = [bout(cle, n, False) for cle, n in trajet["vers"].items()]
    return infos

def _alertes(resultat: dict, etat: Etat, batiments: dict, ids: set[int]) -> list[dict]:
    """Productions, réceptions et cessions des bâtiments `ids` qui ne sont pas servies normalement."""
    alertes = []
    for p in etat.productions:
        statut = resultat["productions"].get(p.id, {}).get("statut")
        if p.batiment_id in ids and statut not in (None, "servie"):
            alertes.append({"genre": "production", "batiment_id": p.batiment_id, "nom": batiments[p.batiment_id].nom,
                            "item": p.item, "label": label_item(p.item), "statut": statut})
    for r in etat.receptions:
        statut = resultat["receptions"].get(r.id, {}).get("statut")
        if r.receveur_id in ids and statut not in (None, "servie"):
            alertes.append({"genre": "reception", "batiment_id": r.receveur_id, "nom": batiments[r.receveur_id].nom,
                            "item": r.item, "label": label_item(r.item), "statut": statut})
    return alertes

def score_ville(db: Session, user, villeID: int) -> dict:
    cloturer_echues(db)
    ville = _require_ville(db, user, villeID)
    civilisationID = ville.civilisation_id
    etat, villes, batiments = charger(db, civilisationID)
    resultat = calculer(etat)
    details = peut_voir_details(db, user, civilisationID)
    religions = _religions(db, [b.religion_id for b in batiments.values()])
    commerces = _commerces(db, user, [b.commerce_id for b in batiments.values() if b.ville_id == villeID])
    anomalies = _anomalies_par_batiment(resultat, etat) if details else {}

    groupeID = resultat["villes"][villeID]["groupe"]
    groupe = next(g for g in resultat["groupes"] if g["id"] == groupeID)
    visibles = {v.id for v in villes.values() if details or _ville_visible(db, user, v)}
    score = resultat["villes"][villeID]

    donnees = {
        "ville": {"id": ville.id, "title": ville.title, "civilisation_id": civilisationID},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "details": details,
        "score": {**score, "religions": _religions_score(score, religions)},
        "groupe": {
            "villes": [{"id": v, "title": villes[v].title} for v in groupe["villes"] if v in visibles],
            "total": groupe["total"],
            "partages": groupe["partages"],
            "plafond_UM": groupe["plafond_UM"],
            "UM_retenues": groupe["UM_retenues"],
        },
        "batiments": [_batiment_infos(b, resultat, etat, religions, villes, details, anomalies, db, commerces)
                      for b in batiments.values() if b.ville_id == villeID],
        "connexions": connexions_ville(db, user, ville, resultat, details),
    }
    if details:
        # Inventaire du réseau de la ville (toutes les villes reliées partagent le même)
        reseau = next(r for r in resultat["inventaire"] if villeID in r["villes"])
        manquants = items_manquants(etat, resultat)
        donnees["inventaire"] = _inventaire_detaille(db, resultat, reseau, villes, batiments, manquants)
        for infos in donnees["batiments"]:
            infos["manque"] = _manque_infos(manquants.get(infos["id"], {}))
        donnees["alertes"] = _alertes(resultat, etat, batiments, {b.id for b in batiments.values() if b.ville_id == villeID})
        donnees["conseils"] = conseils.conseils(villeID, resultat, etat, batiments)
    return donnees

def score_civilisation(db: Session, user, civilisationID: int) -> dict:
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    cloturer_echues(db)
    etat, villes, batiments = charger(db, civilisationID)
    resultat = calculer(etat)
    details = peut_voir_details(db, user, civilisationID)
    # Les villes des civilisations liées par des cessions sont chargées aussi : seules les siennes s'affichent
    visibles = {v.id for v in villes.values() if v.civilisation_id == civilisationID and (details or _ville_visible(db, user, v))}
    religions = _religions(db, [b.religion_id for b in batiments.values()])
    total = resultat["civilisations"].get(civilisationID) or {"UC": 0, "UC_total": 0, "UM": 0, "UR": {}, "UR_total": 0}
    nombre = {}
    for b in batiments.values():
        nombre[b.ville_id] = nombre.get(b.ville_id, 0) + 1
    donnees = {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "details": details,
        # Total de toute la civilisation, villes privées comprises (comme la population officielle)
        "total": {**total, "religions": _religions_score(total, religions)},
        "villes": [
            {"id": villeID, "title": villes[villeID].title, "is_capital": villes[villeID].is_capital,
             "batiments": nombre.get(villeID, 0), "groupe": score["groupe"],
             **{cle: score[cle] for cle in ("UC", "UC_total", "UM", "UM_retenues", "UR_total")}}
            for villeID, score in sorted(resultat["villes"].items(), key=lambda e: villes[e[0]].title.lower())
            if villeID in visibles
        ],
        "groupes": [
            {"villes": [v for v in g["villes"] if v in visibles], "total": g["total"], "plafond_UM": g["plafond_UM"], "UM_retenues": g["UM_retenues"]}
            for g in resultat["groupes"] if g["civilisation_id"] == civilisationID and len([v for v in g["villes"] if v in visibles]) > 1
        ],
    }
    if details:
        # Un inventaire par réseau de villes reliées ; la plupart des civilisations n'en ont qu'un
        donnees["inventaire"] = [_inventaire_infos(r, villes) for r in resultat["inventaire"] if r["civilisation_id"] == civilisationID]
        donnees["alertes"] = _alertes(resultat, etat, batiments, {b.id for b in batiments.values()
                                                                   if villes[b.ville_id].civilisation_id == civilisationID})
    return donnees

#endregion
#region Déclaration

def _nom(valeur, type_: str) -> str:
    """Nom facultatif : laissé vide, le bâtiment prend le libellé de son type (« Forge », « Immeuble »…)."""
    nom = (valeur or "").strip() if isinstance(valeur, str) else ""
    if not nom:
        return (cat.batiment(type_) or {}).get("label", type_)
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom du bâtiment ne doit pas dépasser {NOM_MAX} caractères")
    return nom

def _champs(db: Session, type_: str, body: dict) -> dict:
    """Champs propres au type (religion, animaux, nombre) ; ceux qui ne le concernent pas sont vidés."""
    champs = (cat.batiment(type_) or {}).get("champs") or ()
    valeurs = {"religion_id": None, "animaux": None, "nombre": None}
    if "religion" in champs:
        religionID = body.get("religion_id")
        if not religionID or not crud.get_religion_by_id(db, religionID):
            raise HTTPException(status_code=400, detail="Choisissez la religion du bâtiment")
        valeurs["religion_id"] = religionID
    if "animaux" in champs:
        animaux = body.get("animaux")
        if not isinstance(animaux, dict):
            raise HTTPException(status_code=400, detail="Indiquez les animaux du pâturage")
        propres = {}
        for espece, nombre in animaux.items():
            if espece not in cat.ESPECES:
                raise HTTPException(status_code=400, detail=f"Espèce inconnue : {espece}")
            if not isinstance(nombre, int) or isinstance(nombre, bool) or nombre < 0 or nombre > ANIMAUX_MAX:
                raise HTTPException(status_code=400, detail=f"Nombre de {cat.ESPECES[espece]['label'].lower()} invalide")
            if nombre:
                propres[espece] = nombre
        if not cat.especes_valides(propres):
            raise HTTPException(status_code=400, detail=f"Un pâturage abrite au moins {cat.ANIMAUX_MIN} animaux d'une même espèce")
        valeurs["animaux"] = json.dumps(propres, ensure_ascii=False)
    if type_ in cat.COMPTES and body.get("nombre") is not None:
        nombre = body["nombre"]
        if not isinstance(nombre, int) or isinstance(nombre, bool) or not 0 <= nombre <= cat.COMPTE_MAX:
            raise HTTPException(status_code=400, detail=f"Le nombre de {cat.COMPTES[type_]['plusieurs']} va de 0 à {cat.COMPTE_MAX}")
        valeurs["nombre"] = nombre
    return valeurs

def _commerce_exploitant(db: Session, user, type_: str, commerceID, actuel: int | None = None) -> int | None:
    """Commerce choisi pour une source (aucun : None) ; ignoré pour un autre bâtiment."""
    if not commerceID or (cat.batiment(type_) or {}).get("categorie") != "source":
        return None
    if commerceID != actuel:
        if commerceID not in _commerces(db, user, [commerceID]):
            raise HTTPException(status_code=400, detail="Le commerce choisi n'existe pas")
        if not _gere_commerce(db, user, commerceID):
            raise HTTPException(status_code=403, detail="Vous ne pouvez confier une source qu'à un commerce que vous dirigez")
    return commerceID

def _notifier_exploitant(db: Session, user, commerceID: int | None, titre: str, texte: str):
    if not commerceID:
        return
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "commerce", commerceID), "commerce",
                                    titre, texte, f"/commerce/{commerceID}#sources", sauf=user.id)
    except Exception as e:
        db.rollback()
        print(f"Notification du commerce exploitant non envoyée : {e}")

def _changement_exploitant(db: Session, user, batiment: models.ScoreBatiments, ville: models.Villes, avant: int | None):
    if batiment.commerce_id == avant:
        return
    texte = f"« {batiment.nom} » ({label_batiment(batiment)}), à {ville.title}"
    _notifier_exploitant(db, user, avant, "Une source n'est plus exploitée par votre commerce", texte)
    _notifier_exploitant(db, user, batiment.commerce_id, "Une source est confiée à votre commerce", texte)

def description(db: Session, b: models.ScoreBatiments) -> str:
    """Texte lisible d'un bâtiment pour l'historique : « Immeuble », « Temple (Église de l'Aube) »."""
    texte = label_batiment(b)
    if b.religion_id:
        religion = crud.get_religion_by_id(db, b.religion_id)
        texte += f" ({religion.title if religion else 'religion supprimée'})"
    if b.commerce_id:
        commerce = crud.get_commerce_by_id(db, b.commerce_id)
        # L'historique d'une ville est public : un commerce privé n'y est pas nommé
        texte += f", exploité par {commerce.title if commerce.is_public is not False else 'un commerce privé'}" if commerce else ""
    animaux = lire_animaux(b.animaux)
    if animaux:
        texte += " : " + ", ".join(f"{n} {cat.ESPECES[e]['label'].lower()}" for e, n in animaux.items() if e in cat.ESPECES)
    if b.nombre is not None and b.type in cat.COMPTES:
        texte += f" : {b.nombre} {cat.COMPTES[b.type]['plusieurs' if b.nombre > 1 else 'un']}"
    if b.interieur_remparts:
        texte += ", dans les remparts"
    return texte

def _noter(db: Session, user, villeID: int, champs: list):
    # L'historique ne doit jamais faire échouer la déclaration elle-même
    try:
        crud_historique.noter(db, user, "ville", villeID, [c for c in champs if c["avant"] != c["apres"]], action="batiments")
    except Exception as e:
        db.rollback()
        print(f"Historique des bâtiments non enregistré (ville {villeID}) : {e}")

def _champ(cle: str, label: str, avant, apres) -> dict:
    return {"champ": cle, "label": label, "format": "valeur", "avant": avant, "apres": apres}

def _compte_items(besoins: dict[str, int]) -> str:
    return ", ".join(f"{n} × {cat.label_ingredient(item)}" for item, n in besoins.items() if n > 0)

def _message_manque(db: Session, perte: dict, etat: Etat, resultat: dict, nouveau=None) -> str:
    """« Forge du Val : il manque 1 × Minerai dans l'inventaire » (ou « … dans une ville coupée »). `nouveau` : bâtiment simulé, absent de la base."""
    def batiment(batimentID):
        return nouveau if nouveau and nouveau.id == batimentID else db.get(models.ScoreBatiments, batimentID)

    genre, ident = perte["genre"], perte["id"]
    detail = resultat[genre][ident]
    if genre == "productions":
        production = next(p for p in etat.productions if p.id == ident)
        b = batiment(production.batiment_id)
        besoins = {item: n * (detail["quantite"] - detail["produits"]) for item, n in cat.entrees(b.type, production.item).items()} if b else {}
        qui = f"« {b.nom} »" if b else "Une production"
    elif genre == "receptions":
        reception = next(r for r in etat.receptions if r.id == ident)
        b = batiment(reception.receveur_id)
        besoins = {reception.item: 1}
        qui = f"« {b.nom} »" if b else "Une réception"
    else:
        cession = next(c for c in etat.cessions if c.id == ident)
        acheteur = crud.get_civilisation_by_id(db, cession.acheteur_id)
        if detail["statut"] == "sans_liaison":
            return f"Cession à {acheteur.title if acheteur else 'une civilisation'} : aucune liaison commerciale ne la porte."
        besoins = {cession.item: detail["nombre"] - detail["servies"]}
        qui = f"La cession à {acheteur.title if acheteur else 'une civilisation'}"
    ou = "dans une ville coupée de son réseau" if detail["statut"] == "suspendue" else "dans l'inventaire"
    return f"{qui} : il manque {_compte_items(besoins) or 'des items'} {ou}."

def _refus(db: Session, avant: dict, apres: dict, etat: Etat, visees: set, cessions: bool = True, nouveau=None) -> str | None:
    """Pourquoi une modification est refusée (voir _appliquer), ou None."""
    nouvelles = nouvelles_anomalies(avant, apres)
    if nouvelles:
        return " ".join(dict.fromkeys(a["message"] for a in nouvelles))
    pertes = [p for p in manques(avant, apres)
              if (p["genre"], p["id"]) in visees or (cessions and p["genre"] == "cessions")]
    return " ".join(dict.fromkeys(_message_manque(db, p, etat, apres, nouveau) for p in pertes)) or None

def _appliquer(db: Session, civilisationID: int, modification, avec=(), declarees=None, cessions: bool = True):
    """Applique `modification()` dans la session, refuse si elle crée une anomalie ou si l'inventaire ne suffit pas,
    sinon valide. `avec` : autres civilisations concernées (connexion entre deux civilisations, cession).

    L'inventaire n'est jamais négatif : sont refusées une déclaration qui demande plus qu'il n'y a (`declarees()`,
    appelée après la modification : les { (genre, id) } déclarés), et, si `cessions`, toute modification qui ferait
    manquer une cession en cours (elle engage envers une autre civilisation). Les autres demandes qu'une modification
    prive d'items (une forge qui produit moins, une source supprimée) passent en manque : elles reviendront quand
    l'inventaire le permettra, et le site les signale."""
    avec = tuple(c for c in avec if c and c != civilisationID) or _voisines(db, civilisationID)
    avant = calculer(charger(db, civilisationID, avec)[0])
    try:
        resultat = modification()
        db.flush()
        etat = charger(db, civilisationID, avec)[0]
        apres = calculer(etat)
        refus = _refus(db, avant, apres, etat, declarees() if declarees else set(), cessions)
        if refus:
            raise HTTPException(status_code=400, detail=refus)
        db.commit()
    except Exception:
        db.rollback()
        raise
    for civID in (civilisationID, *avec):
        synchroniser(db, civID)
    return resultat

def _voisines(db: Session, civilisationID: int) -> tuple:
    """Civilisations reliées à celle-ci par une connexion : un port retiré peut rendre leur connexion
    invalide, il faut donc vérifier les deux bouts."""
    villes = [v.id for v in _villes(db, civilisationID)]
    if not villes:
        return ()
    C = models.ScoreConnexions
    autres = set()
    for c in db.exec(select(C).where(col(C.ville_a).in_(villes) | col(C.ville_b).in_(villes), col(C.status).in_(CONNEXIONS_ACTIVES))).all():
        for villeID in (c.ville_a, c.ville_b):
            ville = crud.get_ville_by_id(db, villeID)
            if ville and ville.civilisation_id and ville.civilisation_id != civilisationID:
                autres.add(ville.civilisation_id)
    return tuple(sorted(autres))

def _productions_de(db: Session, batimentID: int) -> list[models.ScoreProductions]:
    P = models.ScoreProductions
    return db.exec(select(P).where(P.batiment_id == batimentID).order_by(P.id)).all()

def _receptions_de(db: Session, batimentID: int) -> list[models.ScoreReceptions]:
    R = models.ScoreReceptions
    return db.exec(select(R).where(R.receveur_id == batimentID).order_by(R.id)).all()

def _elaguer_choix(db: Session, paturage: models.ScoreBatiments):
    # Pâturage qui a changé d'animaux : son item choisi n'est gardé que si ses espèces le produisent encore
    produits = cat.items_bruts_produits(paturage.type, lire_animaux(paturage.animaux))
    for ligne in _productions_de(db, paturage.id):
        if ligne.item not in produits:
            db.delete(ligne)

def _exiger_disponible(type_: str):
    if not cat.disponible(type_):
        raise HTTPException(status_code=400, detail="Ce bâtiment n'est pas disponible pour le moment")

def creer_batiment(db: Session, user, body: dict) -> dict:
    ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    if not ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _require_modifier(db, user, ville.civilisation_id)
    type_ = body.get("type")
    if not cat.batiment(type_):
        raise HTTPException(status_code=400, detail="Choisissez un type de bâtiment de la liste")
    _exiger_disponible(type_)
    batiment = models.ScoreBatiments(
        ville_id=ville.id, type=type_, nom=_nom(body.get("nom"), type_), **_champs(db, type_, body),
        interieur_remparts=bool(body.get("interieur_remparts")) if body.get("interieur_remparts") is not None else None,
        commerce_id=_commerce_exploitant(db, user, type_, body.get("commerce_id")),
        created_by=user.id,
    )

    # Ce qu'il produit ou reçoit, facultatif, s'enregistre avec lui : tout ou rien
    productions, receptions = _demandes(type_, lire_animaux(batiment.animaux), body)

    def ajouter():
        db.add(batiment)
        db.flush()
        _remplacer(db, batiment.id, productions, receptions)
        return batiment

    _appliquer(db, ville.civilisation_id, ajouter, declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    db.refresh(batiment)
    _noter(db, user, ville.id, [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", None, description(db, batiment)),
                                *_champs_demandes(batiment, (None, None), _textes_demandes(db, batiment.id))])
    _changement_exploitant(db, user, batiment, ville, None)
    return score_ville(db, user, ville.id)

def modifier_batiment(db: Session, user, batimentID: int, body: dict) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if "type" in body and body["type"] != batiment.type:
        raise HTTPException(status_code=400, detail="Le type d'un bâtiment ne change pas : supprimez-le et déclarez-en un autre")
    if "ville_id" in body and body["ville_id"] != batiment.ville_id:
        raise HTTPException(status_code=400, detail="Un bâtiment ne change pas de ville : supprimez-le et déclarez-le dans l'autre")
    avant_texte, avant_nom = description(db, batiment), batiment.nom
    actuels = {"religion_id": batiment.religion_id, "animaux": lire_animaux(batiment.animaux), "nombre": batiment.nombre}
    valeurs = _champs(db, batiment.type, {**actuels, **{k: v for k, v in body.items() if k in actuels}})
    nom = _nom(body["nom"], batiment.type) if "nom" in body else batiment.nom
    avant_commerce = batiment.commerce_id
    commerceID = _commerce_exploitant(db, user, batiment.type, body["commerce_id"], avant_commerce) if "commerce_id" in body else avant_commerce

    productions, receptions = _demandes(batiment.type, lire_animaux(valeurs["animaux"]), body, _actuels(db, batiment))
    avant_demandes = _textes_demandes(db, batiment.id)

    def modifier():
        batiment.nom, batiment.commerce_id = nom, commerceID
        batiment.religion_id, batiment.animaux, batiment.nombre = valeurs["religion_id"], valeurs["animaux"], valeurs["nombre"]
        if "interieur_remparts" in body:
            batiment.interieur_remparts = bool(body["interieur_remparts"]) if body["interieur_remparts"] is not None else None
        batiment.updated_at = dt.datetime.now()
        db.add(batiment)
        db.flush()
        if batiment.type == "paturage":
            _elaguer_choix(db, batiment)
        _remplacer(db, batiment.id, productions, receptions)

    _appliquer(db, ville.civilisation_id, modifier, declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    db.refresh(batiment)
    apres_texte = description(db, batiment)
    champs = [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", avant_texte, apres_texte)]
    if nom != avant_nom:
        champs.append(_champ(f"nom-{batiment.id}", f"Nom du bâtiment « {batiment.nom} »", avant_nom, nom))
    champs += _champs_demandes(batiment, avant_demandes, _textes_demandes(db, batiment.id))
    _noter(db, user, ville.id, champs)
    _changement_exploitant(db, user, batiment, ville, avant_commerce)
    return score_ville(db, user, ville.id)

def _gere_commerce(db: Session, user, commerceID: int) -> bool:
    return bool(user and not user.is_disabled) and (
        is_moderateur(user) or user.id in crud_notifications.gestionnaires(db, "commerce", commerceID))

def sources_commerce(db: Session, user, commerceID: int) -> dict:
    """Sources qu'exploite un commerce : celles des villes visibles, ou toutes pour les membres du commerce. Ce qu'elles
    produisent est réservé, comme sur la fiche de la ville, à la civilisation, et aux membres du commerce."""
    commerce = crud.get_commerce_by_id(db, commerceID)
    if not commerce or not crud_historique.peut_voir(db, user, "commerce", commerce):
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    gere = _gere_commerce(db, user, commerceID)
    membre = gere or bool(user and not user.is_disabled and crud.get_member_of_commerce(db, commerceID, user.id))
    B = models.ScoreBatiments
    calculs, sources = {}, []
    for b in db.exec(select(B).where(B.commerce_id == commerceID).order_by(B.nom)).all():
        ville = crud.get_ville_by_id(db, b.ville_id)
        visible = bool(ville) and _ville_visible(db, user, ville)
        if not ville or not (visible or membre):
            continue
        source = {
            "id": b.id, "nom": b.nom, "type": b.type, "label": label_batiment(b), "categorie": "source",
            "occupe": b.occupe_par is not None,
            "ville": {"id": ville.id, "title": ville.title, "visible": visible},
            "civilisation": _civilisation_courte(db, ville.civilisation_id),
        }
        if membre or peut_voir_details(db, user, ville.civilisation_id):
            if ville.civilisation_id not in calculs:
                calculs[ville.civilisation_id] = calculer(charger(db, ville.civilisation_id)[0])["batiments"]
            production = calculs[ville.civilisation_id].get(b.id, {}).get("production") or {}
            source["production"] = [{"item": i, "label": label_item(i), "nombre": n} for i, n in production.items() if n]
        sources.append(source)
    return {"peut_retirer": gere, "sources": sources}

def retirer_commerce(db: Session, user, batimentID: int) -> dict:
    """Les dirigeants du commerce cessent d'exploiter une source (sans droit sur la civilisation)."""
    batiment = db.get(models.ScoreBatiments, batimentID)
    commerceID = batiment.commerce_id if batiment else None
    if not commerceID:
        raise HTTPException(status_code=404, detail="Aucun commerce n'exploite cette source")
    if not _gere_commerce(db, user, commerceID):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants du commerce peuvent cesser d'exploiter cette source")
    ville = crud.get_ville_by_id(db, batiment.ville_id)
    avant = description(db, batiment)
    batiment.commerce_id = None
    batiment.updated_at = dt.datetime.now()
    db.add(batiment)
    db.commit()
    db.refresh(batiment)
    _noter(db, user, batiment.ville_id, [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", avant, description(db, batiment))])
    if ville:
        commerce = crud.get_commerce_by_id(db, commerceID)
        _notifier_civilisation(db, user, ville.civilisation_id, f"{commerce.title} n'exploite plus une de vos sources",
                               f"« {batiment.nom} », à {ville.title}", ville.id)
    return sources_commerce(db, user, commerceID)

def marche_manquant(db: Session, villeID: int, sauf: int | None = None) -> bool:
    """Une zone commerciale demande un marché dans sa ville (sauf : celui que l'on retire). Marché désactivé par les
    administrateurs : rien n'est exigé."""
    B = models.ScoreBatiments
    return cat.disponible("marche") and not db.exec(select(B.id).where(B.ville_id == villeID, B.type == "marche", B.id != (sauf or 0))).first()

def supprimer_batiment(db: Session, user, batimentID: int) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if batiment.occupe_par is not None or db.exec(select(models.ScoreOccupations).where(
            models.ScoreOccupations.batiment_id == batiment.id, models.ScoreOccupations.status == "contestee")).first():
        raise HTTPException(status_code=400, detail="Ce bâtiment est occupé (ou sa reprise est contestée) : reprenez-le d'abord en RP")
    if batiment.type == "marche" and crud.get_cartographies_by_types(db, "commerciale", ville.id, limit=1) and marche_manquant(db, ville.id, sauf=batiment.id):
        raise HTTPException(status_code=400, detail="C'est le seul marché de la ville, et ses zones commerciales en ont besoin : effacez-les d'abord de la carte")
    texte, nom = description(db, batiment), batiment.nom

    def supprimer():
        crud_nettoyage.supprimer_batiment_score(db, batiment.id)

    # Ce qui puisait dans sa production passe en manque ; une cession qu'il fournissait empêche de le supprimer
    _appliquer(db, ville.civilisation_id, supprimer)
    _noter(db, user, ville.id, [_champ(f"batiment-{batimentID}", f"Bâtiment « {nom} »", texte, None)])
    return score_ville(db, user, ville.id)

def _production_texte(lignes) -> str | None:
    return ", ".join(f"{l.quantite} × {label_item(l.item)}" for l in lignes) or None

def _productions_voulues(type_: str, animaux: dict, body: dict) -> dict[str, int]:
    """{ item: quantité } demandé par `productions` (atelier) ou `item` (source), vérifié."""
    info = cat.batiment(type_) or {}
    if info.get("categorie") == "bonus":
        maximum = cat.production_max(type_)
        demandees = body.get("productions")
        if not isinstance(demandees, dict):
            raise HTTPException(status_code=400, detail="Indiquez ce que produit l'atelier, recette par recette")
        recettes = cat.recettes(type_)
        voulues = {}
        for item, nombre in demandees.items():
            if item not in recettes:
                raise HTTPException(status_code=400, detail=f"{info['label']} ne produit pas : {label_item(item)}")
            if not isinstance(nombre, int) or isinstance(nombre, bool) or not 0 <= nombre <= maximum:
                raise HTTPException(status_code=400, detail=f"{label_item(item)} : un nombre de 0 à {maximum}")
            if nombre:
                voulues[item] = nombre
        if sum(voulues.values()) > maximum:
            raise HTTPException(status_code=400, detail=f"{info['label']} produit au plus {maximum} items en tout")
        return voulues
    if info.get("categorie") == "source":
        produits = cat.items_bruts_produits(type_, animaux)
        item = body.get("item")
        if item not in produits:
            raise HTTPException(status_code=400, detail=f"{info['label']} produit l'un de ces items : "
                                + ", ".join(label_item(i) for i in produits))
        return {item: cat.places_source(type_, animaux)}
    raise HTTPException(status_code=400, detail="Seuls une source et un atelier déclarent ce qu'ils produisent")

def _receptions_voulues(type_: str, items) -> list[str]:
    """Items reçus demandés, vérifiés : finis ou complexes, de ceux que ce bâtiment reçoit, ses emplacements au plus."""
    label = (cat.batiment(type_) or {}).get("label", type_)
    if type_ not in cat.receveurs():
        raise HTTPException(status_code=400, detail=f"{label} ne reçoit pas d'items")
    if not isinstance(items, list) or any(not isinstance(i, str) for i in items):
        raise HTTPException(status_code=400, detail="Liste d'items invalide")
    place = cat.emplacements(type_)
    if len(items) > place:
        raise HTTPException(status_code=400, detail=f"{label} reçoit au plus {place} item{'s' if place > 1 else ''}")
    for item in items:
        info = cat.item(item)
        if info is None or type_ not in info["donne_a"]:
            raise HTTPException(status_code=400, detail=f"{label_item(item)} ne se donne pas à : {label}")
    return list(items)

def _actuels(db: Session, batiment: models.ScoreBatiments) -> tuple[dict, list]:
    """(productions, items reçus) déjà déclarés : un item désactivé depuis se garde, sans pouvoir augmenter."""
    productions = {p.item: p.quantite for p in _productions_de(db, batiment.id)}
    if not productions and (item := _item_source(batiment.type, lire_animaux(batiment.animaux))):
        productions = {item: cat.TAUX_MAX}
    return productions, [r.item for r in _receptions_de(db, batiment.id)]

def _verifier_actifs(type_: str, productions: dict | None, receptions: list | None, actuels: tuple[dict, list]):
    source = (cat.batiment(type_) or {}).get("categorie") == "source"
    for item, nombre in (productions or {}).items():
        ouvert = cat.item_actif(item) if source else cat.recette_active(type_, item)
        if not ouvert and (item not in actuels[0] or (not source and nombre > actuels[0][item])):
            raise HTTPException(status_code=400, detail=f"{label_item(item)} : production indisponible pour le moment")
    for item in set(receptions or ()):
        if not cat.item_actif(item) and receptions.count(item) > actuels[1].count(item):
            raise HTTPException(status_code=400, detail=f"{label_item(item)} n'est pas disponible pour le moment")

def _demandes(type_: str, animaux: dict, body: dict, actuels: tuple[dict, list] = ({}, [])) -> tuple[dict | None, list | None]:
    """(productions, réceptions) que `body` déclare ; None : il n'en parle pas. actuels : celles du bâtiment modifié."""
    productions = _productions_voulues(type_, animaux, body) if body.get("productions") is not None or body.get("item") is not None else None
    receptions = _receptions_voulues(type_, body["items"]) if body.get("items") is not None else None
    possibles = cat.items_bruts_produits(type_, animaux)
    if productions is None and possibles and not any(i in possibles for i in actuels[0]) and not cat.item_actif(possibles[0]):
        # Source sans choix : elle prendrait son premier item, désactivé ; elle prend le premier qui est ouvert
        item = next((i for i in possibles if cat.item_actif(i)), possibles[0])
        productions = {item: cat.places_source(type_, animaux)}
    _verifier_actifs(type_, productions, receptions, actuels)
    return productions, receptions

def _remplacer(db: Session, batimentID: int, productions: dict | None, receptions: list | None):
    # Une ligne qui reste garde son ancienneté (l'ordre de service)
    if productions is not None:
        restantes = dict(productions)
        for ligne in _productions_de(db, batimentID):
            if ligne.item in restantes:
                ligne.quantite, ligne.updated_at = restantes.pop(ligne.item), dt.datetime.now()
                db.add(ligne)
            else:
                db.delete(ligne)
        for item, nombre in restantes.items():
            db.add(models.ScoreProductions(batiment_id=batimentID, item=item, quantite=nombre))
    if receptions is not None:
        restants = list(receptions)
        for ligne in _receptions_de(db, batimentID):
            if ligne.item in restants:
                restants.remove(ligne.item)
            else:
                db.delete(ligne)
        for item in restants:
            db.add(models.ScoreReceptions(receveur_id=batimentID, item=item))

def _declarees(db: Session, batimentID: int, productions, receptions) -> set[tuple]:
    visees = {("productions", l.id) for l in _productions_de(db, batimentID)} if productions is not None else set()
    return visees | ({("receptions", l.id) for l in _receptions_de(db, batimentID)} if receptions is not None else set())

def _textes_demandes(db: Session, batimentID: int) -> tuple[str | None, str | None]:
    return (_production_texte(_productions_de(db, batimentID)),
            ", ".join(label_item(r.item) for r in _receptions_de(db, batimentID)) or None)

def _champs_demandes(batiment, avant: tuple, apres: tuple) -> list[dict]:
    return [_champ(f"production-{batiment.id}", f"Production de « {batiment.nom} »", avant[0], apres[0]),
            _champ(f"receptions-{batiment.id}", f"Items reçus par « {batiment.nom} »", avant[1], apres[1])]

def _definir(db: Session, user, batiment, ville, productions, receptions) -> dict:
    avant = _textes_demandes(db, batiment.id)
    _appliquer(db, ville.civilisation_id, lambda: _remplacer(db, batiment.id, productions, receptions),
               declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    _noter(db, user, ville.id, _champs_demandes(batiment, avant, _textes_demandes(db, batiment.id)))
    return score_ville(db, user, ville.id)

def definir_production(db: Session, user, batimentID: int, body: dict) -> dict:
    """Atelier : { productions: { item: quantité } } (PRODUCTION_MAX items en tout ; 0 ou absent : il ne le produit
    pas) ; source : { item } (le type d'item brut qu'elle produit, parmi les possibles). Refusé si l'inventaire ne suffit
    pas."""
    batiment, ville = _require_batiment(db, user, batimentID)
    productions = _productions_voulues(batiment.type, lire_animaux(batiment.animaux), body)
    _verifier_actifs(batiment.type, productions, None, _actuels(db, batiment))
    return _definir(db, user, batiment, ville, productions, None)

def definir_receptions(db: Session, user, batimentID: int, items: list) -> dict:
    """Items finis ou complexes que reçoit un bâtiment civil, militaire ou religieux (ses emplacements au plus ; le même
    peut revenir). Refusé si l'inventaire ne suffit pas."""
    batiment, ville = _require_batiment(db, user, batimentID)
    receptions = _receptions_voulues(batiment.type, items)
    _verifier_actifs(batiment.type, None, receptions, _actuels(db, batiment))
    return _definir(db, user, batiment, ville, None, receptions)

def simuler_batiment(db: Session, user, body: dict) -> dict:
    """Ce que donnerait une déclaration (`type`) ou une modification (`batiment_id`), sans rien écrire : { refus (le
    message que donnerait l'enregistrement, ou None), score: { UC, UM, UR: { avant, apres } }, UM_declarees, plafonne,
    inventaire: [{ item, label, avant, apres }] (items libres du réseau qui changent), disponibles: { item: nombre }
    (libres, plus ce que ce bâtiment prend), retablis et en_manque: [{ id, nom }] (les autres bâtiments) }."""
    if body.get("batiment_id"):
        batiment, ville = _require_batiment(db, user, body["batiment_id"])
        type_, nom, religionID, animaux = batiment.type, batiment.nom, batiment.religion_id, lire_animaux(batiment.animaux)
    else:
        ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
        if not ville:
            raise HTTPException(status_code=404, detail="La ville n'existe pas")
        _require_modifier(db, user, ville.civilisation_id)
        batiment, type_, religionID, animaux = None, body.get("type"), None, {}
        if not cat.batiment(type_):
            raise HTTPException(status_code=400, detail="Choisissez un type de bâtiment de la liste")
        nom = _nom(body.get("nom"), type_)
    religionID = body.get("religion_id") or religionID
    animaux = body["animaux"] if body.get("animaux") is not None else animaux
    etat, villes, batiments = charger(db, ville.civilisation_id, _voisines(db, ville.civilisation_id))
    avant = calculer(etat)
    refus = None
    try:
        if not batiment:
            _exiger_disponible(type_)
        _champs(db, type_, {"religion_id": religionID, "animaux": animaux})
        productions, receptions = _demandes(type_, animaux, body, _actuels(db, batiment) if batiment else ({}, []))
    except HTTPException as e:
        refus, productions, receptions = e.detail, None, None

    # Les nouvelles lignes se rangent après toutes les autres, comme à l'enregistrement
    neuf = 1 + max([b.id for b in etat.batiments] + [p.id for p in etat.productions] + [r.id for r in etat.receptions], default=0)
    ident = batiment.id if batiment else neuf
    if batiment:
        apres_batiments = [replace(b, religion_id=religionID, animaux=animaux) if b.id == ident else b for b in etat.batiments]
    else:
        apres_batiments = [*etat.batiments, Batiment(id=ident, ville_id=ville.id, type=type_, religion_id=religionID, animaux=animaux)]
    lignes_p, lignes_r = list(etat.productions), list(etat.receptions)
    if type_ == "paturage":
        possibles = cat.items_bruts_produits(type_, animaux)
        lignes_p = [p for p in lignes_p if p.batiment_id != ident or p.item in possibles]
    if productions is not None:
        gardees = [replace(p, quantite=productions[p.item]) for p in lignes_p if p.batiment_id == ident and p.item in productions]
        connus = {p.item for p in gardees}
        nouvelles = [Production(id=neuf + n, batiment_id=ident, item=item, quantite=q)
                     for n, (item, q) in enumerate(productions.items()) if item not in connus]
        lignes_p = [p for p in lignes_p if p.batiment_id != ident] + gardees + nouvelles
    if receptions is not None:
        restants, gardees = list(receptions), []
        for r in lignes_r:
            if r.receveur_id == ident and r.item in restants:
                restants.remove(r.item)
                gardees.append(r)
        nouvelles = [Reception(id=neuf + n, receveur_id=ident, item=item) for n, item in enumerate(restants)]
        lignes_r = [r for r in lignes_r if r.receveur_id != ident] + gardees + nouvelles
    simule = replace(etat, batiments=apres_batiments, productions=lignes_p, receptions=lignes_r)
    apres = calculer(simule)
    if refus is None:
        visees = {("productions", p.id) for p in lignes_p if p.batiment_id == ident} if productions is not None else set()
        visees |= {("receptions", r.id) for r in lignes_r if r.receveur_id == ident} if receptions is not None else set()
        refus = _refus(db, avant, apres, simule, visees, nouveau=SimpleNamespace(id=ident, nom=nom, type=type_))

    def libres(resultat):
        reseau = next(r for r in resultat["inventaire"] if ville.id in r["villes"])
        return {item: compte["libre"] for item, compte in reseau["items"].items()}
    libres_avant, libres_apres = libres(avant), libres(apres)
    disponibles = dict(libres_apres)
    for item, trajet in apres["mouvements"][apres["villes"][ville.id]["groupe"]].items():
        disponibles[item] = disponibles.get(item, 0) + trajet["vers"].get(("batiment", ident), 0)
    manque_avant, manque_apres = items_manquants(etat, avant), items_manquants(simule, apres)
    # Seulement les bâtiments de cette civilisation : ceux d'une voisine ne regardent pas ses dirigeants
    autres = [b for b in batiments.values() if b.id != ident and villes[b.ville_id].civilisation_id == ville.civilisation_id]
    score_avant, score_apres = avant["villes"][ville.id], apres["villes"][ville.id]
    return {
        "refus": refus,
        "score": {unite: {"avant": score_avant[cle], "apres": score_apres[cle]}
                  for unite, cle in (("UC", "UC"), ("UM", "UM_retenues"), ("UR", "UR_total"))},
        "UM_declarees": score_apres["UM"],
        "plafonne": score_apres["UM_retenues"] < score_apres["UM"],
        "inventaire": [{"item": i, "label": label_item(i), "avant": libres_avant.get(i, 0), "apres": libres_apres.get(i, 0)}
                       for i in sorted({*libres_avant, *libres_apres}) if libres_avant.get(i, 0) != libres_apres.get(i, 0)],
        "disponibles": {i: n for i, n in disponibles.items() if n},
        "retablis": [{"id": b.id, "nom": b.nom} for b in autres if b.id in manque_avant and b.id not in manque_apres],
        "en_manque": [{"id": b.id, "nom": b.nom} for b in autres if b.id not in manque_avant and b.id in manque_apres],
    }

#endregion
#region Connexions

def _require_connexion(db: Session, connexionID: int):
    """(connexion, ville_a, ville_b) ; 404 si l'une manque."""
    connexion = db.get(models.ScoreConnexions, connexionID)
    a = crud.get_ville_by_id(db, connexion.ville_a) if connexion else None
    b = crud.get_ville_by_id(db, connexion.ville_b) if connexion else None
    if not connexion or not a or not b:
        raise HTTPException(status_code=404, detail="La connexion n'existe pas")
    return connexion, a, b

def _cotes(db: Session, user, a: models.Villes, b: models.Villes) -> set[int]:
    """Civilisations des deux bouts au nom desquelles l'utilisateur agit (les deux pour un modérateur RP)."""
    return {v.civilisation_id for v in (a, b) if peut_modifier(db, user, v.civilisation_id)}

def _nom_connexion(valeur) -> str | None:
    if valeur is None:
        return None
    nom = valeur.strip() if isinstance(valeur, str) else ""
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom de la connexion ne doit pas dépasser {NOM_MAX} caractères")
    return nom or None

def _entier(body: dict, cle: str, minimum: int, maximum: int, message: str) -> int:
    valeur = body.get(cle)
    if not isinstance(valeur, int) or isinstance(valeur, bool) or valeur < minimum or valeur > maximum:
        raise HTTPException(status_code=400, detail=message)
    return valeur

def _champs_connexion(type_: str, body: dict) -> dict:
    valeurs = {
        "longueur": _entier(body, "longueur", 1, cat.LONGUEUR_MAX, "Indiquez la longueur de la connexion, en blocs"),
        "relais": 0, "caravanier": False, "bateau_a": False, "bateau_b": False,
    }
    if type_ == "route":
        valeurs["relais"] = _entier({"relais": body.get("relais") or 0}, "relais", 0, 1000, "Nombre de relais invalide")
        valeurs["caravanier"] = bool(body.get("caravanier"))
    else:
        valeurs["bateau_a"], valeurs["bateau_b"] = bool(body.get("bateau_a")), bool(body.get("bateau_b"))
        if not (valeurs["bateau_a"] or valeurs["bateau_b"]):
            raise HTTPException(status_code=400, detail="Une liaison maritime demande un bateau dans au moins l'un des deux ports")
    return valeurs

def distance(a: models.Villes, b: models.Villes) -> int | None:
    """Distance à vol d'oiseau entre deux villes (blocs), si leurs coordonnées sont connues et dans la même dimension."""
    if None in (a.x, a.z, b.x, b.z) or (a.dimension_id and b.dimension_id and a.dimension_id != b.dimension_id):
        return None
    return int(round(math.hypot(a.x - b.x, a.z - b.z)))

def connexion_texte(connexion: models.ScoreConnexions, a: models.Villes, b: models.Villes) -> str:
    """Texte lisible pour l'historique : « Route Lormeraie – Larcos, 640 blocs, 1 relais, caravanier »."""
    label = (cat.CONNEXIONS.get(connexion.type) or {}).get("label", connexion.type)
    morceaux = [f"{label}{f' « {connexion.nom} »' if connexion.nom else ''} {a.title} – {b.title}", f"{connexion.longueur or 0} blocs"]
    if connexion.type == "route":
        if connexion.relais:
            morceaux.append(f"{connexion.relais} relais")
        if connexion.caravanier:
            morceaux.append("caravanier")
    else:
        bateaux = [v.title for v, present in ((a, connexion.bateau_a), (b, connexion.bateau_b)) if present]
        morceaux.append("bateau à " + " et à ".join(bateaux) if bateaux else "sans bateau")
    morceaux.append({"proposee": "proposée", "ouverte": "ouverte", "coupee": "coupée", "occupee": "occupée"}.get(connexion.status, connexion.status))
    return ", ".join(morceaux)

def _noter_connexion(db: Session, user, connexion, a, b, avant: str | None, apres: str | None):
    for ville in (a, b):
        _noter(db, user, ville.id, [_champ(f"connexion-{connexion.id}", "Connexion", avant, apres)])

def _notifier_civilisation(db: Session, user, civilisationID: int | None, titre: str, texte: str | None, villeID: int):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "connexion",
                                    titre, texte, f"/ville/{villeID}#score-rp", sauf=user.id)
    except Exception as e:
        db.rollback()
        print(f"Notification de connexion non envoyée : {e}")

def connexions_ville(db: Session, user, ville: models.Villes, resultat: dict | None, details: bool) -> list[dict]:
    """Connexions d'une ville pour sa fiche. Une proposition en attente n'est vue que des membres des deux côtés."""
    C = models.ScoreConnexions
    lignes = db.exec(select(C).where((C.ville_a == ville.id) | (C.ville_b == ville.id), col(C.status).in_(CONNEXIONS_ACTIVES))
                     .order_by(C.id)).all()
    etats = (resultat or {}).get("connexions", {})
    anomalies = {}
    for anomalie in (resultat or {}).get("anomalies", []):
        if anomalie.get("connexion_id"):
            anomalies.setdefault(anomalie["connexion_id"], anomalie["message"])
    connexions = []
    for c in lignes:
        ici_a = c.ville_a == ville.id
        autre = crud.get_ville_by_id(db, c.ville_b if ici_a else c.ville_a)
        if not autre:
            continue
        cotes = _cotes(db, user, ville, autre)
        if c.status == "proposee" and not (details or cotes or peut_voir_details(db, user, autre.civilisation_id)):
            continue
        visible = _ville_visible(db, user, autre)
        civilisation = crud.get_civilisation_by_id(db, autre.civilisation_id) if autre.civilisation_id else None
        entre_civilisations = autre.civilisation_id != ville.civilisation_id
        etat = etats.get(c.id, {})
        info = {
            "id": c.id,
            "type": c.type,
            "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type),
            "nom": c.nom,
            "autre": {
                "id": autre.id if visible else None,
                "title": autre.title if visible else "Ville privée",
                "civilisation": {"id": civilisation.id, "title": civilisation.title}
                if civilisation and visible and crud_historique.peut_voir(db, user, "civilisation", civilisation) else None,
            },
            "entre_civilisations": entre_civilisations,
            "longueur": c.longueur,
            "relais": c.relais or 0,
            "caravanier": bool(c.caravanier),
            "ici_a": ici_a,  # cette ville est ville_a : bateau_ici est bateau_a (pour modifier la connexion)
            "bateau_ici": bool(c.bateau_a if ici_a else c.bateau_b),
            "bateau_la": bool(c.bateau_b if ici_a else c.bateau_a),
            "status": c.status,
            # L'autre bout d'une connexion entre civilisations n'est pas vérifié ici (son état n'est pas chargé) :
            # « relie » ne vaut que pour une connexion interne
            "valide": etat.get("valide", True),
            "relie": etat.get("relie", False) if not entre_civilisations else c.status in ("ouverte", "occupee"),
            "propose_par_nous": c.status == "proposee" and ici_a,
            "coupe_par_nous": c.status == "coupee" and c.coupe_par == ville.civilisation_id,
            "peut_modifier": bool(cotes),
            "peut_accepter": c.status == "proposee" and autre.civilisation_id != ville.civilisation_id and ville.civilisation_id in cotes and not ici_a,
            "peut_rouvrir": c.status == "coupee" and (c.coupe_par in cotes or bool(user and is_moderateur(user))),
            # Coupée ou occupée : ce qui passait par elle reste en alerte jusqu'à ces heures (sans, avec entrepôt)
            **(fins_alerte(db, c) or {"alerte_jusqu_a": None, "alerte_entrepot_jusqu_a": None}),
        }
        if details and c.id in anomalies:
            info["anomalie"] = anomalies[c.id]
        connexions.append(info)
    return connexions

def destinations(db: Session, user, villeID: int) -> dict:
    """Villes que l'on peut relier à celle-ci : celles de sa civilisation, et les villes publiques des civilisations
    publiques, avec la distance à vol d'oiseau (pour préremplir la longueur)."""
    ville = _require_ville(db, user, villeID)
    _require_modifier(db, user, ville.civilisation_id)
    resultat = []
    for civilisation in crud.get_civilisations(db, limit=100000):
        propre = civilisation.id == ville.civilisation_id
        if not propre and not civilisation.is_public:
            continue
        for autre in _villes(db, civilisation.id):
            if autre.id == ville.id or (not propre and not autre.is_public):
                continue
            resultat.append({"id": autre.id, "title": autre.title, "civilisation": {"id": civilisation.id, "title": civilisation.title},
                             "meme_civilisation": propre, "distance": distance(ville, autre)})
    resultat.sort(key=lambda v: (not v["meme_civilisation"], v["distance"] is None, v["distance"] or 0, v["title"].lower()))
    return {"ville": {"id": ville.id, "title": ville.title}, "villes": resultat}

def creer_connexion(db: Session, user, body: dict) -> dict:
    a = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    b = crud.get_ville_by_id(db, body.get("autre_ville_id") or 0)
    if not a or not b:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _require_modifier(db, user, a.civilisation_id)
    if a.id == b.id:
        raise HTTPException(status_code=400, detail="Une connexion relie deux villes différentes")
    if not b.civilisation_id:
        raise HTTPException(status_code=400, detail="Cette ville n'appartient à aucune civilisation")
    entre = a.civilisation_id != b.civilisation_id
    if entre and not is_moderateur(user):
        civilisation = crud.get_civilisation_by_id(db, b.civilisation_id)
        if not (b.is_public and civilisation and civilisation.is_public):
            raise HTTPException(status_code=404, detail="La ville n'existe pas")
    type_ = body.get("type")
    if type_ not in cat.CONNEXIONS:
        raise HTTPException(status_code=400, detail="Choisissez une route ou une liaison maritime")
    connexion = models.ScoreConnexions(
        type=type_, ville_a=a.id, ville_b=b.id, nom=_nom_connexion(body.get("nom")), **_champs_connexion(type_, body),
        # Entre deux civilisations, l'autre doit accepter (sauf déclaration d'un modérateur RP pour les deux côtés)
        status="proposee" if entre and b.civilisation_id not in _cotes(db, user, a, b) else "ouverte",
        created_by=user.id,
    )

    def ajouter():
        db.add(connexion)
        return connexion

    _appliquer(db, a.civilisation_id, ajouter, avec=(b.civilisation_id,))
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, None, connexion_texte(connexion, a, b))
    if connexion.status == "proposee":
        civilisation = crud.get_civilisation_by_id(db, a.civilisation_id)
        _notifier_civilisation(db, user, b.civilisation_id,
                               f"{civilisation.title if civilisation else a.title} propose une connexion avec {b.title}",
                               f"{connexion_texte(connexion, a, b)}. Une réponse est attendue.", b.id)
    return score_ville(db, user, a.id)

def modifier_connexion(db: Session, user, connexionID: int, body: dict) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    if not _cotes(db, user, a, b):
        _require_modifier(db, user, a.civilisation_id)
    if "type" in body and body["type"] != connexion.type:
        raise HTTPException(status_code=400, detail="Le type d'une connexion ne change pas : supprimez-la et déclarez-en une autre")
    avant = connexion_texte(connexion, a, b)
    actuels = {"longueur": connexion.longueur, "relais": connexion.relais, "caravanier": connexion.caravanier,
               "bateau_a": connexion.bateau_a, "bateau_b": connexion.bateau_b}
    valeurs = _champs_connexion(connexion.type, {**actuels, **{k: v for k, v in body.items() if k in actuels}})
    nom = _nom_connexion(body["nom"]) if "nom" in body else connexion.nom

    def modifier():
        for cle, valeur in valeurs.items():
            setattr(connexion, cle, valeur)
        connexion.nom = nom
        connexion.updated_at = dt.datetime.now()
        db.add(connexion)

    _appliquer(db, a.civilisation_id, modifier, avec=(b.civilisation_id,), cessions=False)
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, avant, connexion_texte(connexion, a, b))
    return score_ville(db, user, body.get("depuis") if body.get("depuis") in (a.id, b.id) else a.id)

def _changer_statut(db: Session, user, connexionID: int, depuis: int | None, action: str) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    cotes = _cotes(db, user, a, b)
    if not cotes:
        raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP gèrent cette connexion")
    avant = connexion_texte(connexion, a, b)
    ville = b if depuis == b.id else a
    if action in ("accepter", "refuser"):
        if connexion.status != "proposee":
            raise HTTPException(status_code=400, detail="Cette connexion n'attend plus de réponse")
        if b.civilisation_id not in cotes:
            raise HTTPException(status_code=403, detail="Seuls les dirigeants de l'autre civilisation répondent à cette proposition")
    elif action == "couper":
        if connexion.status == "occupee":
            raise HTTPException(status_code=400, detail="Une connexion occupée se reprend d'abord en RP")
        if connexion.status != "ouverte":
            raise HTTPException(status_code=400, detail="Seule une connexion ouverte peut être coupée")
    elif action == "rouvrir":
        if connexion.status != "coupee":
            raise HTTPException(status_code=400, detail="Cette connexion n'est pas coupée")
        if connexion.coupe_par not in cotes and not is_moderateur(user):
            raise HTTPException(status_code=403, detail="Seule la civilisation qui a coupé la connexion peut la rouvrir")

    if action == "refuser":
        db.delete(connexion)
        db.commit()
        _noter_connexion(db, user, connexion, a, b, avant, None)
        _notifier_civilisation(db, user, a.civilisation_id, f"Connexion refusée : {a.title} – {b.title}", None, a.id)
        return score_ville(db, user, ville.id)

    def changer():
        if action == "accepter":
            connexion.status = "ouverte"
        elif action == "couper":
            connexion.status = "coupee"
            # Côté de celui qui coupe : celui de la ville d'où il agit, sinon le premier qu'il gère
            connexion.coupe_par = ville.civilisation_id if ville.civilisation_id in cotes else sorted(cotes)[0]
            connexion.coupe_at = dt.datetime.now()
        elif action == "rouvrir":
            connexion.status, connexion.coupe_par, connexion.coupe_at = "ouverte", None, None
        connexion.updated_at = dt.datetime.now()
        db.add(connexion)

    _appliquer(db, a.civilisation_id, changer, avec=(b.civilisation_id,), cessions=False)
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, avant, connexion_texte(connexion, a, b))
    if a.civilisation_id != b.civilisation_id:
        # Prévenir l'autre côté que celui au nom duquel on agit
        agit = ville.civilisation_id if ville.civilisation_id in cotes else sorted(cotes)[0]
        autre = b.civilisation_id if agit == a.civilisation_id else a.civilisation_id
        titres = {"accepter": "Connexion acceptée", "couper": "Connexion coupée", "rouvrir": "Connexion rouverte"}
        _notifier_civilisation(db, user, autre, f"{titres[action]} : {a.title} – {b.title}", None,
                               a.id if autre == a.civilisation_id else b.id)
    return score_ville(db, user, ville.id)

def accepter_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "accepter")

def refuser_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "refuser")

def couper_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "couper")

def rouvrir_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "rouvrir")

def supprimer_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    cotes = _cotes(db, user, a, b)
    if not cotes:
        raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP gèrent cette connexion")
    if connexion.status == "occupee":
        raise HTTPException(status_code=400, detail="Une connexion occupée se reprend d'abord en RP")
    avant = connexion_texte(connexion, a, b)
    ville = b if depuis == b.id else a

    def supprimer():
        db.delete(connexion)

    _appliquer(db, a.civilisation_id, supprimer, avec=(b.civilisation_id,), cessions=False)
    _noter_connexion(db, user, connexion, a, b, avant, None)
    if a.civilisation_id != b.civilisation_id:
        autre = b if ville.civilisation_id == a.civilisation_id else a
        _notifier_civilisation(db, user, autre.civilisation_id, f"Connexion supprimée : {a.title} – {b.title}", None, autre.id)
    return score_ville(db, user, ville.id)

#endregion
#region Commerce

STATUTS_CESSION = {"active": "en cours", "terminee": "terminée", "annulee": "révoquée"}

def _civilisation_courte(db: Session, civilisationID: int | None) -> dict | None:
    civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
    return {"id": civilisation.id, "title": civilisation.title} if civilisation else None

def lire_prix(body: dict) -> int | None:
    """Prix facultatif, en petits tetras ; 0 ou vide : aucun."""
    prix = body.get("prix_petits")
    if not prix:
        return None
    if not isinstance(prix, int) or isinstance(prix, bool) or not 1 <= prix <= PRIX_MAX:
        raise HTTPException(status_code=400, detail="Prix en tetras invalide")
    return prix

def prix_texte(petits: int) -> str:
    """12 -> « 1 tetra et 4 petits tetras »."""
    tetras, reste = divmod(petits, PETITS_PAR_TETRA)
    morceaux = [f"{tetras} tetra{'s' if tetras > 1 else ''}"] if tetras else []
    if reste:
        morceaux.append(f"{reste} petit{'s' if reste > 1 else ''} tetra{'s' if reste > 1 else ''}")
    return " et ".join(morceaux)

def cession_texte(db: Session, cession: models.ScoreCessions) -> str:
    """« 2 × Pain cédés à Crépuscule jusqu'au 3 mars de l'an 12 »."""
    acheteur = _civilisation_courte(db, cession.acheteur_id)
    pluriel = "s" if cession.nombre > 1 else ""
    texte = f"{cession.nombre} × {label_item(cession.item)} cédé{pluriel} à {acheteur['title'] if acheteur else 'une civilisation disparue'}"
    if cession.prix_petits:
        texte += f", pour {prix_texte(cession.prix_petits)},"
    if cession.fin_rp:
        texte += f" jusqu'au {temporalite.date_rp_texte(cession.fin_rp)}"
    if cession.status != "active":
        texte += f" ({STATUTS_CESSION.get(cession.status, cession.status)})"
    return texte

def _notifier_commerce(db: Session, user, civilisationID: int | None, titre: str, texte: str | None = None):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "commerce",
                                    titre, texte, f"/civilisation/{civilisationID}#commerce", sauf=user.id if user else None)
    except Exception as e:
        db.rollback()
        print(f"Notification de commerce non envoyée : {e}")

def _annoncer_cession(db: Session, cession: models.ScoreCessions, titre: str, fin: str | None = None):
    """Salon Discord « marches » ; rien si l'une des civilisations est privée, et une ville privée n'est pas nommée.
    fin : la phrase d'une cession révoquée ou terminée."""
    cedant, acheteur = (crud.get_civilisation_by_id(db, ID) for ID in (cession.cedant_id, cession.acheteur_id))
    if not cedant or not acheteur or cedant.is_public is False or acheteur.is_public is False:
        return
    items = f"**{cession.nombre} × {label_item(cession.item)}**"
    phrase = f"{items}, de **{cedant.title}** à **{acheteur.title}** : {fin}." if fin else f"**{cedant.title}** cède {items} à **{acheteur.title}**."

    def nom(villeID):
        ville = crud.get_ville_by_id(db, villeID) if villeID else None
        return ville.title if ville and _ville_visible(db, None, ville) else None
    champs = [] if fin else [
        annonces.champ("De", nom(cession.cedant_ville_id)),
        annonces.champ("Vers", nom(cession.acheteur_ville_id)),
        annonces.champ("Jusqu'au", temporalite.date_rp_texte(cession.fin_rp) if cession.fin_rp else None),
        annonces.champ("Prix", prix_texte(cession.prix_petits) if cession.prix_petits else None),
    ]
    annonces.annoncer("marches", titre, phrase, f"/civilisation/{cedant.id}", champs, annonces.GRIS if fin else None)

def _ville_courte(db: Session, user, villeID: int | None, villes: dict) -> dict | None:
    ville = villes.get(villeID) or (crud.get_ville_by_id(db, villeID) if villeID else None)
    if not ville:
        return None
    return {"id": ville.id, "title": ville.title} if _ville_visible(db, user, ville) else {"id": None, "title": "Ville privée"}

def _cession_infos(db: Session, user, cession: models.ScoreCessions, civilisationID: int, resultat: dict, villes: dict) -> dict:
    calcul = resultat["cessions"].get(cession.id, {})
    return {
        "id": cession.id,
        "sens": "donnee" if cession.cedant_id == civilisationID else "recue",
        "item": cession.item,
        "label": label_item(cession.item),
        "etage": etage(cession.item),
        "nombre": cession.nombre,
        "prix_petits": cession.prix_petits,
        "cedant": _civilisation_courte(db, cession.cedant_id),
        "acheteur": _civilisation_courte(db, cession.acheteur_id),
        "cedant_ville": _ville_courte(db, user, cession.cedant_ville_id, villes),
        "acheteur_ville": _ville_courte(db, user, cession.acheteur_ville_id, villes),
        "servies": calcul.get("servies", 0),
        "statut": calcul.get("statut"),
        "lien": calcul.get("lien"),
        "fin_rp": cession.fin_rp.isoformat() if cession.fin_rp else None,
        "fin_rp_texte": temporalite.date_rp_texte(cession.fin_rp),
        "fin_at": cession.fin_at,
        "status": cession.status,
        "revoque_par": cession.revoque_par,
        "motif": cession.motif,
    }

def _villes_partenaires(db: Session, user, etat: Etat, villes: dict, civilisationID: int, autre: int) -> list[dict]:
    """Villes de `autre` au bout d'une connexion commerciale avec la civilisation (là où arrivent ses items), puis les
    autres : l'acheteur choisit le réseau où les items arrivent."""
    bouts = []
    for c in etat.connexions:
        civs = (etat.villes.get(c.ville_a), etat.villes.get(c.ville_b))
        if civilisationID in civs and autre in civs and c.etat in ("ouverte", "occupee"):
            bouts.append(c.ville_b if civs[1] == autre else c.ville_a)
    toutes = [v.id for v in villes.values() if v.civilisation_id == autre]
    ordre = list(dict.fromkeys(bouts + sorted(toutes, key=lambda v: villes[v].title.lower())))
    return [{"id": v, "title": villes[v].title, "reliee": v in bouts} for v in ordre if _ville_visible(db, user, villes[v])]

def _propositions_commerciales(db: Session, user, civilisationID: int, villes: dict) -> list[dict]:
    """Routes avec caravanier et liaisons maritimes proposées à une autre civilisation, ou par elle, sans réponse."""
    C = models.ScoreConnexions
    siennes = [v.id for v in villes.values() if v.civilisation_id == civilisationID]
    lignes = db.exec(select(C).where(C.status == "proposee", col(C.ville_a).in_(siennes) | col(C.ville_b).in_(siennes)).order_by(C.id)).all()
    propositions = []
    for c in lignes:
        a, b = crud.get_ville_by_id(db, c.ville_a), crud.get_ville_by_id(db, c.ville_b)
        if not a or not b or a.civilisation_id == b.civilisation_id or not (c.type == "maritime" or c.caravanier):
            continue
        recue = b.civilisation_id == civilisationID
        ville, autre = (b, a) if recue else (a, b)
        visible = _ville_visible(db, user, autre)
        propositions.append({
            "id": c.id, "type": c.type, "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type), "nom": c.nom, "longueur": c.longueur,
            "ville": {"id": ville.id, "title": ville.title},
            "autre": {**_ville_courte(db, user, autre.id, {}), "civilisation": _civilisation_courte(db, autre.civilisation_id) if visible else None},
            "recue": recue,
            "peut_agir": peut_modifier(db, user, civilisationID),  # répondre si elle est reçue, la retirer sinon
        })
    return propositions

def commerce_civilisation(db: Session, user, civilisationID: int) -> dict:
    """Section « Commerce » de la fiche d'une civilisation (membres, dirigeants, modérateurs RP) : civilisations
    reliées par une liaison commerciale (et leurs villes), items libres de chaque réseau qu'elle peut céder, cessions
    données, reçues et récemment closes."""
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    if not peut_voir_details(db, user, civilisationID):
        raise HTTPException(status_code=403, detail="Le commerce d'une civilisation n'est visible que de ses membres")
    cloturer_echues(db)
    etat, villes, batiments = charger(db, civilisationID, _voisines(db, civilisationID))
    resultat = calculer(etat)

    partenaires = {}
    for (cedant, acheteur), lien in resultat["commerce"].items():
        if civilisationID not in (cedant, acheteur):
            continue
        autre = acheteur if cedant == civilisationID else cedant
        entree = partenaires.setdefault(autre, {**(_civilisation_courte(db, autre) or {"id": autre, "title": "?"}), "vers": None, "depuis": None})
        entree["vers" if cedant == civilisationID else "depuis"] = lien
    for autre, entree in partenaires.items():
        entree["villes"] = _villes_partenaires(db, user, etat, villes, civilisationID, autre)

    # Items libres de chaque réseau : ce qui peut se céder
    offres = []
    for reseau in resultat["inventaire"]:
        if reseau["civilisation_id"] != civilisationID:
            continue
        infos = _inventaire_infos(reseau, villes)
        items = [i for i in infos["items"] if i["libre"] > 0 and cat.item_actif(i["item"])]
        if items:
            offres.append({"reseau": infos["reseau"], "villes": infos["villes"], "items": items})

    en_cours = [_cession_infos(db, user, c, civilisationID, resultat, villes) for c in cessions_en_cours(db, civilisationID)]
    C = models.ScoreCessions
    closes = db.exec(select(C).where((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID), C.status != "active",
                                     col(C.item).is_not(None))
                     .order_by(col(C.id).desc()).limit(10)).all()
    return {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "date_rp_du_jour": temporalite.date_rp_du_jour().isoformat(),
        "partenaires": sorted(partenaires.values(), key=lambda p: p["title"].lower()),
        "offres": offres,
        # Villes d'où peut partir une route commerciale, et propositions sans réponse
        "villes": sorted(({"id": v.id, "title": v.title} for v in villes.values() if v.civilisation_id == civilisationID), key=lambda v: v["title"].lower()),
        "propositions": _propositions_commerciales(db, user, civilisationID, villes),
        "donnees": [c for c in en_cours if c["sens"] == "donnee"],
        "recues": [c for c in en_cours if c["sens"] == "recue"],
        "closes": [_cession_infos(db, user, c, civilisationID, resultat, villes) for c in closes],
    }

def liaison_commerciale(db: Session, cedantID: int, acheteurID: int) -> bool:
    """Le premier peut-il céder au second (liaison ouverte ou occupée) ?"""
    return (cedantID, acheteurID) in calculer(charger(db, cedantID, (acheteurID,))[0])["commerce"]

def _date_fin(valeur) -> tuple[dt.date, dt.datetime]:
    try:
        fin_rp = dt.date.fromisoformat(valeur) if isinstance(valeur, str) else None
    except ValueError:
        fin_rp = None
    if fin_rp is None:
        raise HTTPException(status_code=400, detail="Indiquez la date RP de fin de la cession")
    fin_at = temporalite.fin_de_jour_rp(fin_rp)
    if fin_rp < temporalite.date_rp_du_jour() or fin_at <= dt.datetime.now():
        raise HTTPException(status_code=400, detail=f"La cession doit finir au plus tôt aujourd'hui dans le RP ({temporalite.date_rp_texte(temporalite.date_rp_du_jour())})")
    return fin_rp, fin_at

def creer_cession(db: Session, user, body: dict) -> dict:
    """{ ville_id (réseau d'où partent les items), acheteur_id, acheteur_ville_id (réseau où ils arrivent ; par défaut
    une ville au bout d'une liaison commerciale), item, nombre, fin_rp, prix_petits (facultatif : le
    site garde la trace du prix, le paiement se fait en jeu) }."""
    cloturer_echues(db)
    ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    if not ville or not ville.civilisation_id:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    cedantID = ville.civilisation_id
    _require_modifier(db, user, cedantID)
    acheteur = crud.get_civilisation_by_id(db, body.get("acheteur_id") or 0)
    if not acheteur or acheteur.id == cedantID:
        raise HTTPException(status_code=400, detail="Choisissez une autre civilisation, reliée à la vôtre")
    item = body.get("item")
    if etage(item) is None:
        raise HTTPException(status_code=400, detail="Choisissez un item de l'inventaire")
    if not cat.item_actif(item):
        raise HTTPException(status_code=400, detail=f"{label_item(item)} n'est pas disponible pour le moment")
    nombre = _entier(body, "nombre", 1, CESSION_MAX, "Nombre d'items invalide")
    fin_rp, fin_at = _date_fin(body.get("fin_rp"))
    prix = lire_prix(body)
    etat, villes, _ = charger(db, cedantID, (acheteur.id,))
    resultat = calculer(etat)
    if (cedantID, acheteur.id) not in resultat["commerce"]:
        raise HTTPException(status_code=400, detail=f"Aucune liaison commerciale vers {acheteur.title} : il faut une route avec caravanier, "
                                                    "ou une liaison maritime avec un bateau dans votre port")
    # Seuls les items libres se cèdent : une cession passe avant les productions, elle ne doit priver aucune d'elles
    reseau = next((r for r in resultat["inventaire"] if ville.id in r["villes"]), None)
    libre = reseau["items"].get(item, {}).get("libre", 0) if reseau else 0
    if nombre > libre:
        raise HTTPException(status_code=400, detail=f"Il manque {_compte_items({item: nombre - libre})} libres dans l'inventaire "
                                                    f"de {ville.title} ({libre} libre{'s' if libre > 1 else ''})")
    acheteur_villeID = body.get("acheteur_ville_id")
    if acheteur_villeID is None:
        possibles = _villes_partenaires(db, user, etat, villes, cedantID, acheteur.id)
        acheteur_villeID = possibles[0]["id"] if possibles else None
    arrivee = villes.get(acheteur_villeID)
    if not arrivee or arrivee.civilisation_id != acheteur.id:
        raise HTTPException(status_code=400, detail=f"Choisissez une ville de {acheteur.title} où arrivent les items")
    cession = models.ScoreCessions(cedant_id=cedantID, acheteur_id=acheteur.id, item=item, nombre=nombre, prix_petits=prix,
                                   cedant_ville_id=ville.id, acheteur_ville_id=arrivee.id,
                                   fin_rp=fin_rp, fin_at=fin_at, status="active", created_by=user.id)

    def ajouter():
        db.add(cession)
        db.flush()
        return cession

    _appliquer(db, cedantID, ajouter, avec=(acheteur.id,), declarees=lambda: {("cessions", cession.id)})
    db.refresh(cession)
    texte = cession_texte(db, cession)
    _noter(db, user, ville.id, [_champ(f"cession-{cession.id}", "Cession", None, texte)])
    cedant = crud.get_civilisation_by_id(db, cedantID)
    _notifier_commerce(db, user, acheteur.id, f"{cedant.title if cedant else 'Une civilisation'} vous cède {nombre} × {label_item(item)}",
                       f"{texte}. Les items arrivent dans l'inventaire de {arrivee.title} : vos bâtiments peuvent s'en servir.{' Le prix se paie en jeu.' if prix else ''}")
    _annoncer_cession(db, cession, "⚖️ Nouvelle cession")
    if body.get("annonce_id"):
        from .. import annonces_commerce  # import local : les annonces importent ce module
        annonces_commerce.conclure(db, body["annonce_id"], cedantID, acheteur.id, item)
    return commerce_civilisation(db, user, cedantID)

def _require_cession(db: Session, cessionID: int) -> models.ScoreCessions:
    cession = db.get(models.ScoreCessions, cessionID)
    if not cession or cession.item is None:
        raise HTTPException(status_code=404, detail="La cession n'existe pas")
    return cession

def _cote_cession(db: Session, user, cession: models.ScoreCessions, depuis: int | None) -> str:
    """Au nom de qui l'on révoque : la civilisation que l'on dirige (`depuis` d'abord, pour qui dirige les deux), sinon
    la modération."""
    cotes = [(cession.acheteur_id, "acheteur"), (cession.cedant_id, "cedant")]
    for civilisationID, cote in sorted(cotes, key=lambda c: c[0] != depuis):
        if user.id in crud_notifications.gestionnaires(db, "civilisation", civilisationID):
            return cote
    if is_moderateur(user):
        return "moderation"
    raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP révoquent cette cession")

def revoquer_cession(db: Session, user, cessionID: int, motif: str | None, depuis: int | None = None) -> dict:
    """L'une des deux civilisations met fin à une cession avant son terme, en disant pourquoi : les items reviennent dans
    l'inventaire du cédant ; ce que l'acheteur en faisait passe en manque. L'autre civilisation reçoit le motif."""
    cession = _require_cession(db, cessionID)
    cote = _cote_cession(db, user, cession, depuis)
    if cession.status != "active":
        raise HTTPException(status_code=400, detail="Cette cession est déjà terminée")
    motif = (motif or "").strip()
    if not motif:
        raise HTTPException(status_code=400, detail="Expliquez pourquoi vous révoquez cette cession")
    if len(motif) > MOTIF_CESSION_MAX:
        raise HTTPException(status_code=400, detail=f"L'explication ne doit pas dépasser {MOTIF_CESSION_MAX} caractères")
    texte = cession_texte(db, cession)

    def revoquer():
        cession.status, cession.revoque_par, cession.motif = "annulee", cote, motif
        db.add(cession)

    _appliquer(db, cession.acheteur_id, revoquer, avec=(cession.cedant_id,), cessions=False)
    # L'historique de la ville est public : il ne donne pas le motif
    _noter(db, user, cession.cedant_ville_id, [_champ(f"cession-{cession.id}", "Cession", texte, cession_texte(db, cession))])
    par = {"cedant": cession.cedant_id, "acheteur": cession.acheteur_id}.get(cote)
    _annoncer_cession(db, cession, "⚖️ Cession révoquée", f"cession révoquée par {_civilisation_courte(db, par)['title'] if par else 'la modération'}")
    detail = f"{texte}. Motif : {motif}"
    if cote == "moderation":
        for civilisationID in (cession.cedant_id, cession.acheteur_id):
            _notifier_commerce(db, user, civilisationID, "Cession révoquée par la modération", detail)
    else:
        auteurID, autreID = (cession.cedant_id, cession.acheteur_id) if cote == "cedant" else (cession.acheteur_id, cession.cedant_id)
        auteur = crud.get_civilisation_by_id(db, auteurID)
        _notifier_commerce(db, user, autreID, f"{auteur.title if auteur else 'Une civilisation'} révoque une cession", detail)
    retour = depuis if depuis in (cession.cedant_id, cession.acheteur_id) else cession.cedant_id if cote == "cedant" else cession.acheteur_id
    return commerce_civilisation(db, user, retour)

def cloturer_echues(db: Session, notifier: bool = True) -> int:
    """Clôt les cessions arrivées à leur terme : les items reviennent au cédant, les deux civilisations sont prévenues
    et leur population recalculée. Appelée à la lecture des scores ; ne lève jamais d'erreur."""
    C = models.ScoreCessions
    try:
        echues = db.exec(select(C).where(C.status == "active", col(C.fin_at).is_not(None), col(C.fin_at) <= dt.datetime.now())).all()
        if not echues:
            return 0
        civilisations = set()
        textes = []
        for cession in echues:
            textes.append((cession, cession_texte(db, cession)))
            cession.status = "terminee"
            db.add(cession)
            civilisations |= {cession.cedant_id, cession.acheteur_id}
        db.commit()
        for civilisationID in civilisations:
            synchroniser(db, civilisationID)
        if notifier:
            for cession, texte in textes:
                _annoncer_cession(db, cession, "⚖️ Cession terminée", "la cession est arrivée à son terme")
                for civilisationID in (cession.cedant_id, cession.acheteur_id):
                    _notifier_commerce(db, None, civilisationID, "Cession terminée", texte)
        return len(echues)
    except Exception as e:
        db.rollback()
        print(f"Clôture des cessions échues impossible : {e}")
        return 0

def detacher_ville_du_commerce(db: Session, villeID: int):
    """Une ville qui change de civilisation : les cessions qui partaient de son réseau ou y arrivaient sont annulées."""
    C = models.ScoreCessions
    for cession in db.exec(select(C).where(C.status == "active", (C.cedant_ville_id == villeID) | (C.acheteur_ville_id == villeID))).all():
        cession.status = "annulee"
        db.add(cession)
    db.commit()

#endregion
#region Effets sur le reste du site

CAPITALES = ("hotel_de_ville", "maison_conseil")

def habitants(score: dict) -> int:
    return int(math.floor(score.get("UC") or 0))

def soldats(score: dict) -> int:
    return int(math.floor(score.get("UM_retenues") or 0))

def scores_villes(db: Session, civilisationID: int | None) -> dict:
    """{ ville_id: { UC, UM, UM_retenues, UR, UR_total, groupe } } des villes d'une civilisation."""
    if not civilisationID:
        return {}
    return calculer(charger(db, civilisationID)[0])["villes"]

def armee_ville(db: Session, ville: models.Villes) -> tuple[int, int]:
    """(habitants, soldats autorisés) d'une ville : ses UC et ses UM retenues sous le plafond (100 % des UC totales)."""
    score = scores_villes(db, ville.civilisation_id).get(ville.id) or {}
    return habitants(score), soldats(score)

def peut_etre_capitale(db: Session, villeID: int | None) -> bool:
    if not villeID:
        return False
    return db.exec(select(models.ScoreBatiments).where(
        models.ScoreBatiments.ville_id == villeID, col(models.ScoreBatiments.type).in_(CAPITALES),
    )).first() is not None

MESSAGE_CAPITALE = ("Seule une ville qui a un hôtel de ville ou une maison du conseil peut être capitale : "
                    "déclarez-en un dans les bâtiments de la ville, puis faites-en la capitale.")

def synchroniser(db: Session, civilisationID: int | None, commit: bool = True):
    """Population (UC) et influence des religions (part des UR) de chaque ville de la civilisation."""
    if not civilisationID:
        return
    etat, villes, _ = charger(db, civilisationID)
    resultat = calculer(etat)
    for villeID, ville in villes.items():
        score = resultat["villes"][villeID]
        population = habitants(score)
        if ville.population != population:
            ville.population = population
            db.add(ville)
        ur = {religionID: valeur for religionID, valeur in score["UR"].items() if religionID and valeur > 0}
        total = sum(ur.values())
        liens = db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == villeID)).all()
        existants = {}
        for lien in liens:
            if lien.religion_id not in ur or lien.religion_id in existants:
                db.delete(lien)
            else:
                existants[lien.religion_id] = lien
        for religionID, valeur in ur.items():
            influence = round(valeur / total * 100, 1)
            lien = existants.get(religionID) or models.VillesReligions(ville_id=villeID, religion_id=religionID)
            if lien.influence != influence or lien.id is None:
                lien.influence = influence
                db.add(lien)
    if commit:
        db.commit()

def armees_publiques(db: Session) -> dict:
    """{ id de ville: soldats } des villes publiques des civilisations publiques (popups de la carte Shard-Maps).
    Les habitants y sont déjà : villes.population."""
    cloturer_echues(db)
    armees = {}
    publiques = db.exec(select(models.Civilisations.id).where(models.Civilisations.is_public == True)).all()  # noqa: E712
    for civilisationID in publiques:
        villes = scores_villes(db, civilisationID)
        if not villes:
            continue
        for ville in _villes(db, civilisationID):
            if ville.is_public and ville.id in villes:
                armees[ville.id] = soldats(villes[ville.id])
    return armees

def synchroniser_tout(db: Session) -> int:
    """Au démarrage : toutes les civilisations (remplace les populations mesurées et influences saisies d'avant)."""
    cloturer_echues(db, notifier=False)
    civilisations = db.exec(select(models.Civilisations.id)).all()
    for civilisationID in civilisations:
        synchroniser(db, civilisationID, commit=False)
    db.commit()
    return len(civilisations)

#endregion
