from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import crud, recueils

# Recueils de la bibliothèque (services/recueils.py)
router = APIRouter(prefix="/api/bibliotheque/recueils", tags=["Recueils"])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]
Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))

class Recueil(BaseModel):
    title: str | None = None
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    is_public: bool | None = None
    officiel: bool | None = None    # sélection des modérateurs RP

class Ecrit(BaseModel):
    support: str                    # livre, journal ou message
    ecrit_id: int                   # livre ou journal (celui du message)
    message_id: str | None = None
    note: str | None = None

class Note(BaseModel):
    note: str | None = None

class Ordre(BaseModel):
    ids: list[int]

@router.get("/list")
def read_recueils(viewer: Viewer, db: Session = Depends(get_db)):
    return _json(recueils.lister(db, viewer))

@router.get("/read/{RecueilID}")
def read_recueil(RecueilID: int, viewer: Viewer, db: Session = Depends(get_db)):
    return _json(recueils.lire(db, viewer, RecueilID))

@router.get("/ecrit/{Support}/{EcritID}")
def read_recueils_de_ecrit(Support: str, EcritID: int, viewer: Viewer, db: Session = Depends(get_db)):
    return _json(recueils.de_ecrit(db, viewer, Support, EcritID))

@router.post("/create")
def create_recueil(body: Recueil, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.creer(db, current_user, body.model_dump(exclude_unset=True)))

@router.put("/update/{RecueilID}")
def update_recueil(RecueilID: int, body: Recueil, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.modifier(db, current_user, RecueilID, body.model_dump(exclude_unset=True)))

@router.delete("/delete/{RecueilID}")
def delete_recueil(RecueilID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    recueils.supprimer(db, current_user, RecueilID)
    return _json({"code": 200, "text": "Le recueil est supprimé ; ses écrits restent dans la bibliothèque"})

@router.post("/{RecueilID}/ecrits")
def add_ecrit(RecueilID: int, body: Ecrit, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.ajouter(db, current_user, RecueilID, body.model_dump()))

@router.put("/{RecueilID}/ordre")
def order_ecrits(RecueilID: int, body: Ordre, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.ordonner(db, current_user, RecueilID, body.ids))

@router.put("/ecrits/{ElementID}")
def update_note(ElementID: int, body: Note, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.annoter(db, current_user, ElementID, body.note))

@router.delete("/ecrits/{ElementID}")
def remove_ecrit(ElementID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(recueils.retirer(db, current_user, ElementID))
