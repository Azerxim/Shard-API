"""Dimensions et tracés de la carte."""
import json

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique, frontieres
from .lectures import (
    get_cartographies_by_types,
    get_civilisation_by_id,
    get_dimension_by_id,
    get_members_of_civilisation,
    get_quartier_by_id,
    get_ville_by_id,
    get_villes_by_dimension_id,
)


# Dimensions
def get_dimensions(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Dimensions).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_dimension_by_name(db: Session, name: str):
    statement = select(models.Dimensions).where(models.Dimensions.title == name)
    results = db.exec(statement)
    return results.first()


def get_dimensions_by_title(db: Session, title: str, skip: int = 0, limit: int = 100):
    statement = select(models.Dimensions).where(models.Dimensions.title.like(f"%{title}%")).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def create_dimension(db: Session, user: schemas.Users, v_dimension: schemas.DimensionCreate):
    db_dimension = models.Dimensions(
        title = v_dimension.title,
        link = v_dimension.link,
        description = v_dimension.description
    )
    
    db.add(db_dimension)
    db.commit()
    db.refresh(db_dimension)
    return db_dimension


def delete_dimension(db: Session, user: schemas.Users, v_dimensionid: int):
    db_dimension = get_dimension_by_id(db, v_dimensionid)

    # Vérifier de l'utilisateur actuel
    if not user.is_admin or user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")

    if not db_dimension:
        return {"fonction": "delete_dimension", "erreur": "La dimension n'existe pas"}

    # Une dimension encore référencée ne peut pas être supprimée
    nb_villes = len(get_villes_by_dimension_id(db, v_dimensionid, limit=1))
    nb_marqueurs = len(get_cartographies_by_dimension(db, v_dimensionid, limit=1))
    if nb_villes or nb_marqueurs:
        return {"fonction": "delete_dimension", "erreur": "La dimension est encore utilisée par des villes ou des marqueurs de cartographie"}
    try:
        db.delete(db_dimension)
        db.commit()
        return {"fonction": "delete_dimension", "resultat": "Dimension supprimée"}
    except Exception as e:
        print(f"Erreur lors de la suppression de la dimension {v_dimensionid}: {e}")
        return {"fonction": "delete_dimension", "erreur": "Une erreur est survenue lors de la suppression de la dimension", "details": str(e)}


def update_dimension(db: Session, user: schemas.Users, dimensionID: int, v_dimension: schemas.Dimension):
    # Vérification de l'existence de la dimension
    db_dimension = get_dimension_by_id(db, dimensionID)

    # Vérifier de l'utilisateur actuel
    if not user.is_admin or user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")

    if db_dimension:
        # Mise à jour des informations
        if v_dimension.title is not None:
            db_dimension.title = v_dimension.title
        if v_dimension.link is not None:
            db_dimension.link = v_dimension.link
        if v_dimension.description is not None:
            db_dimension.description = v_dimension.description
        db.add(db_dimension)
        db.commit()
        db.refresh(db_dimension)
        return get_dimension_by_id(db=db, ID=dimensionID)
    return {"error": 404, "text": "La dimension n'a pas été trouvée"}


# Cartographie Markers
def get_cartographies(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Cartographie).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_cartographie_by_id(db: Session, ID: int):
    statement = select(models.Cartographie).where(models.Cartographie.id == ID)
    results = db.exec(statement)
    return results.first()


def get_cartographies_by_dimension(db: Session, dimensionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Cartographie).where(models.Cartographie.dimension_id == dimensionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_cartographies_by_type(db: Session, type: str, skip: int = 0, limit: int = 100):
    statement = select(models.Cartographie).where(models.Cartographie.type == type).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_cartographies_by_type_and_dimension(db: Session, type: str, dimensionID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Cartographie).where(models.Cartographie.type == type).where(models.Cartographie.dimension_id == dimensionID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_cartographies_type(db: Session):
    # destructible : bâtiments et zones d'une ville qu'une guerre RP autorise à détruire (type_id = ville)
    # commerciale : marchés et quartiers marchands d'une ville (type_id = ville) ; leurs boutiques sont les magasins
    # situés à l'intérieur, déterminés par leur position
    types = ["civilisation", "ville", "quartier", "guerre", "destructible", "commerciale"]
    return types


def get_cartographie_civilisation_id(db: Session, type: str, type_id: int):
    # Retrouve la civilisation propriétaire d'une entité cartographiée
    if type == "civilisation":
        db_civilisation = get_civilisation_by_id(db, type_id)
        return db_civilisation.id if db_civilisation else None
    if type in ("ville", "destructible", "commerciale"):
        db_ville = get_ville_by_id(db, type_id)
        return db_ville.civilisation_id if db_ville else None
    if type == "quartier":
        db_quartier = get_quartier_by_id(db, type_id)
        db_ville = get_ville_by_id(db, db_quartier.ville_id) if db_quartier else None
        return db_ville.civilisation_id if db_ville else None
    return None


def check_cartographie_authorisation(db: Session, user: schemas.Users, type: str, type_id: int):
    if type not in get_cartographies_type(db):
        raise HTTPException(status_code=400, detail=f"Type de cartographie inconnu : {type}")
    if type == "guerre":
        # Zones de conflit : guerre en cours, chefs de camp ou modérateurs RP (import local : crud_conflits importe crud)
        from .. import crud_conflits
        db_guerre = crud_conflits.get_guerre(db, type_id)
        if not db_guerre:
            raise HTTPException(status_code=404, detail=f"L'entité {type} {type_id} n'existe pas")
        if not crud_conflits.can_edit_zones(db, user, db_guerre):
            raise HTTPException(status_code=403, detail="Seuls les chefs de camp et les modérateurs RP tracent les zones d'une guerre en cours")
        return
    civilisationID = get_cartographie_civilisation_id(db, type, type_id)
    if civilisationID is None:
        raise HTTPException(status_code=404, detail=f"L'entité {type} {type_id} n'existe pas")
    if user.is_admin:
        return
    if type == "destructible":
        # Les modérateurs RP arbitrent les guerres : ils peuvent aussi désigner ce qui est destructible
        from .. import crud_conflits
        if crud_conflits.is_moderateur(user):
            return
    # Mêmes règles que checkMemberAuth côté ShardUI-2 : Fondateur ou Admin de la civilisation
    db_members = get_members_of_civilisation(db, civilisationID)
    if not any(member.user_id == user.id and member.role in ("Fondateur", "Admin") for member in db_members):
        raise HTTPException(status_code=403, detail="Accès refusé")


def check_zone_commerciale(db: Session, type: str, type_id: int):
    # Une zone commerciale a besoin d'un marché dans sa ville ; celles tracées avant cette règle restent modifiables
    from ..score_rp import service as score_rp  # import local : score_rp importe crud
    if type == "commerciale" and score_rp.marche_manquant(db, type_id):
        raise HTTPException(status_code=400, detail="Une zone commerciale a besoin d'un marché : déclarez-en un dans les bâtiments de la ville")


def check_cartographie_coordinates(coordinates: str):
    try:
        json.loads(coordinates)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Les coordonnées doivent être au format JSON")


# Taille d'un texte de carte, en pixels
TEXTE_CARTE_TAILLE_MIN, TEXTE_CARTE_TAILLE_MAX = 8, 64


# Niveau de zoom d'un texte de carte (0 : un bloc par pixel)
TEXTE_CARTE_ZOOM_MIN, TEXTE_CARTE_ZOOM_MAX = -10, 10


def check_cartographie_text_size(text_size: int | None, text_zoom: int | None = None):
    if text_size is not None and not TEXTE_CARTE_TAILLE_MIN <= text_size <= TEXTE_CARTE_TAILLE_MAX:
        raise HTTPException(status_code=400, detail=f"La taille d'un texte va de {TEXTE_CARTE_TAILLE_MIN} à {TEXTE_CARTE_TAILLE_MAX} pixels")
    if text_zoom is not None and not TEXTE_CARTE_ZOOM_MIN <= text_zoom <= TEXTE_CARTE_ZOOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le niveau de zoom d'un texte va de {TEXTE_CARTE_ZOOM_MIN} à {TEXTE_CARTE_ZOOM_MAX}")


def create_cartographie(db: Session, user: schemas.Users, v_cartographie: schemas.CartographieCreate):
    check_cartographie_authorisation(db, user, v_cartographie.type, v_cartographie.type_id)
    check_zone_commerciale(db, v_cartographie.type, v_cartographie.type_id)
    check_cartographie_coordinates(v_cartographie.coordinates)
    check_cartographie_text_size(v_cartographie.text_size, v_cartographie.text_zoom)
    if not get_dimension_by_id(db, v_cartographie.dimension_id):
        raise HTTPException(status_code=404, detail="La dimension n'existe pas")

    db_cartographie = models.Cartographie(
        title = v_cartographie.title or "",
        description = v_cartographie.description,
        text = v_cartographie.text,
        color = v_cartographie.color or None,  # vide : couleur de la civilisation ou du type
        dimension_id = v_cartographie.dimension_id,
        shape_type = v_cartographie.shape_type,
        coordinates = v_cartographie.coordinates,
        type = v_cartographie.type,
        type_id = v_cartographie.type_id,
        text_size = v_cartographie.text_size,
        text_background = v_cartographie.text_background,
        text_zoom = v_cartographie.text_zoom,
        text_fixed = v_cartographie.text_fixed,
    )

    db.add(db_cartographie)
    db.commit()
    db.refresh(db_cartographie)
    crud_historique.noter_trace(db, user, db_cartographie.type, db_cartographie.type_id, db_cartographie.id, None, db_cartographie)
    frontieres.noter(db, None, db_cartographie)
    return db_cartographie


def delete_cartographie(db: Session, user: schemas.Users, cartographieID: int):
    db_cartographie = get_cartographie_by_id(db, cartographieID)
    if not db_cartographie:
        raise HTTPException(status_code=404, detail="La cartographie n'a pas été trouvée")
    check_cartographie_authorisation(db, user, db_cartographie.type, db_cartographie.type_id)

    if db_cartographie.type == "commerciale":
        # Ses jours de marché disparaissent ; ses foires restent, placées au centre de la ville
        from .. import crud_marches  # import local : crud_marches importe crud
        crud_marches.supprimer_jours_zone(db, db_cartographie.id)
        crud_marches.detacher_zone(db, db_cartographie.id)
    if db_cartographie.type == "guerre":
        # Champ de bataille effacé : ses troupes sont en mouvement (voir crud_troupes)
        crud_nettoyage.liberer_zone(db, db_cartographie.id)
    avant = crud_historique.copie_trace(db_cartographie)
    db.delete(db_cartographie)
    db.commit()
    crud_historique.noter_trace(db, user, avant.type, avant.type_id, avant.id, avant, None)
    frontieres.noter(db, avant, None)
    return True


def delete_cartographies_by_types(db: Session, type: str, id: int):
    # Nettoyage des marqueurs / frontières lors de la suppression de l'entité associée
    for db_cartographie in get_cartographies_by_types(db, type, id, limit=10000):
        if type == "guerre":
            crud_nettoyage.liberer_zone(db, db_cartographie.id)
        db.delete(db_cartographie)
    frontieres.oublier(db, type, id)


def update_cartographie(db: Session, user: schemas.Users, cartographieID: int, v_cartographie: schemas.CartographieUpdate):
    db_cartographie = get_cartographie_by_id(db, cartographieID)
    if not db_cartographie:
        raise HTTPException(status_code=404, detail="La cartographie n'a pas été trouvée")
    check_cartographie_authorisation(db, user, db_cartographie.type, db_cartographie.type_id)

    # Déplacement vers une autre entité : il faut aussi les droits sur la nouvelle
    new_type = v_cartographie.type if v_cartographie.type is not None else db_cartographie.type
    new_type_id = v_cartographie.type_id if v_cartographie.type_id is not None else db_cartographie.type_id
    if (new_type, new_type_id) != (db_cartographie.type, db_cartographie.type_id):
        check_cartographie_authorisation(db, user, new_type, new_type_id)
        check_zone_commerciale(db, new_type, new_type_id)
    if v_cartographie.coordinates is not None:
        check_cartographie_coordinates(v_cartographie.coordinates)
    check_cartographie_text_size(v_cartographie.text_size, v_cartographie.text_zoom)
    if v_cartographie.dimension_id is not None and not get_dimension_by_id(db, v_cartographie.dimension_id):
        raise HTTPException(status_code=404, detail="La dimension n'existe pas")
    avant = crud_historique.copie_trace(db_cartographie)

    for field, value in v_cartographie.model_dump(exclude_unset=True).items():
        if field == "color" and value == "":
            # Couleur retirée : la zone prend celle de sa civilisation (frontières, marqueurs) ou celle du type
            db_cartographie.color = None
        elif value is not None:
            setattr(db_cartographie, field, value)
    db.add(db_cartographie)
    db.commit()
    db.refresh(db_cartographie)
    if (avant.type, avant.type_id) != (db_cartographie.type, db_cartographie.type_id):
        # Zone passée à une autre fiche : retirée de l'une, ajoutée à l'autre
        crud_historique.noter_trace(db, user, avant.type, avant.type_id, avant.id, avant, None)
        crud_historique.noter_trace(db, user, db_cartographie.type, db_cartographie.type_id, db_cartographie.id, None, db_cartographie)
    else:
        crud_historique.noter_trace(db, user, db_cartographie.type, db_cartographie.type_id, db_cartographie.id, avant, db_cartographie)
    frontieres.noter(db, avant, db_cartographie)
    return db_cartographie
