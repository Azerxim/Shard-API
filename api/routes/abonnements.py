from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import abonnements, crud, envoi_notifications

# Réglages des notifications : canaux par famille, appareils (Web Push) et fiches suivies
router = APIRouter(prefix="/api/notifications", tags=["Notifications"])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))

class Canaux(BaseModel):
    site: bool | None = None
    discord: bool | None = None
    telephone: bool | None = None

class Appareil(BaseModel):
    endpoint: str
    p256dh: str
    auth: str
    nom: str | None = None

@router.get("/preferences")
def read_preferences(current_user: CurrentUser, db: Session = Depends(get_db)):
    # { familles: [{ famille, label, aide, site, discord, telephone }], discord_lie, appareils, cle_publique }
    return _json(envoi_notifications.preferences(db, current_user))

@router.put("/preferences/{Famille}")
def update_preferences(Famille: str, body: Canaux, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(envoi_notifications.choisir(db, current_user, Famille, body.model_dump()))

@router.post("/appareils")
def create_appareil(body: Appareil, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(envoi_notifications.abonner_appareil(db, current_user, body.model_dump()))

@router.delete("/appareils/{AppareilID}")
def delete_appareil(AppareilID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(envoi_notifications.retirer_appareil(db, current_user, AppareilID))

@router.get("/abonnements")
def read_abonnements(current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(abonnements.mes_abonnements(db, current_user))

@router.get("/abonnements/{Type}/{ID}")
def read_abonnement(Type: str, ID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(abonnements.est_suivi(db, current_user, Type, ID))

@router.put("/abonnements/{Type}/{ID}")
def create_abonnement(Type: str, ID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(abonnements.suivre(db, current_user, Type, ID))

@router.delete("/abonnements/{Type}/{ID}")
def delete_abonnement(Type: str, ID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(abonnements.ne_plus_suivre(db, current_user, Type, ID))
