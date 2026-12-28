from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import crud, crud_contrats

# Quêtes et contrats entre joueurs (services/crud_contrats.py)
router = APIRouter(prefix="/api/contrats", tags=["Contrats"])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]
Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))

class ContratBody(BaseModel):
    title: str
    description: str
    type: str
    recompense_petits: int
    ville_id: int | None = None
    fin_rp: str | None = None
    personnage_id: int | None = None
    annonce_id: int | None = None       # création : réponse à cette petite annonce
    auteur_execute: bool = False        # création, sans annonce : l'auteur livre, celui qui accepte paie

class ContratAction(BaseModel):
    motif: str | None = None
    personnage_id: int | None = None    # accepter : sous les traits de

@router.get("/list")
def read_contrats(viewer: Viewer, db: Session = Depends(get_db)):
    return _json(crud_contrats.lister(db, viewer))

@router.post("/create")
def create_contrat(body: ContratBody, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(crud_contrats.proposer(db, current_user, body.model_dump()))

@router.put("/{ContratID}")
def update_contrat(ContratID: int, body: ContratBody, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(crud_contrats.modifier(db, current_user, ContratID, body.model_dump()))

@router.post("/{ContratID}/{Action}")
def action_contrat(ContratID: int, Action: str, body: ContratAction, current_user: CurrentUser, db: Session = Depends(get_db)):
    # accepter, refuser (réponse à une annonce), terminer, abandonner, confirmer, renvoyer, annuler
    return _json(crud_contrats.agir(db, current_user, ContratID, Action, body.model_dump()))
