from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import crud
from ..services.score_rp import catalogue, service

# Score RP (SCORE_RP.md) : catalogue des règles, scores des villes et des civilisations, déclaration des bâtiments
# (services/score_rp/service.py) et des connexions (lot 6). Les modifications renvoient le score de la ville recalculé.
router = APIRouter(prefix="/api/score-rp", tags=["Score RP"])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]
Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))


class BatimentCreate(BaseModel):
    ville_id: int
    type: str
    nom: str
    lits: int | None = None                 # logement
    religion_id: int | None = None          # bâtiment religieux
    animaux: dict[str, int] | None = None   # pâturage : { "moutons": 6 }
    interieur_remparts: bool | None = None

class BatimentUpdate(BaseModel):
    nom: str | None = None
    lits: int | None = None
    religion_id: int | None = None
    animaux: dict[str, int] | None = None
    interieur_remparts: bool | None = None

class SourcesUpdate(BaseModel):
    sources: list[int]                      # identifiants des sources, 3 au plus

class RepartitionEntree(BaseModel):
    receveur_id: int
    nombre: int

class ItemsUpdate(BaseModel):
    receveurs: list[RepartitionEntree]      # items finis donnés à chaque bâtiment renforcé

class ConnexionCreate(BaseModel):
    ville_id: int                           # ville d'où on la déclare (sa civilisation propose)
    autre_ville_id: int
    type: str                               # route ou maritime
    nom: str | None = None
    longueur: int                           # blocs
    relais: int | None = 0                  # route
    caravanier: bool | None = False         # route commerciale (lot 7)
    bateau_a: bool | None = False           # maritime : bateau au port de ville_id
    bateau_b: bool | None = False           # maritime : bateau au port de l'autre ville

class ConnexionUpdate(BaseModel):
    nom: str | None = None
    longueur: int | None = None
    relais: int | None = None
    caravanier: bool | None = None
    bateau_a: bool | None = None
    bateau_b: bool | None = None
    depuis: int | None = None               # ville dont renvoyer le score


@router.get("/catalogue")
def read_catalogue():
    # { categories, batiments, logements, items_bruts, items_finis, especes, connexions, constantes }
    return _json(catalogue.catalogue_public())

@router.get("/armees")
def read_armees(db: Session = Depends(get_db)):
    # { id de ville: soldats } des villes publiques (popups de la carte)
    return _json(service.armees_publiques(db))

@router.get("/ville/{VilleID}")
def read_score_ville(VilleID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { ville, peut_modifier, details, score: { UC, UM, UM_retenues, UR, UR_total, religions }, groupe, batiments,
    #   autres_batiments et inventaire (détails seulement) }
    return _json(service.score_ville(db, viewer, VilleID))

@router.get("/civilisation/{CivilisationID}")
def read_score_civilisation(CivilisationID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { civilisation, peut_modifier, details, total, villes: [{ id, title, UC, UM, UM_retenues, UR_total, batiments }], groupes }
    return _json(service.score_civilisation(db, viewer, CivilisationID))

@router.post("/batiments")
def create_batiment(body: BatimentCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.creer_batiment(db, current_user, body.model_dump()))

@router.put("/batiments/{BatimentID}")
def update_batiment(BatimentID: int, body: BatimentUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Seuls les champs envoyés changent
    return _json(service.modifier_batiment(db, current_user, BatimentID, body.model_dump(exclude_unset=True)))

@router.delete("/batiments/{BatimentID}")
def delete_batiment(BatimentID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.supprimer_batiment(db, current_user, BatimentID))

@router.put("/batiments/{BatimentID}/sources")
def update_sources(BatimentID: int, body: SourcesUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.definir_sources(db, current_user, BatimentID, body.sources))

@router.put("/batiments/{BatimentID}/items")
def update_items(BatimentID: int, body: ItemsUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.definir_items(db, current_user, BatimentID, [r.model_dump() for r in body.receveurs]))


@router.get("/connexions/destinations/{VilleID}")
def read_destinations(VilleID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    # { ville, villes: [{ id, title, civilisation, meme_civilisation, distance }] } : villes que l'on peut relier
    return _json(service.destinations(db, current_user, VilleID))

@router.post("/connexions")
def create_connexion(body: ConnexionCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Entre deux civilisations, la connexion est proposée et l'autre doit l'accepter
    return _json(service.creer_connexion(db, current_user, body.model_dump()))

@router.put("/connexions/{ConnexionID}")
def update_connexion(ConnexionID: int, body: ConnexionUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.modifier_connexion(db, current_user, ConnexionID, body.model_dump(exclude_unset=True)))

@router.delete("/connexions/{ConnexionID}")
def delete_connexion(ConnexionID: int, current_user: CurrentUser, depuis: int | None = None, db: Session = Depends(get_db)):
    return _json(service.supprimer_connexion(db, current_user, ConnexionID, depuis))

_ACTIONS_CONNEXION = {
    "accepter": service.accepter_connexion,
    "refuser": service.refuser_connexion,
    "couper": service.couper_connexion,
    "rouvrir": service.rouvrir_connexion,
}

@router.post("/connexions/{ConnexionID}/{Action}")
def action_connexion(ConnexionID: int, Action: str, current_user: CurrentUser, depuis: int | None = None, db: Session = Depends(get_db)):
    # accepter / refuser (l'autre civilisation), couper (un des deux côtés), rouvrir (celui qui l'a coupée)
    fonction = _ACTIONS_CONNEXION.get(Action)
    if not fonction:
        raise HTTPException(status_code=404, detail="Action inconnue")
    return _json(fonction(db, current_user, ConnexionID, depuis))
