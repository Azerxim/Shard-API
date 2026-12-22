from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import crud, crud_ventes

# Registre des ventes d'un commerce, réservé à ses dirigeants (services/crud_ventes.py)
router = APIRouter(prefix="/api/ventes", tags=["Commerces"])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))

class VenteCreate(BaseModel):
    commerce_id: int
    article: str
    quantite: int = 1
    prix_petits: int                # prix total, en petits tetras
    acheteur: str | None = None
    note: str | None = None
    date_rp: str | None = None      # par défaut : aujourd'hui dans le RP

@router.get("/commerce/{CommerceID}")
def read_registre(CommerceID: int, current_user: CurrentUser, an: int | None = None, db: Session = Depends(get_db)):
    return _json(crud_ventes.registre(db, current_user, CommerceID, an))

@router.post("/create")
def create_vente(body: VenteCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(crud_ventes.noter(db, current_user, body.model_dump()))

@router.delete("/{VenteID}")
def delete_vente(VenteID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(crud_ventes.supprimer(db, current_user, VenteID))
