from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlmodel import Session

from ..db import schemas
from ..services import crud, crud_historique
from ..db.database import get_db

# Historique des modifications des fiches (voir crud_historique) : auteur, date et champs changés, du plus récent au
# plus ancien, par pages
router = APIRouter(prefix="/api/historique", tags=["Historique"])

Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

@router.get("/{EntityType}/{EntityID}")
def read_historique(EntityType: str, EntityID: int, viewer: Viewer, skip: int = 0, limit: int = crud_historique.PAGE, db: Session = Depends(get_db)):
    # { type, id, entrees: [{ id, action, date, auteur: { id, nom }, champs: [{ champ, label, format, avant, apres }] }], suite }
    return JSONResponse(content=jsonable_encoder(crud_historique.lire(db, viewer, EntityType, EntityID, skip, limit)))
