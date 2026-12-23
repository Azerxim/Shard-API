"""
Petites annonces entre civilisations : « cherche 4 pains », « offre 6 fers » (items de l'inventaire du score RP).

- Publiées par les dirigeants d'une civilisation publique, lisibles par tous, ouvertes DUREE jours réels.
- Les dirigeants d'une autre civilisation s'y déclarent intéressés ; l'auteur est prévenu.
- La cession elle-même garde ses règles (liaison commerciale, items libres, date de fin). C'est toujours celle qui cède
  qui la fait : l'annonceur pour une offre, l'intéressé pour une demande. Une cession faite depuis l'annonce la conclut.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..db import models
from . import crud, crud_notifications
from .crud_conflits import is_moderateur
from .score_rp import catalogue as cat, service

DUREE = dt.timedelta(days=14)
OUVERTES_MAX = 10       # par civilisation
MESSAGE_MAX = 300
NOMBRE_MAX = service.CESSION_MAX
SENS = {"cherche": "cherche", "offre": "offre"}


def _reponses(db: Session, annonceID: int):
    R = models.AnnoncesReponses
    return db.exec(select(R).where(R.annonce_id == annonceID).order_by(R.id)).all()

def _texte(annonce: models.AnnoncesCommerce) -> str:
    return f"{SENS[annonce.sens]} {annonce.nombre} × {service.label_item(annonce.item)}"

def _infos(db: Session, user, annonce: models.AnnoncesCommerce) -> dict:
    gere = service.peut_modifier(db, user, annonce.civilisation_id)
    reponses = []
    for r in _reponses(db, annonce.id):
        # Les réponses ne sont montrées qu'aux deux côtés
        sienne = service.peut_modifier(db, user, r.civilisation_id)
        civilisation = service._civilisation_courte(db, r.civilisation_id)
        if civilisation and (gere or sienne):
            cedant, acheteur = (annonce.civilisation_id, r.civilisation_id) if annonce.sens == "offre" else (r.civilisation_id, annonce.civilisation_id)
            reponses.append({"civilisation": civilisation, "cedant_id": cedant, "acheteur_id": acheteur, "sienne": sienne,
                             "peut_ceder": gere if annonce.sens == "offre" else sienne})
    return {
        "id": annonce.id, "sens": annonce.sens, "item": annonce.item, "label": service.label_item(annonce.item),
        "genre": cat.genre_item(annonce.item), "nombre": annonce.nombre, "message": annonce.message, "status": annonce.status,
        "civilisation": service._civilisation_courte(db, annonce.civilisation_id),
        "created_at": annonce.created_at, "expire_at": annonce.expire_at, "peut_gerer": gere, "reponses": reponses,
    }

def lister(db: Session, user) -> list:
    A, C = models.AnnoncesCommerce, models.Civilisations
    lignes = db.exec(select(A).where(A.status == "ouverte", A.expire_at > dt.datetime.now(), A.civilisation_id == C.id, C.is_public != False)  # noqa: E712
                     .order_by(col(A.created_at).desc())).all()
    return [_infos(db, user, a) for a in lignes]

def _require(db: Session, ID: int, ouverte: bool = True) -> models.AnnoncesCommerce:
    annonce = db.get(models.AnnoncesCommerce, ID)
    if not annonce:
        raise HTTPException(status_code=404, detail="L'annonce n'existe pas")
    if ouverte and (annonce.status != "ouverte" or annonce.expire_at <= dt.datetime.now()):
        raise HTTPException(status_code=400, detail="Cette annonce n'est plus ouverte")
    return annonce

def _civilisation(db: Session, user, ID):
    civilisation = crud.get_civilisation_by_id(db, ID) if ID else None
    if not civilisation:
        raise HTTPException(status_code=400, detail="Choisissez votre civilisation")
    if not service.peut_modifier(db, user, civilisation.id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants d'une civilisation parlent en son nom")
    if civilisation.is_public is False:
        raise HTTPException(status_code=400, detail="Une civilisation privée ne peut pas publier d'annonce ni y répondre")
    return civilisation

def publier(db: Session, user, body: dict) -> dict:
    civilisation = _civilisation(db, user, body.get("civilisation_id"))
    if body.get("sens") not in SENS:
        raise HTTPException(status_code=400, detail="L'annonce cherche ou offre un item")
    if cat.genre_item(body.get("item")) is None:
        raise HTTPException(status_code=400, detail="Choisissez un item de l'inventaire")
    if not cat.item_actif(body["item"]):
        raise HTTPException(status_code=400, detail=f"{service.label_item(body['item'])} n'est pas disponible pour le moment")
    nombre = body.get("nombre")
    if not isinstance(nombre, int) or not 1 <= nombre <= NOMBRE_MAX:
        raise HTTPException(status_code=400, detail=f"Le nombre va de 1 à {NOMBRE_MAX}")
    message = (body.get("message") or "").strip() or None
    if message and len(message) > MESSAGE_MAX:
        raise HTTPException(status_code=400, detail=f"Le message ne dépasse pas {MESSAGE_MAX} caractères")
    A = models.AnnoncesCommerce
    if len(db.exec(select(A.id).where(A.civilisation_id == civilisation.id, A.status == "ouverte", A.expire_at > dt.datetime.now())).all()) >= OUVERTES_MAX:
        raise HTTPException(status_code=400, detail=f"{civilisation.title} a déjà {OUVERTES_MAX} annonces ouvertes")
    annonce = A(civilisation_id=civilisation.id, sens=body["sens"], item=body["item"], nombre=nombre, message=message,
                created_by=user.id, expire_at=dt.datetime.now() + DUREE)
    db.add(annonce)
    db.commit()
    db.refresh(annonce)
    return _infos(db, user, annonce)

def repondre(db: Session, user, ID: int, civilisationID) -> dict:
    """Se déclarer intéressé : { annonce, liaison } (liaison : la cession est possible dès maintenant)."""
    annonce = _require(db, ID)
    civilisation = _civilisation(db, user, civilisationID)
    if civilisation.id == annonce.civilisation_id:
        raise HTTPException(status_code=400, detail="C'est l'annonce de votre civilisation")
    if not any(r.civilisation_id == civilisation.id for r in _reponses(db, annonce.id)):
        db.add(models.AnnoncesReponses(annonce_id=annonce.id, civilisation_id=civilisation.id, created_by=user.id))
        db.commit()
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id), "annonce",
                                    f"{civilisation.title} répond à votre annonce", f"Votre annonce : {_texte(annonce)}.",
                                    f"/petites-annonces#annonce-{annonce.id}", sauf=user.id)
    cedant, acheteur = (annonce.civilisation_id, civilisation.id) if annonce.sens == "offre" else (civilisation.id, annonce.civilisation_id)
    return {"annonce": _infos(db, user, annonce), "liaison": service.liaison_commerciale(db, cedant, acheteur)}

def retirer_reponse(db: Session, user, ID: int, civilisationID: int) -> dict:
    annonce = _require(db, ID, ouverte=False)
    _civilisation(db, user, civilisationID)
    for r in _reponses(db, annonce.id):
        if r.civilisation_id == civilisationID:
            db.delete(r)
    db.commit()
    return _infos(db, user, annonce)

def fermer(db: Session, user, ID: int) -> dict:
    annonce = _require(db, ID, ouverte=False)
    if not (is_moderateur(user) or service.peut_modifier(db, user, annonce.civilisation_id)):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de cette civilisation et les modérateurs RP retirent son annonce")
    if annonce.status == "ouverte":
        annonce.status = "close"
        db.add(annonce)
        db.commit()
    return {"resultat": "Annonce retirée"}

def conclure(db: Session, ID: int, cedantID: int, acheteurID: int, item: str):
    """Une cession vient d'être faite depuis l'annonce : elle est conclue si la cession lui correspond."""
    annonce = db.get(models.AnnoncesCommerce, ID)
    auteur = cedantID if annonce and annonce.sens == "offre" else acheteurID
    if annonce and annonce.status == "ouverte" and annonce.civilisation_id == auteur and annonce.item == item:
        annonce.status = "conclue"
        db.add(annonce)
        db.commit()
