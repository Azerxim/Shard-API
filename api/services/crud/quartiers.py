"""Quartiers et leurs religions."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique
from .lectures import get_quartier_by_id, get_religion_by_id, get_ville_by_id
from .droits import _check_civilisation_rights, _visibilite_si_inactive
from .religions import _religion_with_influence, get_religions_by_quartier_id
from .cartographie import delete_cartographies_by_types


def get_quartiers(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Quartiers).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def create_quartier(db: Session, user: schemas.Users, v_quartier: schemas.QuartierCreate):
    db_ville = get_ville_by_id(db, v_quartier.ville_id)
    if not db_ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _check_civilisation_rights(db, user, db_ville.civilisation_id)
    db_quartier = models.Quartiers(
        ville_id = v_quartier.ville_id,
        title = v_quartier.title,
        description = v_quartier.description,
        population = None,  # plus de population par quartier : elle vient des bâtiments, déclarés par ville
        # Sans coordonnées, le quartier est placé au centre de sa ville
        x = v_quartier.x if v_quartier.x is not None else db_ville.x,
        z = v_quartier.z if v_quartier.z is not None else db_ville.z,
        founded_date = v_quartier.founded_date,
        is_public = v_quartier.is_public,
        created_at = dt.datetime.today()
    )
    _visibilite_si_inactive(db, db_quartier, db_ville.civilisation_id)
    
    db.add(db_quartier)
    db.commit()
    db.refresh(db_quartier)
    return db_quartier


def delete_quartier(db: Session, user: schemas.Users, v_quartierid: int):
    db_quartier = get_quartier_by_id(db, v_quartierid)
    if not db_quartier:
        raise HTTPException(status_code=404, detail="Le quartier n'existe pas")
    db_ville = get_ville_by_id(db, db_quartier.ville_id)
    _check_civilisation_rights(db, user, db_ville.civilisation_id if db_ville else None)

    try:
        _delete_quartier_dependencies(db, v_quartierid)
        db.delete(db_quartier)
        db.commit()
        return {"fonction": "delete_quartier", "resultat": "Quartier supprimé"}
        # script = f'; DELETE FROM `Cartographie` WHERE `type` = "quartier" AND `type_id` = "{v_quartierid}"'
        # script += f'; DELETE FROM `Quartiers` WHERE `id` = "{v_quartierid}"'
        # db.execute(script)
    except Exception as e:
        print(f"Erreur lors de la suppression du quartier {v_quartierid}: {e}")
        return {"fonction": "delete_quartier", "erreur": "Une erreur est survenue lors de la suppression du quartier", "details": str(e)}


def update_quartier(db: Session, user: schemas.Users, quartierID: int, v_quartier: schemas.Quartier):
    # Vérification de l'existence du quartier
    db_quartier = get_quartier_by_id(db, quartierID)
    if not db_quartier:
        raise HTTPException(status_code=404, detail="Le quartier n'existe pas")
    db_ville = get_ville_by_id(db, db_quartier.ville_id)
    _check_civilisation_rights(db, user, db_ville.civilisation_id if db_ville else None)
    # Déplacer le quartier vers une autre ville demande aussi des droits sur la civilisation de celle-ci
    if v_quartier.ville_id is not None and v_quartier.ville_id != db_quartier.ville_id:
        target_ville = get_ville_by_id(db, v_quartier.ville_id)
        if not target_ville:
            raise HTTPException(status_code=404, detail="La ville n'existe pas")
        _check_civilisation_rights(db, user, target_ville.civilisation_id)
    avant = crud_historique.instantane_fiche("quartier", db_quartier)

    if db_quartier:
        # Mise à jour des informations
        if v_quartier.ville_id is not None:
            db_quartier.ville_id = v_quartier.ville_id
        if v_quartier.title is not None:
            db_quartier.title = v_quartier.title
        if v_quartier.description is not None:
            db_quartier.description = v_quartier.description
        if v_quartier.x is not None:
            db_quartier.x = v_quartier.x
        if v_quartier.z is not None:
            db_quartier.z = v_quartier.z
        if v_quartier.founded_date is not None:
            db_quartier.founded_date = v_quartier.founded_date
        if v_quartier.is_public is not None:
            db_quartier.is_public = v_quartier.is_public
            db_ville_quartier = get_ville_by_id(db, db_quartier.ville_id)
            _visibilite_si_inactive(db, db_quartier, db_ville_quartier.civilisation_id if db_ville_quartier else None)
        db.add(db_quartier)
        db.commit()
        db.refresh(db_quartier)
        crud_historique.enregistrer(db, user, "quartier", quartierID, avant, db_quartier)
        return get_quartier_by_id(db=db, ID=quartierID)
    return {"error": 404, "text": "Le quartier n'a pas été trouvé"}


def _delete_quartier_dependencies(db: Session, quartierID: int):
    # Frontières, religions et habitants du quartier ; la suppression du quartier et le commit restent à l'appelant
    delete_cartographies_by_types(db, "quartier", quartierID)
    crud_nettoyage.detacher_quartier(db, quartierID)
    links = db.exec(select(models.QuartiersReligions).where(models.QuartiersReligions.quartier_id == quartierID)).all()
    for db_link in links:
        db.delete(db_link)


def get_all_of_quartier_by_id(db: Session, ID: int):
    db_quartier = get_quartier_by_id(db, ID)
    if not db_quartier:
        return None
    return {
        'quartier': db_quartier,
        'ville': get_ville_by_id(db, db_quartier.ville_id),
        'religions': get_religions_by_quartier_id(db, ID),
    }


def _check_quartier_rights(db: Session, user: schemas.Users, quartierID: int):
    # Fondateur ou Admin de la civilisation de la ville du quartier, ou administrateur du site
    db_quartier = get_quartier_by_id(db, quartierID)
    if not db_quartier:
        raise HTTPException(status_code=404, detail="Le quartier n'existe pas")
    db_ville = get_ville_by_id(db, db_quartier.ville_id)
    _check_civilisation_rights(db, user, db_ville.civilisation_id if db_ville else None)
    return db_quartier


def _quartier_religion_link(db: Session, quartierID: int, religionID: int):
    statement = select(models.QuartiersReligions).where(
        models.QuartiersReligions.quartier_id == quartierID,
        models.QuartiersReligions.religion_id == religionID
    )
    return db.exec(statement).first()


def add_religion_to_quartier(db: Session, user: schemas.Users, quartierID: int, religionID: int, influence: float):
    _check_quartier_rights(db, user, quartierID)
    db_religion = get_religion_by_id(db, religionID)
    if not db_religion:
        raise HTTPException(status_code=404, detail="La religion n'existe pas")
    if _quartier_religion_link(db, quartierID, religionID):
        raise HTTPException(status_code=400, detail="Cette religion est déjà présente dans le quartier")

    db.add(models.QuartiersReligions(quartier_id=quartierID, religion_id=religionID, influence=influence))
    db.commit()
    return {"resultat": "Religion ajoutée au quartier", "religion": _religion_with_influence(db_religion, influence)}


def update_influence_of_religion_in_quartier(db: Session, user: schemas.Users, quartierID: int, religionID: int, influence: float):
    _check_quartier_rights(db, user, quartierID)
    db_link = _quartier_religion_link(db, quartierID, religionID)
    if not db_link:
        raise HTTPException(status_code=404, detail="La religion n'est pas associée au quartier")

    db_link.influence = influence
    db.add(db_link)
    db.commit()
    db.refresh(db_link)
    return {"resultat": "Influence mise à jour", "religion": _religion_with_influence(get_religion_by_id(db, religionID), db_link.influence)}


def delete_religion_from_quartier(db: Session, user: schemas.Users, quartierID: int, religionID: int):
    _check_quartier_rights(db, user, quartierID)
    db_link = _quartier_religion_link(db, quartierID, religionID)
    if not db_link:
        raise HTTPException(status_code=404, detail="La religion n'est pas associée au quartier")

    db.delete(db_link)
    db.commit()
    return {"resultat": "Religion retirée du quartier"}
