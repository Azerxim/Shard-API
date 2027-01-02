"""Effets du score sur le reste du site : population, religions, armée et capitale des villes."""
import math

from sqlmodel import Session, select, col

from ....db import models
from ..calcul import calculer
from .chargement import charger

CAPITALES = ("hotel_de_ville", "maison_conseil")


def habitants(score: dict) -> int:
    return int(math.floor(score.get("UC") or 0))


def soldats(score: dict) -> int:
    return int(math.floor(score.get("UM_retenues") or 0))


def scores_villes(db: Session, civilisationID: int | None) -> dict:
    """{ ville_id: { UC, UM, UM_retenues, UR, UR_total, groupe } } des villes d'une civilisation."""
    if not civilisationID:
        return {}
    return calculer(charger(db, civilisationID)[0])["villes"]


def armee_ville(db: Session, ville: models.Villes) -> tuple[int, int]:
    """(habitants, soldats autorisés) d'une ville : ses UC et ses UM retenues sous le plafond (100 % des UC totales)."""
    score = scores_villes(db, ville.civilisation_id).get(ville.id) or {}
    return habitants(score), soldats(score)


def peut_etre_capitale(db: Session, villeID: int | None) -> bool:
    if not villeID:
        return False
    return db.exec(select(models.ScoreBatiments).where(
        models.ScoreBatiments.ville_id == villeID, col(models.ScoreBatiments.type).in_(CAPITALES),
    )).first() is not None


MESSAGE_CAPITALE = ("Seule une ville qui a un hôtel de ville ou une maison du conseil peut être capitale : "
                    "déclarez-en un dans les bâtiments de la ville, puis faites-en la capitale.")


def synchroniser(db: Session, civilisationID: int | None, commit: bool = True):
    """Population (UC) et influence des religions (part des UR) de chaque ville de la civilisation."""
    if not civilisationID:
        return
    etat, villes, _ = charger(db, civilisationID)
    resultat = calculer(etat)
    for villeID, ville in villes.items():
        score = resultat["villes"][villeID]
        population = habitants(score)
        if ville.population != population:
            ville.population = population
            db.add(ville)
        ur = {religionID: valeur for religionID, valeur in score["UR"].items() if religionID and valeur > 0}
        total = sum(ur.values())
        liens = db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == villeID)).all()
        existants = {}
        for lien in liens:
            if lien.religion_id not in ur or lien.religion_id in existants:
                db.delete(lien)
            else:
                existants[lien.religion_id] = lien
        for religionID, valeur in ur.items():
            influence = round(valeur / total * 100, 1)
            lien = existants.get(religionID) or models.VillesReligions(ville_id=villeID, religion_id=religionID)
            if lien.influence != influence or lien.id is None:
                lien.influence = influence
                db.add(lien)
    if commit:
        db.commit()
