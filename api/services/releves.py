"""
Relevé quotidien des chiffres de chaque civilisation (habitants, soldats, bâtiments, villes), pour les courbes de sa
fiche. Un relevé par jour réel (deux années RP en font sept) : la boucle lancée avec l'API passe toutes les heures et
met à jour celui du jour, qui garde donc le dernier état de la journée. Rien n'est inventé pour les jours sans API.
"""
import asyncio
import datetime as dt
import math

from fastapi import HTTPException
from sqlmodel import Session, select

from ..db import models
from . import crud, crud_historique, temporalite

INTERVALLE = 3600  # secondes


def relever(db: Session, jour: dt.date | None = None) -> int:
    from .score_rp import service
    from .score_rp.calcul import calculer
    jour = jour or dt.date.today()
    R = models.CivilisationReleves
    nombre = 0
    for civilisationID in db.exec(select(models.Civilisations.id)).all():
        try:
            etat, villes, batiments = service.charger(db, civilisationID)
            total = calculer(etat)["civilisations"].get(civilisationID) or {}
            siennes = {v.id for v in villes.values() if v.civilisation_id == civilisationID}
            releve = db.exec(select(R).where(R.civilisation_id == civilisationID, R.jour == jour)).first() \
                or R(civilisation_id=civilisationID, jour=jour, date_rp=temporalite.date_rp_du_jour())
            releve.date_rp = temporalite.date_rp_du_jour()
            releve.habitants, releve.soldats = math.floor(total.get("UC") or 0), math.floor(total.get("UM") or 0)
            releve.batiments = sum(b.ville_id in siennes for b in batiments.values())
            releve.villes = len(siennes)
            db.add(releve)
            db.commit()
            nombre += 1
        except Exception as erreur:
            db.rollback()
            print(f"Relevé de la civilisation {civilisationID} impossible : {erreur}")
    return nombre

def _relever_dans_sa_session():
    from ..db.database import engine
    with Session(engine) as db:
        relever(db)

async def boucle():
    while True:
        try:
            await asyncio.to_thread(_relever_dans_sa_session)
        except Exception as erreur:
            print(f"Relevé quotidien impossible : {erreur}")
        await asyncio.sleep(INTERVALLE)

def evolution(db: Session, user, civilisationID: int) -> list:
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    R = models.CivilisationReleves
    return [{"jour": r.jour, "date_rp": r.date_rp.isoformat(), "date_rp_texte": temporalite.date_rp_texte(r.date_rp),
             "habitants": r.habitants, "soldats": r.soldats, "batiments": r.batiments, "villes": r.villes}
            for r in db.exec(select(R).where(R.civilisation_id == civilisationID).order_by(R.jour)).all()]
