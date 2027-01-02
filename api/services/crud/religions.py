"""Religions, leurs membres et leur présence dans les villes et quartiers."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique
from .lectures import get_religion_by_id
from .droits import _check_member_rights
from .membres import _add_member, _remove_member, _transfer_founder, _update_member, members_table


def _religion_with_influence(db_religion: models.Religions, influence: float | None):
    # Même format que les religions d'une ville (get_religions_by_ville_id)
    return {
        "id": db_religion.id,
        "title": db_religion.title,
        "color": db_religion.color,
        "icon": db_religion.icon,
        "description": db_religion.description,
        "date_founded": db_religion.date_founded,
        "created_at": db_religion.created_at,
        "is_public": db_religion.is_public,
        "influence": influence
    }


def get_religions(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Religions).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_members_of_religion(db: Session, religionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.ReligionMembers).where(models.ReligionMembers.religion_id == religionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_member_of_religion(db: Session, religionID: int, userID: int):
    statement = select(models.ReligionMembers).where(
        models.ReligionMembers.religion_id == religionID,
        models.ReligionMembers.user_id == userID
    )
    results = db.exec(statement)
    return results.first()


def get_ville_religion_by_id(db: Session, villeID: int, religionID: int):
    statement = select(models.VillesReligions).where(models.VillesReligions.ville_id == villeID, models.VillesReligions.religion_id == religionID)
    results = db.exec(statement)
    return results.first()


def get_religions_by_ville_id(db: Session, villeID: int, skip: int = 0, limit: int = 100):
    statement = select(models.VillesReligions, models.Religions).join(models.Religions, models.VillesReligions.religion_id == models.Religions.id).where(models.VillesReligions.ville_id == villeID).offset(skip).limit(limit)
    results = db.exec(statement)
    resultlist = list()
    for ville_religion, religion in results.all():
        resultlist.append({
            "id": religion.id,
            "title": religion.title,
            "color": religion.color,
            "icon": religion.icon,
            "description": religion.description,
            "date_founded": religion.date_founded,
            "created_at": religion.created_at,
            "is_public": religion.is_public,
            "influence": ville_religion.influence
        })
    return resultlist


def get_villes_by_religion_id(db: Session, religionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.VillesReligions, models.Villes).join(models.Villes, models.VillesReligions.ville_id == models.Villes.id).where(models.VillesReligions.religion_id == religionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return [{"villes_religions": ville_religion, "ville": ville} for ville_religion, ville in results.all()]


def get_religions_by_quartier_id(db: Session, quartierID: int, skip: int = 0, limit: int = 100):
    statement = select(models.QuartiersReligions, models.Religions).join(models.Religions, models.QuartiersReligions.religion_id == models.Religions.id).where(models.QuartiersReligions.quartier_id == quartierID).offset(skip).limit(limit)
    results = db.exec(statement)
    return [_religion_with_influence(religion, quartier_religion.influence) for quartier_religion, religion in results.all()]


def get_quartiers_by_religion_id(db: Session, religionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.QuartiersReligions, models.Quartiers).join(models.Quartiers, models.QuartiersReligions.quartier_id == models.Quartiers.id).where(models.QuartiersReligions.religion_id == religionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return [{"quartiers_religions": quartier_religion, "quartier": quartier} for quartier_religion, quartier in results.all()]


def get_all_of_religion_by_id(db: Session, ID: int):
    statement = select(models.Religions).where(models.Religions.id == ID)
    results = db.exec(statement)
    religion = results.first()
    if not religion:
        return None
    
    villes = get_villes_by_religion_id(db, religion.id)
    quartiers = get_quartiers_by_religion_id(db, religion.id)
    religion_all = {
        'religion': religion,
        'members': members_table(db, get_members_of_religion(db, religion.id)),
        'villes': villes if villes else [],
        'quartiers': quartiers if quartiers else [],
    }
    return religion_all


def create_religion(db: Session, user: schemas.Users, v_religion: schemas.ReligionCreate):
    db_religion = models.Religions(
        title = v_religion.title,
        description = v_religion.description,
        date_founded = v_religion.date_founded,
        is_public = v_religion.is_public,
        color = v_religion.color,
        icon = v_religion.icon,
        created_at = dt.datetime.today()
    )
    
    db.add(db_religion)
    db.commit()
    db.refresh(db_religion) # Rafraîchir pour obtenir l'ID généré

    db_member = models.ReligionMembers(
        user_id=user.id,
        religion_id=db_religion.id,
        role="Fondateur",
        joined_at=dt.datetime.today()
    )
    db.add(db_member)
    db.commit()
    db.refresh(db_member)

    return get_religion_by_id(db=db, ID=db_religion.id), db_member


def delete_religion(db: Session, user: schemas.Users, v_religionid: int):
    db_religion = get_religion_by_id(db, v_religionid)
    db_villes_religions = get_villes_by_religion_id(db, v_religionid, skip=0, limit=1000)
    db_quartiers_religions = get_quartiers_by_religion_id(db, v_religionid, skip=0, limit=1000)
    if not db_religion:
        raise HTTPException(status_code=404, detail="La religion n'existe pas")
    db_members = get_members_of_religion(db, v_religionid, limit=10000)

    # Fondateur ou Admin de la religion, ou administrateur du site
    _check_member_rights(user, db_members)
    
    try:
        for villereligion in db_villes_religions:
            db.delete(villereligion["villes_religions"])
        for quartierreligion in db_quartiers_religions:
            db.delete(quartierreligion["quartiers_religions"])
        for member in db_members:
            db.delete(member)
        crud_nettoyage.detacher_religion(db, v_religionid, db_religion.title)
        db.delete(db_religion)
        db.commit()
        return {"fonction": "delete_religion", "resultat": "Religion supprimée"}
    except Exception as e:
        print(f"Erreur lors de la suppression de la religion {v_religionid}: {e}")
        return {"fonction": "delete_religion", "erreur": "Une erreur est survenue lors de la suppression de la religion", "details": str(e)}


def update_religion(db: Session, user: schemas.Users, religionID: int, v_religion: schemas.Religions):
    # Vérification de l'existence de la religion
    db_religion = get_religion_by_id(db, religionID)
    if not db_religion:
        raise HTTPException(status_code=404, detail="La religion n'existe pas")
    db_members = get_members_of_religion(db, religionID, limit=10000)

    # Fondateur ou Admin de la religion, ou administrateur du site
    _check_member_rights(user, db_members)
    avant = crud_historique.instantane_fiche("religion", db_religion)

    if db_religion:
        # Mise à jour des informations
        if v_religion.title is not None:
            db_religion.title = v_religion.title
        if v_religion.description is not None:
            db_religion.description = v_religion.description
        if v_religion.date_founded is not None:
            db_religion.date_founded = v_religion.date_founded
        if v_religion.color is not None:
            db_religion.color = v_religion.color
        if v_religion.icon is not None:
            db_religion.icon = v_religion.icon
        if v_religion.is_public is not None:
            db_religion.is_public = v_religion.is_public
        db.add(db_religion)
        db.commit()
        db.refresh(db_religion)
        crud_historique.enregistrer(db, user, "religion", religionID, avant, db_religion)
        return get_religion_by_id(db=db, ID=religionID)
    return {"error": 404, "text": "La religion n'a pas été trouvée"}


def transfer_founder_of_religion(db: Session, user: schemas.Users, religionID: int, new_founder_id: int, former_role: str = "Admin"):
    db_religion = get_religion_by_id(db, religionID)
    if not db_religion:
        raise HTTPException(status_code=404, detail="La religion n'existe pas")

    return _transfer_founder(db, user, models.ReligionMembers, "religion_id", religionID, new_founder_id, former_role, "la religion")


def _check_religion_member_rights(db: Session, user: schemas.Users, religionID: int):
    if not get_religion_by_id(db, religionID):
        raise HTTPException(status_code=404, detail="La religion n'existe pas")
    # Fondateur ou Admin de la religion, ou administrateur du site
    _check_member_rights(user, get_members_of_religion(db, religionID, limit=10000))


def add_member_to_religion(db: Session, user: schemas.Users, religionID: int, new_member_id: int, role: str):
    _check_religion_member_rights(db, user, religionID)
    return _add_member(db, models.ReligionMembers, "religion_id", religionID, new_member_id, role)


def remove_member_from_religion(db: Session, user: schemas.Users, religionID: int, member_id: int):
    _check_religion_member_rights(db, user, religionID)
    return _remove_member(db, models.ReligionMembers, "religion_id", religionID, member_id)


def update_member_of_religion(db: Session, user: schemas.Users, religionID: int, member_id: int, member: schemas.ReligionMemberUpdate):
    _check_religion_member_rights(db, user, religionID)
    return _update_member(db, models.ReligionMembers, "religion_id", religionID, member_id, member.role)
