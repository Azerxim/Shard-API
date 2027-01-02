"""Membres des religions et des commerces : gestion commune (model : table des membres, fk : colonne de l'entité)."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import schemas
from .utilisateurs import get_user_by_id


MEMBER_ROLES = ("Admin", "Membre")


def members_table(db: Session, members):
    # Même format que les membres de /civilisations/read
    table = []
    for member in members:
        member_user = get_user_by_id(db=db, user_id=member.user_id)
        table.append({
            "user_id": member.user_id,
            "role": member.role,
            "joined_at": member.joined_at,
            "username": member_user.username if member_user else None
        })
    return table


def _get_member(db: Session, model, fk: str, entityID: int, userID: int):
    statement = select(model).where(getattr(model, fk) == entityID, model.user_id == userID)
    return db.exec(statement).first()


def _check_member_role(role: str):
    # Le rôle de Fondateur ne s'obtient que par transfert
    if role == "Fondateur":
        raise HTTPException(status_code=400, detail="Utiliser le transfert pour changer de fondateur")
    if role not in MEMBER_ROLES:
        raise HTTPException(status_code=400, detail="Le rôle doit être \"Admin\" ou \"Membre\"")


def _add_member(db: Session, model, fk: str, entityID: int, new_member_id: int, role: str):
    _check_member_role(role)
    if not get_user_by_id(db=db, user_id=new_member_id):
        raise HTTPException(status_code=404, detail="L'utilisateur n'existe pas")
    if _get_member(db, model, fk, entityID, new_member_id):
        raise HTTPException(status_code=400, detail="Cet utilisateur est déjà membre")

    db_member = model(user_id=new_member_id, role=role, joined_at=dt.datetime.today(), **{fk: entityID})
    db.add(db_member)
    db.commit()
    db.refresh(db_member)
    return {"resultat": "Membre ajouté", "member": db_member}


def _remove_member(db: Session, model, fk: str, entityID: int, member_id: int):
    db_member = _get_member(db, model, fk, entityID, member_id)
    if not db_member:
        raise HTTPException(status_code=404, detail="Cet utilisateur n'est pas membre")
    if db_member.role == "Fondateur":
        raise HTTPException(status_code=400, detail="Le fondateur ne peut pas être retiré : le transférer d'abord")
    db.delete(db_member)
    db.commit()
    return {"resultat": "Membre retiré"}


def _update_member(db: Session, model, fk: str, entityID: int, member_id: int, role: str):
    db_member = _get_member(db, model, fk, entityID, member_id)
    if not db_member:
        raise HTTPException(status_code=404, detail="Cet utilisateur n'est pas membre")
    if db_member.role == "Fondateur":
        raise HTTPException(status_code=400, detail="Utiliser le transfert pour changer de fondateur")
    _check_member_role(role)
    db_member.role = role
    db.add(db_member)
    db.commit()
    db.refresh(db_member)
    return {"resultat": "Membre mis à jour", "member": db_member}


def _transfer_founder(db: Session, user: schemas.Users, model, fk: str, entityID: int, new_founder_id: int, former_role: str, label: str):
    # label : "la religion", "le commerce"… (messages d'erreur)
    db_members = db.exec(select(model).where(getattr(model, fk) == entityID)).all()
    db_founder = next((member for member in db_members if member.role == "Fondateur"), None)

    # Seul le fondateur actuel ou un administrateur du site peut transférer
    if not user.is_admin and (db_founder is None or db_founder.user_id != user.id):
        raise HTTPException(status_code=403, detail=f"Seul le fondateur ou un administrateur peut transférer {label}")

    if former_role not in MEMBER_ROLES:
        raise HTTPException(status_code=400, detail="Le rôle de l'ancien fondateur doit être \"Admin\" ou \"Membre\"")
    if not get_user_by_id(db=db, user_id=new_founder_id):
        raise HTTPException(status_code=404, detail="L'utilisateur n'existe pas")
    if db_founder and db_founder.user_id == new_founder_id:
        raise HTTPException(status_code=400, detail="Cet utilisateur est déjà le fondateur")

    # L'ancien fondateur reste membre avec le rôle choisi
    if db_founder:
        db_founder.role = former_role
        db.add(db_founder)

    # Le nouveau fondateur est ajouté s'il n'est pas encore membre
    db_new_founder = _get_member(db, model, fk, entityID, new_founder_id)
    if db_new_founder:
        db_new_founder.role = "Fondateur"
    else:
        db_new_founder = model(user_id=new_founder_id, role="Fondateur", joined_at=dt.datetime.today(), **{fk: entityID})
    db.add(db_new_founder)
    db.commit()

    return db.exec(select(model).where(getattr(model, fk) == entityID)).all()
