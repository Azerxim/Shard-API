"""
Monuments proposés par les joueurs (lot 9 de PLAN_SCORE_RP.md, « Monuments » de SCORE_RP.md).

- Les dirigeants d'une civilisation proposent un nouveau type de monument : nom, description RP, points (UC, UM, UR ;
  MONUMENT_POINTS_MAX au plus en tout, comme les monuments de base). Trois propositions en attente au plus par
  civilisation.
- Un modérateur RP la **retient** (il peut corriger le nom et les points) ou la **refuse** (avec un motif). Retenu, le
  monument s'ajoute au catalogue pour tout le monde sous le type monument_<id> : une fois par civilisation, comme les
  autres (catalogue.enregistrer_monuments).
- La proposition apparaît dans le tableau de bord des modérateurs RP ; la civilisation est prévenue de la décision.
- Le catalogue est relu de la table avant chaque requête du score RP (rafraichir), pour que tous les processus de
  l'API voient les mêmes monuments.
"""
import datetime as dt
import json

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models
from .. import crud, crud_conflits, crud_notifications
from ..crud_conflits import is_moderateur
from . import catalogue as cat
from . import service

TITRE_MAX = 80
DESCRIPTION_MAX = 1000
MOTIF_MAX = 1000
EN_ATTENTE_MAX = 3
STATUTS = {"proposee": "en attente", "retenu": "retenu", "refuse": "refusé"}


rafraichir = service.rafraichir_monuments


#region Lecture

def monument_infos(db: Session, user, m: models.ScoreMonuments) -> dict:
    civilisation = crud.get_civilisation_by_id(db, m.civilisation_id) if m.civilisation_id else None
    return {
        "id": m.id,
        "type": f"{cat.PREFIXE_MONUMENT}{m.id}" if m.status == "retenu" else None,
        "title": m.title,
        "description": m.description,
        "points": cat.lire_points(m.points),
        "civilisation": {"id": civilisation.id, "title": civilisation.title} if civilisation else None,
        "status": m.status,
        "motif": m.motif,
        "created_at": m.created_at,
        "decided_at": m.decided_at,
        "auteur": crud_conflits._user_summary(db, m.created_by),
        "moderateur": crud_conflits._user_summary(db, m.moderator_id),
        "peut_trancher": m.status == "proposee" and is_moderateur(user),
    }

def monuments_civilisation(db: Session, user, civilisationID: int) -> dict:
    """Les monuments de la liste (de base et retenus) et les propositions de la civilisation (ses dirigeants et les
    modérateurs RP seulement)."""
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    rafraichir(db)
    liste = [{"type": cle, "label": info["label"], "points": cat.points_base(cle), "effet": info.get("effet"),
              "propose": bool(info.get("propose"))}
             for cle, info in cat.BATIMENTS.items() if info["categorie"] == "monument"]
    peut = service.peut_modifier(db, user, civilisationID)
    M = models.ScoreMonuments
    propositions = db.exec(select(M).where(M.civilisation_id == civilisationID).order_by(M.id.desc())).all() if peut else []
    return {
        "liste": liste,
        "propositions": [monument_infos(db, user, m) for m in propositions],
        "peut_proposer": peut,
        "points_max": cat.MONUMENT_POINTS_MAX,
    }

def a_trancher(db: Session, user) -> list[dict]:
    M = models.ScoreMonuments
    return [monument_infos(db, user, m) for m in db.exec(select(M).where(M.status == "proposee").order_by(M.created_at)).all()]

def decisions_moderation(db: Session) -> list[models.ScoreMonuments]:
    M = models.ScoreMonuments
    return db.exec(select(M).where(M.decided_at.is_not(None))).all()

#endregion
#region Proposition et décision

def _texte(valeur, maximum: int, quoi: str, requis: bool = True) -> str | None:
    texte = valeur.strip() if isinstance(valeur, str) else ""
    if not texte:
        if requis:
            raise HTTPException(status_code=400, detail=f"Indiquez {quoi}")
        return None
    if len(texte) > maximum:
        raise HTTPException(status_code=400, detail=f"{quoi[0].upper()}{quoi[1:]} ne doit pas dépasser {maximum} caractères")
    return texte

def _points(valeur) -> dict:
    if not isinstance(valeur, dict):
        raise HTTPException(status_code=400, detail="Indiquez les points du monument")
    points = {}
    for unite, nombre in valeur.items():
        if unite not in cat.UNITES:
            raise HTTPException(status_code=400, detail=f"Unité inconnue : {unite}")
        try:
            nombre = int(nombre or 0)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Les points sont des nombres entiers")
        if nombre < 0:
            raise HTTPException(status_code=400, detail="Les points ne peuvent pas être négatifs")
        if nombre:
            points[unite] = nombre
    total = sum(points.values())
    if not total:
        raise HTTPException(status_code=400, detail="Un monument rapporte des points : UC, UM ou UR")
    if total > cat.MONUMENT_POINTS_MAX:
        raise HTTPException(status_code=400, detail=f"Un monument rapporte au plus {cat.MONUMENT_POINTS_MAX} points en tout")
    return points

def _nom_libre(db: Session, titre: str, sauf: int | None = None):
    rafraichir(db)
    pris = {info["label"].lower() for cle, info in cat.BATIMENTS.items() if cle != f"{cat.PREFIXE_MONUMENT}{sauf}"}
    M = models.ScoreMonuments
    pris |= {m.title.lower() for m in db.exec(select(M).where(M.status == "proposee")).all() if m.id != sauf}
    if titre.lower() in pris:
        raise HTTPException(status_code=400, detail="Un bâtiment ou un monument porte déjà ce nom")

def _notifier(db: Session, user, destinataires, titre: str, texte: str | None, lien: str):
    try:
        crud_notifications.notifier(db, destinataires, "monument", titre, texte, lien, sauf=user.id if user else None)
    except Exception as e:
        db.rollback()
        print(f"Notification de monument non envoyée : {e}")

def proposer(db: Session, user, body: dict) -> dict:
    civilisationID = body.get("civilisation_id")
    civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
    if not civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    if not service.peut_modifier(db, user, civilisation.id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation et les modérateurs RP proposent un monument en son nom")
    titre = _texte(body.get("title"), TITRE_MAX, "le nom du monument")
    description = _texte(body.get("description"), DESCRIPTION_MAX, "ce qu'est le monument")
    points = _points(body.get("points"))
    _nom_libre(db, titre)
    M = models.ScoreMonuments
    if len(db.exec(select(M).where(M.civilisation_id == civilisation.id, M.status == "proposee")).all()) >= EN_ATTENTE_MAX:
        raise HTTPException(status_code=400, detail=f"Votre civilisation a déjà {EN_ATTENTE_MAX} propositions en attente")
    monument = M(title=titre, description=description, points=json.dumps(points), civilisation_id=civilisation.id,
                 status="proposee", created_by=user.id)
    db.add(monument)
    db.commit()
    db.refresh(monument)
    _notifier(db, user, crud_notifications.moderateurs(db), "Monument proposé", f"{civilisation.title} : {titre}", "/moderation")
    return monuments_civilisation(db, user, civilisation.id)

def trancher(db: Session, user, monumentID: int, body: dict) -> dict:
    crud_conflits._require_moderateur(user)
    monument = db.get(models.ScoreMonuments, monumentID)
    if not monument:
        raise HTTPException(status_code=404, detail="La proposition n'existe pas")
    if monument.status != "proposee":
        raise HTTPException(status_code=400, detail="Cette proposition est déjà tranchée")
    decision = body.get("decision")
    if decision not in ("retenir", "refuser"):
        raise HTTPException(status_code=400, detail="Décision inconnue : retenir ou refuser")
    motif = _texte(body.get("motif"), MOTIF_MAX, "le motif", requis=decision == "refuser")
    if decision == "retenir":
        if body.get("title") is not None:
            monument.title = _texte(body.get("title"), TITRE_MAX, "le nom du monument")
        if body.get("points") is not None:
            monument.points = json.dumps(_points(body.get("points")))
        _nom_libre(db, monument.title, sauf=monument.id)
    monument.status = "retenu" if decision == "retenir" else "refuse"
    monument.motif, monument.moderator_id, monument.decided_at = motif, user.id, dt.datetime.now()
    db.add(monument)
    db.commit()
    db.refresh(monument)
    rafraichir(db)
    if decision == "retenir":
        titre, texte = f"Monument retenu : {monument.title}", "Il s'ajoute à la liste des monuments : déclarez-le depuis la fiche d'une ville."
    else:
        titre, texte = f"Monument refusé : {monument.title}", motif
    _notifier(db, user, crud_notifications.gestionnaires(db, "civilisation", monument.civilisation_id), titre,
              f"{texte} {motif}" if decision == "retenir" and motif else texte, f"/civilisation/{monument.civilisation_id}#monuments")
    return monument_infos(db, user, monument)

#endregion
