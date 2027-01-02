"""Droits et visibilité : qui lit, qui modifie une ville, un bâtiment ou une connexion."""
from fastapi import HTTPException
from sqlmodel import Session

from ....db import models
from ... import crud, crud_historique
from ...crud_conflits import can_manage_entity, is_moderateur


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


def _cotes(db: Session, user, a: models.Villes, b: models.Villes) -> set[int]:
    """Civilisations des deux bouts au nom desquelles l'utilisateur agit (les deux pour un modérateur RP)."""
    return {v.civilisation_id for v in (a, b) if peut_modifier(db, user, v.civilisation_id)}
