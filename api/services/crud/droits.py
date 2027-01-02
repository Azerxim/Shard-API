"""Contrôles de droits et visibilité partagés entre les domaines."""
from fastapi import HTTPException
from sqlmodel import Session

from ...db import schemas
from .lectures import get_civilisation_by_id, get_members_of_civilisation


def _check_owner_rights(user: schemas.Users, owner_id: int | None):
    # Auteur de la ressource ou administrateur du site, jamais un compte désactivé
    if user.is_disabled or not (user.is_admin or (owner_id is not None and owner_id == user.id)):
        raise HTTPException(status_code=403, detail="Accès refusé")


def _check_civilisation_rights(db: Session, user: schemas.Users, civilisationID: int | None):
    # Fondateur ou Admin de la civilisation, ou administrateur du site
    db_members = get_members_of_civilisation(db, civilisationID, limit=10000) if civilisationID else []
    _check_member_rights(user, db_members)


def _visibilite_si_inactive(db: Session, element, civilisationID: int | None):
    # Ville ou quartier d'une civilisation inactive : la visibilité demandée est mise de côté jusqu'à la réactivation,
    # l'élément reste privé
    db_civilisation = get_civilisation_by_id(db, civilisationID) if civilisationID else None
    if db_civilisation and db_civilisation.is_inactive:
        element.is_public_avant_inactivite = element.is_public
        element.is_public = False


def _check_member_rights(user: schemas.Users, db_members):
    # Mêmes règles que checkMemberAuth côté ShardUI-2 : Fondateur ou Admin, ou administrateur du site
    if user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")
    if user.is_admin:
        return
    if not any(member.user_id == user.id and member.role in ("Fondateur", "Admin") for member in db_members):
        raise HTTPException(status_code=403, detail="Accès refusé")
