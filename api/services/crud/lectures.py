"""Lectures simples partagées entre les domaines (par identifiant, par parent). Aucun contrôle de droits, aucun import
d'un autre module de ce paquet : c'est ce qui évite les imports circulaires."""
from sqlmodel import Session, select

from ...db import models


def get_members_of_civilisation(db: Session, civilisationID: int, skip: int = 0, limit: int = 100):
    statement = select(models.CivilisationMembers).where(models.CivilisationMembers.civilisation_id == civilisationID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_civilisation_by_id(db: Session, ID: int):
    statement = select(models.Civilisations).where(models.Civilisations.id == ID)
    results = db.exec(statement)
    return results.first()


def get_gouvernement_by_id(db: Session, ID: int):
    statement = select(models.Gouvernements).where(models.Gouvernements.id == ID)
    results = db.exec(statement)
    return results.first()


def get_ville_by_id(db: Session, ID: int):
    statement = select(models.Villes).where(models.Villes.id == ID)
    results = db.exec(statement)
    return results.first()


def get_villes_by_civilisation_id(db: Session, civilisationID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Villes).where(models.Villes.civilisation_id == civilisationID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_villes_by_dimension_id(db: Session, dimensionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Villes).where(models.Villes.dimension_id == dimensionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_quartier_by_id(db: Session, ID: int):
    statement = select(models.Quartiers).where(models.Quartiers.id == ID)
    results = db.exec(statement)
    return results.first()


def get_quartiers_by_ville_id(db: Session, villeID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Quartiers).where(models.Quartiers.ville_id == villeID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_religion_by_id(db: Session, ID: int):
    statement = select(models.Religions).where(models.Religions.id == ID)
    results = db.exec(statement)
    return results.first()


def get_dimension_by_id(db: Session, ID: int):
    statement = select(models.Dimensions).where(models.Dimensions.id == ID)
    results = db.exec(statement)
    return results.first()


def get_cartographies_by_types(db: Session, type: str, id: int, skip: int = 0, limit: int = 100):
    statement = select(models.Cartographie).where(models.Cartographie.type == type).where(models.Cartographie.type_id == id).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()
