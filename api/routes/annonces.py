from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import annonces_commerce, crud
from .score_rp import _catalogue_a_jour

# Petites annonces entre civilisations (services/annonces_commerce.py)
router = APIRouter(prefix="/api/annonces", tags=["Petites annonces"], dependencies=[Depends(_catalogue_a_jour)])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]
Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))

class AnnonceCreate(BaseModel):
    civilisation_id: int
    sens: str                       # cherche ou offre
    item: str
    nombre: int = 1
    message: str | None = None

class Reponse(BaseModel):
    civilisation_id: int

@router.get("/list")
def read_annonces(viewer: Viewer, db: Session = Depends(get_db)):
    return _json(annonces_commerce.lister(db, viewer))

@router.post("/create")
def create_annonce(body: AnnonceCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(annonces_commerce.publier(db, current_user, body.model_dump()))

@router.post("/{AnnonceID}/repondre")
def repondre_annonce(AnnonceID: int, body: Reponse, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(annonces_commerce.repondre(db, current_user, AnnonceID, body.civilisation_id))

@router.delete("/{AnnonceID}/reponses/{CivilisationID}")
def delete_reponse(AnnonceID: int, CivilisationID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(annonces_commerce.retirer_reponse(db, current_user, AnnonceID, CivilisationID))

@router.delete("/{AnnonceID}")
def delete_annonce(AnnonceID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(annonces_commerce.fermer(db, current_user, AnnonceID))
