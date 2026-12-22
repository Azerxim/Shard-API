"""
Occupations du score RP pendant une guerre (lot 8 de PLAN_SCORE_RP.md, « Gestion des guerres » de SCORE_RP.md).

- Une civilisation engagée dans une guerre en cours (l'« occupant ») déclare l'occupation d'un bâtiment ou d'une
  connexion d'une civilisation engagée dans le camp d'en face (le « propriétaire »). Rien à valider : elle compte
  aussitôt. Un bâtiment occupé ne rapporte plus que 50 % de ses points, et les items qu'il produit la moitié des
  leurs ; une connexion occupée ne partage plus que 50 % des points et coupe l'inventaire en deux, comme une coupure
  (alerte, puis suspension : calcul.py).
- Un bâtiment à l'intérieur des remparts ne s'occupe pas tant que les remparts de sa ville tiennent (aucun rempart de
  la ville occupé). Une connexion doit être ouverte, et ne pas relier l'occupant lui-même.
- Le propriétaire **reprend** la cible (reprise en RP) : l'occupation tombe aussitôt. L'occupant peut **contester**
  une reprise, une fois, avec un motif : la contestation apparaît dans le tableau de bord des modérateurs RP, et un
  modérateur **tranche** (l'occupation reprend, ou la reprise est confirmée). L'occupant peut aussi **lever**
  l'occupation de lui-même.
- La fin de la guerre lève toutes ses occupations ouvertes ; une civilisation qui quitte la guerre lève les siennes
  et celles qui la visaient (crud_nettoyage.lever_occupations). Une ville qui change de civilisation n'est plus visée.
- Chaque étape s'inscrit dans la chronologie de la guerre (types « occupation » et « reprise ») ; la partie adverse est
  prévenue.

Les droits sont ceux de la déclaration des bâtiments : dirigeants de la civilisation et modérateurs RP.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models
from .. import crud, crud_conflits, crud_historique, crud_nettoyage, crud_notifications, temporalite
from ..crud_conflits import is_moderateur
from . import catalogue as cat
from . import service

OUVERTES = crud_nettoyage.OCCUPATIONS_OUVERTES
STATUTS = {"active": "occupé", "reprise": "repris", "contestee": "reprise contestée", "levee": "occupation levée"}
MOTIF_MAX = 1000


#region Outils

def _civilisation(db: Session, civilisationID: int | None) -> dict | None:
    civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
    return {"id": civilisation.id, "title": civilisation.title} if civilisation else None

def _titre_civ(db: Session, civilisationID: int | None) -> str:
    return (_civilisation(db, civilisationID) or {}).get("title", "une civilisation disparue")

def _engagees(db: Session, guerre: models.Guerres) -> dict[int, str]:
    """{ civilisation: camp } des civilisations engagées dans la guerre."""
    return {b.entity_id: b.camp for b in crud_conflits._belligerants(db, guerre.id)
            if b.entity_type == "civilisation" and b.status == "engage"}

def _require_guerre_en_cours(db: Session, guerreID: int) -> models.Guerres:
    guerre = crud_conflits.get_guerre(db, guerreID)
    if not guerre:
        raise HTTPException(status_code=404, detail="La guerre n'existe pas")
    if guerre.status != "en_cours":
        raise HTTPException(status_code=400, detail="On n'occupe que pendant une guerre en cours")
    return guerre

def _ouverte_sur(db: Session, batimentID: int | None = None, connexionID: int | None = None):
    O = models.ScoreOccupations
    condition = O.batiment_id == batimentID if batimentID else O.connexion_id == connexionID
    return db.exec(select(O).where(condition, O.status.in_(OUVERTES))).first()

def _remparts_tiennent(db: Session, villeID: int) -> bool:
    remparts = db.exec(select(models.ScoreBatiments).where(models.ScoreBatiments.ville_id == villeID,
                                                           models.ScoreBatiments.type == "remparts")).all()
    return any(r.occupe_par is None for r in remparts)

def _marquer(db: Session, occupation: models.ScoreOccupations):
    """Pose la marque d'occupation sur la cible (le calcul la lit) ; l'enlève si l'occupation n'est plus active."""
    if occupation.status != "active":
        crud_nettoyage.liberer_cible_occupee(db, occupation)
        return
    if occupation.batiment_id:
        b = db.get(models.ScoreBatiments, occupation.batiment_id)
        if b:
            b.occupe_par, b.occupe_guerre_id, b.occupe_at = occupation.occupant_id, occupation.guerre_id, dt.datetime.now()
            db.add(b)
    if occupation.connexion_id:
        c = db.get(models.ScoreConnexions, occupation.connexion_id)
        if c:
            c.status, c.occupe_par, c.occupe_guerre_id = "occupee", occupation.occupant_id, occupation.guerre_id
            db.add(c)

def _civilisations_touchees(db: Session, occupation: models.ScoreOccupations) -> set[int]:
    touchees = {occupation.proprietaire_id}
    if occupation.connexion_id:
        c = db.get(models.ScoreConnexions, occupation.connexion_id)
        for villeID in ((c.ville_a, c.ville_b) if c else ()):
            ville = crud.get_ville_by_id(db, villeID)
            if ville and ville.civilisation_id:
                touchees.add(ville.civilisation_id)
    return touchees

def synchroniser(db: Session, civilisations):
    for civilisationID in civilisations:
        service.synchroniser(db, civilisationID)

def _cible(db: Session, user, occupation: models.ScoreOccupations) -> dict:
    """Bâtiment (nom, type, ville) ou connexion (type, deux villes), tel qu'un visiteur peut le voir."""
    if occupation.batiment_id:
        b = db.get(models.ScoreBatiments, occupation.batiment_id)
        if b:
            ville = crud.get_ville_by_id(db, b.ville_id)
            visible = ville is not None and service._ville_visible(db, user, ville)
            return {"type": "batiment", "id": b.id, "nom": b.nom, "label": service.label_batiment(b), "batiment_type": b.type,
                    "categorie": (cat.batiment(b.type) or {}).get("categorie"),
                    "ville": {"id": ville.id, "title": ville.title} if visible else {"id": None, "title": "Ville privée"}}
    if occupation.connexion_id:
        c = db.get(models.ScoreConnexions, occupation.connexion_id)
        if c:
            villes = []
            for villeID in (c.ville_a, c.ville_b):
                ville = crud.get_ville_by_id(db, villeID)
                visible = ville is not None and service._ville_visible(db, user, ville)
                villes.append({"id": ville.id, "title": ville.title} if visible else {"id": None, "title": "Ville privée"})
            return {"type": "connexion", "id": c.id, "nom": c.nom, "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type),
                    "villes": villes}
    return {"type": "batiment" if occupation.batiment_id else "connexion", "id": None, "nom": occupation.cible_titre, "label": None, "disparue": True}

def _texte_cible(cible: dict) -> str:
    if cible["type"] == "connexion":
        noms = " – ".join(v["title"] for v in cible.get("villes", []))
        return f"{(cible.get('label') or 'Connexion').lower()} {noms}".strip() if cible.get("villes") else (cible.get("nom") or "une connexion")
    if cible.get("ville"):
        return f"« {cible['nom']} » ({cible['label']}, {cible['ville']['title']})"
    return f"« {cible.get('nom') or 'bâtiment disparu'} »"

def occupation_infos(db: Session, user, occupation: models.ScoreOccupations) -> dict:
    occupant = service.peut_modifier(db, user, occupation.occupant_id)
    proprietaire = service.peut_modifier(db, user, occupation.proprietaire_id)
    guerre = crud_conflits.get_guerre(db, occupation.guerre_id)
    en_cours = bool(guerre and guerre.status == "en_cours")
    return {
        "id": occupation.id,
        "guerre": {"id": guerre.id, "title": guerre.title} if guerre else None,
        "occupant": _civilisation(db, occupation.occupant_id),
        "proprietaire": _civilisation(db, occupation.proprietaire_id),
        "cible": _cible(db, user, occupation),
        "status": occupation.status,
        "date_rp": occupation.date_rp,
        "date_rp_texte": temporalite.date_rp_texte(occupation.date_rp),
        "declared_at": occupation.declared_at,
        "reprise_at": occupation.reprise_at,
        "contestation": occupation.contestation,
        "contestee_at": occupation.contestee_at,
        "decision": occupation.decision,
        "decision_note": occupation.decision_note,
        "decided_at": occupation.decided_at,
        "moderateur": crud_conflits._user_summary(db, occupation.moderator_id),
        "levee_at": occupation.levee_at,
        "levee_raison": occupation.levee_raison,
        "peut_reprendre": en_cours and occupation.status == "active" and proprietaire,
        "peut_lever": en_cours and occupation.status == "active" and occupant,
        "peut_contester": en_cours and occupation.status == "reprise" and occupation.decision is None and occupant,
        "peut_trancher": occupation.status == "contestee" and is_moderateur(user),
    }

def _chronologie(db: Session, user, occupation: models.ScoreOccupations, kind: str, titre: str, description: str | None = None, camp: str | None = None):
    crud_conflits._add_evenement(db, occupation.guerre_id, kind, titre, description, camp=camp,
                                 date_rp=temporalite.date_rp_du_jour(), user=user)

def _notifier(db: Session, user, civilisationID: int | None, titre: str, texte: str | None, guerreID: int):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "occupation",
                                    titre, texte, f"/guerre/{guerreID}#occupations", sauf=user.id if user else None)
    except Exception as e:
        db.rollback()
        print(f"Notification d'occupation non envoyée : {e}")

def _noter_ville(db: Session, user, occupation: models.ScoreOccupations, avant: str | None, apres: str | None):
    # Historique de la ville du bâtiment (ou des deux villes de la connexion)
    villes = []
    if occupation.batiment_id:
        b = db.get(models.ScoreBatiments, occupation.batiment_id)
        villes = [b.ville_id] if b else []
    elif occupation.connexion_id:
        c = db.get(models.ScoreConnexions, occupation.connexion_id)
        villes = [c.ville_a, c.ville_b] if c else []
    for villeID in villes:
        service._noter(db, user, villeID, [service._champ(f"occupation-{occupation.id}", "Occupation", avant, apres)])

def _etat_texte(db: Session, occupation: models.ScoreOccupations) -> str:
    return f"{STATUTS.get(occupation.status, occupation.status)} par {_titre_civ(db, occupation.occupant_id)}"

#endregion
#region Lecture

def occupations_guerre(db: Session, user, guerreID: int) -> dict:
    """Occupations d'une guerre (publiques avec elle) et, pour qui peut en déclarer, les cibles possibles."""
    guerre = crud_conflits._require_visible_guerre(db, user, guerreID)
    O = models.ScoreOccupations
    lignes = db.exec(select(O).where(O.guerre_id == guerre.id).order_by(O.id.desc())).all()
    return {
        "occupations": [occupation_infos(db, user, o) for o in lignes],
        "occupants": _occupants_possibles(db, user, guerre) if guerre.status == "en_cours" else [],
    }

def _occupants_possibles(db: Session, user, guerre: models.Guerres) -> list[dict]:
    """Civilisations engagées au nom desquelles l'utilisateur peut déclarer une occupation."""
    if not user:
        return []
    engagees = _engagees(db, guerre)
    return [{**(_civilisation(db, civ) or {"id": civ, "title": "?"}), "camp": camp}
            for civ, camp in engagees.items() if service.peut_modifier(db, user, civ)]

def cibles_occupation(db: Session, user, guerreID: int, occupantID: int) -> dict:
    """Villes des civilisations du camp d'en face (visibles de l'utilisateur), avec leurs bâtiments et connexions :
    ce que l'occupant peut viser, et pourquoi ce n'est pas possible quand ça ne l'est pas."""
    guerre = _require_guerre_en_cours(db, guerreID)
    engagees = _engagees(db, guerre)
    if occupantID not in engagees:
        raise HTTPException(status_code=400, detail="Cette civilisation n'est pas engagée dans la guerre")
    if not service.peut_modifier(db, user, occupantID):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation et les modérateurs RP déclarent ses occupations")
    adversaires = []
    for civ, camp in engagees.items():
        if camp == engagees[occupantID]:
            continue
        villes = []
        for ville in service._villes(db, civ):
            if not service._ville_visible(db, user, ville):
                continue
            tiennent = _remparts_tiennent(db, ville.id)
            batiments = []
            for b in service._batiments_db(db, [ville.id]):
                raison = None
                if b.occupe_par is not None or _ouverte_sur(db, batimentID=b.id):
                    raison = "déjà occupé ou contesté"
                elif b.interieur_remparts and tiennent and b.type != "remparts":
                    raison = "protégé par les remparts"
                batiments.append({"id": b.id, "nom": b.nom, "label": service.label_batiment(b), "type": b.type,
                                  "categorie": (cat.batiment(b.type) or {}).get("categorie"), "impossible": raison})
            connexions = []
            C = models.ScoreConnexions
            for c in db.exec(select(C).where((C.ville_a == ville.id) | (C.ville_b == ville.id)).order_by(C.id)).all():
                autre = crud.get_ville_by_id(db, c.ville_b if c.ville_a == ville.id else c.ville_a)
                if not autre or c.status == "proposee" or (c.ville_b == ville.id and autre.civilisation_id == civ):
                    continue  # une connexion interne n'est listée qu'une fois, depuis sa première ville
                raison = None
                if occupantID in (ville.civilisation_id, autre.civilisation_id):
                    raison = "vous y êtes relié"
                elif c.status == "occupee" or _ouverte_sur(db, connexionID=c.id):
                    raison = "déjà occupée ou contestée"
                elif c.status != "ouverte":
                    raison = "coupée"
                connexions.append({"id": c.id, "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type), "nom": c.nom,
                                   "autre": autre.title if service._ville_visible(db, user, autre) else "Ville privée", "impossible": raison})
            villes.append({"id": ville.id, "title": ville.title, "remparts": tiennent, "batiments": batiments, "connexions": connexions})
        adversaires.append({"civilisation": _civilisation(db, civ), "villes": villes})
    return {"occupant": _civilisation(db, occupantID), "adversaires": adversaires}

def occupations_a_trancher(db: Session, user) -> list[dict]:
    """Reprises contestées, pour le tableau de bord des modérateurs RP."""
    O = models.ScoreOccupations
    return [occupation_infos(db, user, o) for o in db.exec(select(O).where(O.status == "contestee").order_by(O.contestee_at)).all()]

def decisions_moderation(db: Session) -> list[models.ScoreOccupations]:
    O = models.ScoreOccupations
    return db.exec(select(O).where(O.decided_at.is_not(None))).all()

#endregion
#region Déclaration et suite

def declarer(db: Session, user, body: dict) -> dict:
    guerre = _require_guerre_en_cours(db, body.get("guerre_id") or 0)
    engagees = _engagees(db, guerre)
    occupantID = body.get("occupant_id")
    if occupantID not in engagees:
        raise HTTPException(status_code=400, detail="Cette civilisation n'est pas engagée dans la guerre")
    if not service.peut_modifier(db, user, occupantID):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation et les modérateurs RP déclarent ses occupations")
    batimentID, connexionID = body.get("batiment_id"), body.get("connexion_id")
    if bool(batimentID) == bool(connexionID):
        raise HTTPException(status_code=400, detail="Choisissez un bâtiment ou une connexion")

    def ennemie(civ):
        return civ in engagees and engagees[civ] != engagees[occupantID]

    if batimentID:
        b = db.get(models.ScoreBatiments, batimentID)
        ville = crud.get_ville_by_id(db, b.ville_id) if b else None
        if not b or not ville:
            raise HTTPException(status_code=404, detail="Le bâtiment n'existe pas")
        if not ennemie(ville.civilisation_id):
            raise HTTPException(status_code=400, detail="Ce bâtiment n'appartient pas à une civilisation du camp d'en face")
        if b.occupe_par is not None or _ouverte_sur(db, batimentID=b.id):
            raise HTTPException(status_code=400, detail="Ce bâtiment est déjà occupé, ou sa reprise est contestée")
        if b.interieur_remparts and b.type != "remparts" and _remparts_tiennent(db, ville.id):
            raise HTTPException(status_code=400, detail="Ce bâtiment est à l'intérieur des remparts : il faut d'abord occuper les remparts de la ville")
        proprietaire, titre = ville.civilisation_id, f"{b.nom} ({service.label_batiment(b)}, {ville.title})"
    else:
        c = db.get(models.ScoreConnexions, connexionID)
        a = crud.get_ville_by_id(db, c.ville_a) if c else None
        z = crud.get_ville_by_id(db, c.ville_b) if c else None
        if not c or not a or not z:
            raise HTTPException(status_code=404, detail="La connexion n'existe pas")
        if occupantID in (a.civilisation_id, z.civilisation_id):
            raise HTTPException(status_code=400, detail="On n'occupe pas une connexion qui relie l'une de ses propres villes")
        cibles = [v.civilisation_id for v in (a, z) if ennemie(v.civilisation_id)]
        if not cibles:
            raise HTTPException(status_code=400, detail="Cette connexion ne touche aucune civilisation du camp d'en face")
        if c.status == "occupee" or _ouverte_sur(db, connexionID=c.id):
            raise HTTPException(status_code=400, detail="Cette connexion est déjà occupée, ou sa reprise est contestée")
        if c.status != "ouverte":
            raise HTTPException(status_code=400, detail="Seule une connexion ouverte peut être occupée")
        proprietaire = cibles[0]
        titre = f"{(cat.CONNEXIONS.get(c.type) or {}).get('label', c.type)} {a.title} – {z.title}"

    occupation = models.ScoreOccupations(
        guerre_id=guerre.id, occupant_id=occupantID, proprietaire_id=proprietaire, batiment_id=batimentID or None,
        connexion_id=connexionID or None, cible_titre=titre, status="active", date_rp=temporalite.date_rp_du_jour(), declared_by=user.id,
    )
    db.add(occupation)
    db.flush()
    _marquer(db, occupation)
    occupant = _titre_civ(db, occupantID)
    _chronologie(db, user, occupation, "occupation", f"{occupant} occupe {titre}", camp=engagees[occupantID])
    db.commit()
    db.refresh(occupation)
    synchroniser(db, _civilisations_touchees(db, occupation))
    _noter_ville(db, user, occupation, None, _etat_texte(db, occupation))
    _notifier(db, user, proprietaire, f"{occupant} occupe {titre}",
              "Il ne vous rapporte plus que la moitié de ses points. Une fois repris en RP, déclarez-le repris depuis la fiche de la guerre.", guerre.id)
    return occupations_guerre(db, user, guerre.id)

def _require_occupation(db: Session, occupationID: int) -> models.ScoreOccupations:
    occupation = db.get(models.ScoreOccupations, occupationID)
    if not occupation:
        raise HTTPException(status_code=404, detail="L'occupation n'existe pas")
    return occupation

def _changer(db: Session, user, occupation: models.ScoreOccupations, nouveau: str, kind: str, titre: str, camp: str | None, description: str | None = None):
    avant = _etat_texte(db, occupation)
    occupation.status = nouveau
    db.add(occupation)
    db.flush()
    _marquer(db, occupation)
    _chronologie(db, user, occupation, kind, titre, description, camp=camp)
    db.commit()
    db.refresh(occupation)
    synchroniser(db, _civilisations_touchees(db, occupation))
    _noter_ville(db, user, occupation, avant, _etat_texte(db, occupation))

def reprendre(db: Session, user, occupationID: int) -> dict:
    occupation = _require_occupation(db, occupationID)
    _require_guerre_en_cours(db, occupation.guerre_id)
    if occupation.status != "active":
        raise HTTPException(status_code=400, detail="Cette occupation n'est plus en cours")
    if not service.peut_modifier(db, user, occupation.proprietaire_id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation occupée et les modérateurs RP déclarent une reprise")
    occupation.reprise_by, occupation.reprise_at = user.id, dt.datetime.now()
    proprietaire = _titre_civ(db, occupation.proprietaire_id)
    camp = _engagees(db, crud_conflits.get_guerre(db, occupation.guerre_id)).get(occupation.proprietaire_id)
    _changer(db, user, occupation, "reprise", "reprise", f"{proprietaire} reprend {occupation.cible_titre}", camp)
    _notifier(db, user, occupation.occupant_id, f"{proprietaire} reprend {occupation.cible_titre}",
              "Si cette reprise n'a pas eu lieu en RP, vous pouvez la contester depuis la fiche de la guerre : un modérateur RP tranchera.",
              occupation.guerre_id)
    return occupations_guerre(db, user, occupation.guerre_id)

def lever(db: Session, user, occupationID: int) -> dict:
    occupation = _require_occupation(db, occupationID)
    _require_guerre_en_cours(db, occupation.guerre_id)
    if occupation.status != "active":
        raise HTTPException(status_code=400, detail="Cette occupation n'est plus en cours")
    if not service.peut_modifier(db, user, occupation.occupant_id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation occupante et les modérateurs RP lèvent l'occupation")
    occupation.levee_at, occupation.levee_raison = dt.datetime.now(), "levée par l'occupant"
    occupant = _titre_civ(db, occupation.occupant_id)
    camp = _engagees(db, crud_conflits.get_guerre(db, occupation.guerre_id)).get(occupation.occupant_id)
    _changer(db, user, occupation, "levee", "reprise", f"{occupant} lève l'occupation de {occupation.cible_titre}", camp)
    _notifier(db, user, occupation.proprietaire_id, f"{occupant} lève l'occupation de {occupation.cible_titre}", None, occupation.guerre_id)
    return occupations_guerre(db, user, occupation.guerre_id)

def contester(db: Session, user, occupationID: int, motif: str | None) -> dict:
    occupation = _require_occupation(db, occupationID)
    _require_guerre_en_cours(db, occupation.guerre_id)
    if occupation.status != "reprise":
        raise HTTPException(status_code=400, detail="Seule une reprise se conteste")
    if occupation.decision is not None:
        raise HTTPException(status_code=400, detail="Un modérateur RP a déjà tranché cette reprise")
    if not service.peut_modifier(db, user, occupation.occupant_id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation occupante et les modérateurs RP contestent une reprise")
    motif = (motif or "").strip() if isinstance(motif, str) else ""
    if not motif:
        raise HTTPException(status_code=400, detail="Expliquez pourquoi la reprise n'a pas eu lieu en RP")
    if len(motif) > MOTIF_MAX:
        raise HTTPException(status_code=400, detail=f"Le motif ne doit pas dépasser {MOTIF_MAX} caractères")
    occupation.contestation, occupation.contestee_by, occupation.contestee_at = motif, user.id, dt.datetime.now()
    occupant = _titre_civ(db, occupation.occupant_id)
    camp = _engagees(db, crud_conflits.get_guerre(db, occupation.guerre_id)).get(occupation.occupant_id)
    _changer(db, user, occupation, "contestee", "occupation", f"{occupant} conteste la reprise de {occupation.cible_titre}", camp, motif)
    _notifier(db, user, occupation.proprietaire_id, f"{occupant} conteste la reprise de {occupation.cible_titre}",
              f"Un modérateur RP va trancher. Motif : {motif}", occupation.guerre_id)
    try:
        crud_notifications.notifier(db, crud_notifications.moderateurs(db), "occupation", "Reprise contestée à trancher",
                                    f"{occupant} : {occupation.cible_titre}", "/moderation", sauf=user.id)
    except Exception as e:
        db.rollback()
        print(f"Notification aux modérateurs non envoyée : {e}")
    return occupations_guerre(db, user, occupation.guerre_id)

def trancher(db: Session, user, occupationID: int, decision: str | None, note: str | None) -> dict:
    crud_conflits._require_moderateur(user)
    occupation = _require_occupation(db, occupationID)
    if occupation.status != "contestee":
        raise HTTPException(status_code=400, detail="Cette reprise n'attend pas de décision")
    if decision not in ("occupant", "proprietaire"):
        raise HTTPException(status_code=400, detail="Donnez raison à l'occupant ou à la civilisation occupée")
    guerre = crud_conflits.get_guerre(db, occupation.guerre_id)
    note = (note or "").strip()[:MOTIF_MAX] if isinstance(note, str) else ""
    occupation.decision, occupation.decision_note = decision, note or None
    occupation.moderator_id, occupation.decided_at = user.id, dt.datetime.now()
    # Guerre finie entre-temps : la décision est notée, mais l'occupation ne reprend pas
    nouveau = "active" if decision == "occupant" and guerre and guerre.status == "en_cours" else ("levee" if decision == "occupant" else "reprise")
    if nouveau == "levee":
        occupation.levee_at, occupation.levee_raison = dt.datetime.now(), "fin de la guerre"
    gagnant = occupation.occupant_id if decision == "occupant" else occupation.proprietaire_id
    titre = (f"Décision de la modération : {occupation.cible_titre} reste occupé par {_titre_civ(db, occupation.occupant_id)}"
             if decision == "occupant" else f"Décision de la modération : la reprise de {occupation.cible_titre} est confirmée")
    _changer(db, user, occupation, nouveau, "occupation" if decision == "occupant" else "reprise", titre, None, note or None)
    for civ in (occupation.occupant_id, occupation.proprietaire_id):
        _notifier(db, user, civ, titre, f"Raison donnée à {_titre_civ(db, gagnant)}." + (f" {note}" if note else ""), occupation.guerre_id)
    return occupations_guerre(db, user, occupation.guerre_id)

#endregion
