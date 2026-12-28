"""
Suivre une fiche sans en être membre : civilisation, religion, commerce, alliance, maison, guerre, journal ou recueil.

Les autres domaines appellent `prevenir` quand un fait public arrive (guerre, ville fondée, alliance, élection, foire,
événement, mariage…). Une fiche privée ne prévient que les abonnés qui peuvent encore la voir ; ceux qui reçoivent
déjà la notification du fait comme dirigeants (`deja`) n'en ont pas une seconde. Les messages d'un journal arrivent par Discord : suivi_journaux.py.
"""
from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..db import models
from . import acces_ecrits, crud_historique, crud_notifications

TYPES = {"civilisation": models.Civilisations, "religion": models.Religions, "commerce": models.Commerces,
         "alliance": models.Alliances, "maison": models.Maisons, "guerre": models.Guerres,
         "journal": models.Journaux, "recueil": models.Recueils}
BIBLIOTHEQUE = ("journal", "recueil")  # fiches sous /bibliotheque
ABONNEMENTS_MAX = 200


def _visible(db: Session, user, type_: str, fiche) -> bool:
    if type_ == "maison":
        return True
    if type_ == "guerre":
        return fiche.status in ("en_cours", "terminee")
    if type_ == "journal":
        return acces_ecrits.Lecteur(db, user).peut_lire("journal", fiche)
    if type_ == "recueil":
        from . import recueils
        return recueils.visible(user, fiche)
    return crud_historique.peut_voir(db, user, type_, fiche)

def _fiche(db: Session, user, type_: str, ID: int):
    fiche = db.get(TYPES[type_], ID) if type_ in TYPES else None
    if not fiche or not _visible(db, user, type_, fiche):
        raise HTTPException(status_code=404, detail="Cette fiche n'existe pas")
    return fiche

def _nom(type_: str, fiche) -> str:
    return getattr(fiche, "title", None) or getattr(fiche, "name", None) or getattr(fiche, "nom", None) or type_

def mes_abonnements(db: Session, user) -> list:
    A = models.Abonnements
    suivis = []
    for a in db.exec(select(A).where(A.user_id == user.id).order_by(A.entity_type, A.id)).all():
        fiche = db.get(TYPES[a.entity_type], a.entity_id) if a.entity_type in TYPES else None
        if fiche and _visible(db, user, a.entity_type, fiche):
            dossier = "/bibliotheque" if a.entity_type in BIBLIOTHEQUE else ""
            suivis.append({"type": a.entity_type, "id": a.entity_id, "title": _nom(a.entity_type, fiche), "lien": f"{dossier}/{a.entity_type}/{a.entity_id}"})
    return suivis

def _abonnement(db: Session, user, type_: str, ID: int):
    A = models.Abonnements
    return db.exec(select(A).where(A.user_id == user.id, A.entity_type == type_, A.entity_id == ID)).first()

def suivre(db: Session, user, type_: str, ID: int) -> dict:
    fiche = _fiche(db, user, type_, ID)
    if type_ == "journal" and not fiche.uid:
        raise HTTPException(status_code=400, detail="Ce journal n'a pas de salon Discord : il n'y a rien à suivre")
    if not _abonnement(db, user, type_, ID):
        if len(db.exec(select(models.Abonnements.id).where(models.Abonnements.user_id == user.id)).all()) >= ABONNEMENTS_MAX:
            raise HTTPException(status_code=400, detail=f"Vous suivez déjà {ABONNEMENTS_MAX} fiches")
        if type_ == "journal":
            from . import suivi_journaux
            suivi_journaux.commencer(db, ID)
        db.add(models.Abonnements(user_id=user.id, entity_type=type_, entity_id=ID))
        db.commit()
    return {"suivi": True}

def ne_plus_suivre(db: Session, user, type_: str, ID: int) -> dict:
    abonnement = _abonnement(db, user, type_, ID)
    if abonnement:
        db.delete(abonnement)
        db.commit()
    return {"suivi": False}

def est_suivi(db: Session, user, type_: str, ID: int) -> dict:
    return {"suivi": _abonnement(db, user, type_, ID) is not None}

def prevenir(db: Session, fiches, title: str, text: str | None = None, link: str | None = None, sauf: int | None = None, deja=()):
    """fiches : [(type, id)…] concernées par le fait. À appeler après le commit ; ne fait jamais échouer l'action."""
    try:
        A = models.Abonnements
        destinataires = set()
        for type_, ID in {(t, i) for t, i in fiches if t in TYPES and i}:
            fiche = db.get(TYPES[type_], ID)
            for userID in db.exec(select(A.user_id).where(A.entity_type == type_, A.entity_id == ID)).all() if fiche else ():
                if userID not in destinataires and _visible(db, db.get(models.Users, userID), type_, fiche):
                    destinataires.add(userID)
        crud_notifications.notifier(db, destinataires - set(deja), "suivi", title, text, link, sauf=sauf)
    except Exception as erreur:
        db.rollback()
        print(f"Abonnés non prévenus : {erreur}")
