from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session

from ..db import schemas
from ..db.database import get_db
from ..services import crud, releves
from ..services.score_rp import admin, monuments, occupations, service

# Score RP (SCORE_RP.md) : catalogue des règles, scores des villes et des civilisations, déclaration des bâtiments
# (services/score_rp/service.py), des connexions (lot 6), du commerce (lot 7) et des occupations (lot 8). Les modifications renvoient le score de la ville recalculé.
def _catalogue_a_jour(db: Session = Depends(get_db)):
    # Les réglages des administrateurs et les monuments retenus s'appliquent au catalogue avant chaque requête
    service.rafraichir_catalogue(db)

router = APIRouter(prefix="/api/score-rp", tags=["Score RP"], dependencies=[Depends(_catalogue_a_jour)])

CurrentUser = Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]
CurrentAdmin = Annotated[schemas.Users, Depends(crud.secu_get_current_active_admin)]
Viewer = Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)]

def _json(content):
    return JSONResponse(content=jsonable_encoder(content))


class BatimentCreate(BaseModel):
    ville_id: int
    type: str
    nom: str | None = None                  # facultatif : vide, le libellé du type
    religion_id: int | None = None          # bâtiment religieux
    commerce_id: int | None = None          # source : commerce qui l'exploite (facultatif)
    animaux: dict[str, int] | None = None   # pâturage : { "moutons": 6 }
    nombre: int | None = None               # port : bateaux ; marché : commerces (facultatif)
    interieur_remparts: bool | None = None
    # Facultatifs, enregistrés avec le bâtiment (mêmes règles que /production et /receptions)
    productions: dict[str, int] | None = None  # atelier
    item: str | None = None                    # source
    items: list[str] | None = None             # bâtiment civil, militaire ou religieux

class BatimentUpdate(BaseModel):
    nom: str | None = None
    religion_id: int | None = None
    commerce_id: int | None = None          # source : null, plus d'exploitant
    animaux: dict[str, int] | None = None
    nombre: int | None = None
    interieur_remparts: bool | None = None
    productions: dict[str, int] | None = None
    item: str | None = None
    items: list[str] | None = None

class BatimentSimulation(BaseModel):
    ville_id: int | None = None             # nouveau bâtiment : sa ville et son type
    type: str | None = None
    batiment_id: int | None = None          # ou bâtiment modifié
    nom: str | None = None
    religion_id: int | None = None
    animaux: dict[str, int] | None = None
    productions: dict[str, int] | None = None
    item: str | None = None
    items: list[str] | None = None

class ProductionUpdate(BaseModel):
    productions: dict[str, int] | None = None  # atelier : { item de ses recettes: quantité } (4 en tout par défaut)
    item: str | None = None                    # source : l'item brut qu'elle produit, parmi les possibles

class ReceptionsUpdate(BaseModel):
    items: list[str]                        # items finis ou complexes reçus, les emplacements du bâtiment au plus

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

class CessionCreate(BaseModel):
    ville_id: int                           # ville du cédant : les items partent de l'inventaire de son réseau
    acheteur_id: int                        # civilisation reliée par une liaison commerciale
    acheteur_ville_id: int | None = None    # ville de l'acheteur où ils arrivent (par défaut : au bout de la liaison)
    item: str                               # item brut, fini ou complexe
    nombre: int = 1
    fin_rp: str                             # date RP de fin, « 0012-03-01 » (comprise)
    prix_petits: int | None = None          # prix du tout en petits tetras (facultatif, payé en jeu)
    annonce_id: int | None = None           # petite annonce que cette cession conclut

class CessionRevoquer(BaseModel):
    motif: str | None = None                # obligatoire : pourquoi, envoyé à l'autre civilisation

class OccupationCreate(BaseModel):
    guerre_id: int
    occupant_id: int                        # civilisation engagée au nom de laquelle on occupe
    batiment_id: int | None = None          # l'un ou l'autre
    connexion_id: int | None = None

class OccupationAction(BaseModel):
    motif: str | None = None                # contester : pourquoi la reprise n'a pas eu lieu en RP
    decision: str | None = None             # trancher : occupant ou proprietaire
    note: str | None = None                 # trancher : explication de la modération

class MonumentCreate(BaseModel):
    civilisation_id: int
    title: str
    description: str
    points: dict[str, int]                  # { "UC": 30, "UR": 30 }, 60 au plus en tout

class MonumentDecision(BaseModel):
    decision: str                           # retenir ou refuser
    motif: str | None = None                # obligatoire pour refuser
    title: str | None = None                # retenir : nom corrigé
    points: dict[str, int] | None = None    # retenir : points corrigés

class ConnexionUpdate(BaseModel):
    nom: str | None = None
    longueur: int | None = None
    relais: int | None = None
    caravanier: bool | None = None
    bateau_a: bool | None = None
    bateau_b: bool | None = None
    depuis: int | None = None               # ville dont renvoyer le score


@router.get("/catalogue")
def read_catalogue(db: Session = Depends(get_db)):
    # Sans ce qui est désactivé, sauf ce que des villes ont encore (actif: False) : { categories, batiments, items_bruts, items_finis, especes, connexions, constantes }
    return _json(service.catalogue_joueurs(db))

# --- Administration du catalogue (score_rp/admin.py) : administrateurs seulement ---

class TypeBatiment(BaseModel):
    type: str | None = None                 # identifiant, à la création seulement
    label: str
    categorie: str | None = None            # fixée à la création
    points: dict[str, int | None] = {}
    limite: str | None = None
    especes: dict[str, list[str]] | None = None  # pâturage : { espèce: items bruts possibles }
    produit: list[str] = []                 # source : items bruts possibles (un seul choisi par bâtiment)
    places: int | None = None               # source : vide = taux général
    recettes: dict[str, dict[str, int]] = {}  # atelier : { item produit: { ingrédient (« a|b » au choix): nombre } }
    production_max: int | None = None       # atelier : vide = taux général
    emplacements: int | None = None         # civil, militaire, religieux : vide = taux général
    item: str | None = None                 # spécial sans source : item fini
    effet: str | None = None

class Reglages(BaseModel):
    valeurs: dict[str, int]

class ItemCatalogue(BaseModel):
    genre: str | None = None                # brut, fini ou complexe (par défaut), fixé à la création
    sans_source: bool = False               # item fini d'un bâtiment spécial, sans recette ; fixé à la création
    item: str | None = None                 # identifiant, à la création seulement
    label: str
    donne_a: list[str] = []                 # fini, complexe : types de bâtiments qui le reçoivent (sa recette est dans l'atelier)
    unite: str | None = None                # fini, complexe : UC, UM ou UR

@router.get("/admin/catalogue")
def read_catalogue_admin(current_user: CurrentAdmin, db: Session = Depends(get_db)):
    # { batiments, retires, reglages, categories, categories_creables, items_bruts, items_finis, unites, taux_max }
    return _json(admin.catalogue_admin(db))

@router.post("/admin/batiments")
def create_type_batiment(body: TypeBatiment, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.creer_type(db, current_user, body.model_dump()))

@router.put("/admin/batiments/{Type}")
def update_type_batiment(Type: str, body: TypeBatiment, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.modifier_type(db, current_user, Type, body.model_dump()))

@router.delete("/admin/batiments/{Type}")
def delete_type_batiment(Type: str, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.supprimer_type(db, current_user, Type))

@router.post("/admin/batiments/{Type}/retablir")
def restore_type_batiment(Type: str, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.retablir_type(db, current_user, Type))

class Activation(BaseModel):
    actif: bool

@router.put("/admin/batiments/{Type}/actif")
def set_type_actif(Type: str, body: Activation, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.activer(db, current_user, "batiment", Type, body.actif))

@router.put("/admin/items/{Item}/actif")
def set_item_actif(Item: str, body: Activation, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.activer(db, current_user, "item", Item, body.actif))

@router.post("/admin/items")
def create_item(body: ItemCatalogue, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.enregistrer_item(db, current_user, body.item, body.model_dump(), creation=True))

@router.put("/admin/items/{Item}")
def update_item(Item: str, body: ItemCatalogue, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.enregistrer_item(db, current_user, Item, body.model_dump(), creation=False))

@router.delete("/admin/items/{Item}")
def delete_item(Item: str, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.supprimer_item(db, current_user, Item))

@router.post("/admin/items/{Item}/retablir")
def restore_item(Item: str, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.retablir_item(db, current_user, Item))

@router.put("/admin/reglages")
def update_reglages(body: Reglages, current_user: CurrentAdmin, db: Session = Depends(get_db)):
    return _json(admin.modifier_reglages(db, current_user, body.valeurs))

@router.get("/armees")
def read_armees(db: Session = Depends(get_db)):
    # { id de ville: soldats } des villes publiques (popups de la carte)
    return _json(service.armees_publiques(db))

@router.get("/ville/{VilleID}")
def read_score_ville(VilleID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { ville, peut_modifier, details, score: { UC, UM, UM_retenues, UR, UR_total, religions }, groupe, batiments,
    #   connexions ; inventaire du réseau et alertes (détails seulement) }
    return _json(service.score_ville(db, viewer, VilleID))

@router.get("/civilisation/{CivilisationID}")
def read_score_civilisation(CivilisationID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { civilisation, peut_modifier, details, total, villes: [{ id, title, UC, UM, UM_retenues, UR_total, batiments }], groupes ;
    #   inventaire (un par réseau) et alertes (détails seulement) }
    return _json(service.score_civilisation(db, viewer, CivilisationID))

@router.get("/civilisation/{CivilisationID}/evolution")
def read_evolution(CivilisationID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # [{ jour, date_rp, date_rp_texte, habitants, soldats, batiments, villes }] : un relevé par jour réel
    return _json(releves.evolution(db, viewer, CivilisationID))

@router.post("/batiments")
def create_batiment(body: BatimentCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.creer_batiment(db, current_user, body.model_dump()))

@router.post("/batiments/simuler")
def simulate_batiment(body: BatimentSimulation, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Effet d'une déclaration ou d'une modification, sans rien enregistrer :
    # { refus, score, UM_declarees, plafonne, inventaire, disponibles, retablis, en_manque }
    return _json(service.simuler_batiment(db, current_user, body.model_dump()))

@router.put("/batiments/{BatimentID}")
def update_batiment(BatimentID: int, body: BatimentUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Seuls les champs envoyés changent
    return _json(service.modifier_batiment(db, current_user, BatimentID, body.model_dump(exclude_unset=True)))

@router.delete("/batiments/{BatimentID}")
def delete_batiment(BatimentID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(service.supprimer_batiment(db, current_user, BatimentID))

@router.get("/commerce/{CommerceID}/sources")
def read_sources_commerce(CommerceID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { peut_retirer, sources: [{ id, nom, type, label, occupe, ville, civilisation, production? (membres) }] }
    return _json(service.sources_commerce(db, viewer, CommerceID))

@router.delete("/batiments/{BatimentID}/commerce")
def delete_commerce_exploitant(BatimentID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Dirigeants du commerce : cesser d'exploiter une source ; renvoie les sources du commerce
    return _json(service.retirer_commerce(db, current_user, BatimentID))

@router.put("/batiments/{BatimentID}/production")
def update_production(BatimentID: int, body: ProductionUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Refusé s'il manque des items bruts dans l'inventaire
    return _json(service.definir_production(db, current_user, BatimentID, body.model_dump(exclude_none=True)))

@router.put("/batiments/{BatimentID}/receptions")
def update_receptions(BatimentID: int, body: ReceptionsUpdate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Refusé s'il manque ces items dans l'inventaire
    return _json(service.definir_receptions(db, current_user, BatimentID, body.items))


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


@router.get("/civilisation/{CivilisationID}/commerce")
def read_commerce(CivilisationID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    # { civilisation, peut_modifier, date_rp_du_jour, partenaires (avec leurs villes), offres (items libres par réseau),
    #   donnees, recues, closes } (membres)
    return _json(service.commerce_civilisation(db, current_user, CivilisationID))

@router.post("/cessions")
def create_cession(body: CessionCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    # Renvoie le commerce de la civilisation qui cède
    return _json(service.creer_cession(db, current_user, body.model_dump()))

@router.post("/cessions/{CessionID}/revoquer")
def revoke_cession(CessionID: int, body: CessionRevoquer, current_user: CurrentUser, depuis: int | None = None, db: Session = Depends(get_db)):
    # L'une des deux civilisations (ou un modérateur RP) y met fin ; `depuis` : celle qui agit, dont renvoyer le commerce
    return _json(service.revoquer_cession(db, current_user, CessionID, body.motif, depuis))


@router.get("/guerres/{GuerreID}/occupations")
def read_occupations(GuerreID: int, viewer: Viewer, db: Session = Depends(get_db)):
    # { occupations: [...], occupants: civilisations au nom desquelles le visiteur peut déclarer une occupation }
    return _json(occupations.occupations_guerre(db, viewer, GuerreID))

@router.get("/guerres/{GuerreID}/cibles/{OccupantID}")
def read_cibles_occupation(GuerreID: int, OccupantID: int, current_user: CurrentUser, db: Session = Depends(get_db)):
    # { occupant, adversaires: [{ civilisation, villes: [{ id, title, remparts, batiments, connexions }] }] }
    return _json(occupations.cibles_occupation(db, current_user, GuerreID, OccupantID))

@router.post("/occupations")
def create_occupation(body: OccupationCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(occupations.declarer(db, current_user, body.model_dump()))

@router.post("/occupations/{OccupationID}/{Action}")
def action_occupation(OccupationID: int, Action: str, current_user: CurrentUser, body: OccupationAction | None = None, db: Session = Depends(get_db)):
    # reprendre (civilisation occupée), lever et contester (occupant), trancher (modérateur RP) ; renvoie les
    # occupations de la guerre
    body = body or OccupationAction()
    if Action == "reprendre":
        return _json(occupations.reprendre(db, current_user, OccupationID))
    if Action == "lever":
        return _json(occupations.lever(db, current_user, OccupationID))
    if Action == "contester":
        return _json(occupations.contester(db, current_user, OccupationID, body.motif))
    if Action == "trancher":
        return _json(occupations.trancher(db, current_user, OccupationID, body.decision, body.note))
    raise HTTPException(status_code=404, detail="Action inconnue")

@router.get("/civilisation/{CivilisationID}/monuments")
def read_monuments(CivilisationID: int, current_user: Viewer, db: Session = Depends(get_db)):
    # Liste des monuments et propositions de la civilisation (lot 9)
    return _json(monuments.monuments_civilisation(db, current_user, CivilisationID))

@router.post("/monuments")
def create_monument(body: MonumentCreate, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(monuments.proposer(db, current_user, body.model_dump()))

@router.post("/monuments/{MonumentID}/trancher")
def trancher_monument(MonumentID: int, body: MonumentDecision, current_user: CurrentUser, db: Session = Depends(get_db)):
    return _json(monuments.trancher(db, current_user, MonumentID, body.model_dump()))
