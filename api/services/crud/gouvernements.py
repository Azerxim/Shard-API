"""Gouvernements des civilisations."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_historique
from .lectures import get_civilisation_by_id, get_gouvernement_by_id
from .droits import _check_civilisation_rights


def get_gouvernements(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Gouvernements).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def create_gouvernement(db: Session, user: schemas.Users, v_gouvernement: schemas.GouvernementCreate):
    _check_civilisation_rights(db, user, v_gouvernement.civilisation_id)
    db_gouvernement = models.Gouvernements(
        civilisation_id = v_gouvernement.civilisation_id,
        title = v_gouvernement.title,
        type = v_gouvernement.type,
        description = v_gouvernement.description,
        devise = v_gouvernement.devise,
        hymne = v_gouvernement.hymne,
        created_at = dt.datetime.today()
    )
    
    db.add(db_gouvernement)
    db.commit()
    db.refresh(db_gouvernement)
    return db_gouvernement


def delete_gouvernement(db: Session, user: schemas.Users, v_gouvernementid: int):
    db_gouvernement = get_gouvernement_by_id(db, v_gouvernementid)
    if not db_gouvernement:
        raise HTTPException(status_code=404, detail="Le gouvernement n'existe pas")
    _check_civilisation_rights(db, user, db_gouvernement.civilisation_id)
    db_civilisation = get_civilisation_by_id(db, db_gouvernement.civilisation_id) if db_gouvernement.civilisation_id else None
    try:
        if db_civilisation:
            db_civilisation.gouvernement_id = None
            db.add(db_civilisation)
        db.delete(db_gouvernement)
        db.commit()
        return {"fonction": "delete_gouvernement", "resultat": "Gouvernement supprimé"}
    except Exception as e:
        print(f"Erreur lors de la suppression du gouvernement {v_gouvernementid}: {e}")
        return {"fonction": "delete_gouvernement", "erreur": "Une erreur est survenue lors de la suppression du gouvernement", "details": str(e)}


def update_gouvernement(db: Session, user: schemas.Users, gouvernementID: int, v_gouvernement: schemas.GouvernementCreate):
    # Vérification de l'existence du gouvernement
    db_gouvernement = get_gouvernement_by_id(db, gouvernementID)
    if not db_gouvernement:
        raise HTTPException(status_code=404, detail="Le gouvernement n'existe pas")
    _check_civilisation_rights(db, user, db_gouvernement.civilisation_id)
    # Rattacher le gouvernement à une autre civilisation demande aussi des droits sur celle-ci
    if v_gouvernement.civilisation_id is not None and v_gouvernement.civilisation_id != db_gouvernement.civilisation_id:
        _check_civilisation_rights(db, user, v_gouvernement.civilisation_id)
    avant = crud_historique.instantane(db_gouvernement, crud_historique.CHAMPS_GOUVERNEMENT)

    if db_gouvernement:
        # Mise à jour des informations
        if v_gouvernement.civilisation_id is not None:
            db_gouvernement.civilisation_id = v_gouvernement.civilisation_id
        if v_gouvernement.title:
            db_gouvernement.title = v_gouvernement.title
        if v_gouvernement.type is not None:
            db_gouvernement.type = v_gouvernement.type
        if v_gouvernement.description is not None:
            db_gouvernement.description = v_gouvernement.description
        if v_gouvernement.devise is not None:
            db_gouvernement.devise = v_gouvernement.devise
        if v_gouvernement.hymne is not None:
            db_gouvernement.hymne = v_gouvernement.hymne
        db.add(db_gouvernement)
        db.commit()
        db.refresh(db_gouvernement)
        crud_historique.enregistrer(db, user, "civilisation", db_gouvernement.civilisation_id, avant, db_gouvernement,
                                    crud_historique.CHAMPS_GOUVERNEMENT, action="gouvernement")
        return get_gouvernement_by_id(db=db, ID=gouvernementID)
    return {"error": 404, "text": "Le gouvernement n'a pas été trouvé"}
