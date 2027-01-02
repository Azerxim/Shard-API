"""Villes."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique, frontieres
from .lectures import get_cartographies_by_types, get_civilisation_by_id, get_quartiers_by_ville_id, get_ville_by_id
from .droits import _check_civilisation_rights, _visibilite_si_inactive
from .quartiers import _delete_quartier_dependencies
from .cartographie import delete_cartographies_by_types


def get_villes(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Villes).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def create_ville(db: Session, user: schemas.Users, v_ville: schemas.VilleCreate):
    if not get_civilisation_by_id(db, v_ville.civilisation_id):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    _check_civilisation_rights(db, user, v_ville.civilisation_id)
    # Une ville neuve n'a aucun bâtiment : ni habitant (sa population = ses UC du score RP), ni hôtel de ville pour
    # être capitale (score_rp.service)
    if v_ville.is_capital:
        from ..score_rp import service as score_rp  # import local : le score RP importe crud
        raise HTTPException(status_code=400, detail=score_rp.MESSAGE_CAPITALE)
    db_ville = models.Villes(
        civilisation_id = v_ville.civilisation_id,
        title = v_ville.title,
        description = v_ville.description,
        introduction = (v_ville.introduction or "").strip() or None,
        population = 0,
        dimension_id = v_ville.dimension_id,
        x = v_ville.x,
        z = v_ville.z,
        founded_date = v_ville.founded_date,
        is_capital = v_ville.is_capital,
        is_public = v_ville.is_public,
        created_at = dt.datetime.today()
    )
    _visibilite_si_inactive(db, db_ville, v_ville.civilisation_id)
    
    db.add(db_ville)
    db.commit()
    db.refresh(db_ville)
    if db_ville.is_public is not False:
        from .. import abonnements  # import local : les abonnements importent crud
        abonnements.prevenir(db, [("civilisation", db_ville.civilisation_id)], f"Nouvelle ville : {db_ville.title}",
                             None, f"/civilisation/{db_ville.civilisation_id}/ville/{db_ville.id}", sauf=user.id)
        db.refresh(db_ville)
    return db_ville


def _delete_ville_tree(db: Session, db_ville: models.Villes):
    # Ville, quartiers et leurs dépendances ; le commit reste à l'appelant
    for quartier in get_quartiers_by_ville_id(db, db_ville.id, limit=10000):
        _delete_quartier_dependencies(db, quartier.id)
        db.delete(quartier)
    delete_cartographies_by_types(db, "ville", db_ville.id)
    delete_cartographies_by_types(db, "destructible", db_ville.id)
    from .. import crud_marches, crud_fermes  # import local : ces modules importent crud
    crud_marches.supprimer_foires_ville(db, db_ville.id)
    for zone in get_cartographies_by_types(db, "commerciale", db_ville.id, limit=10000):
        crud_marches.supprimer_jours_zone(db, zone.id)
    delete_cartographies_by_types(db, "commerciale", db_ville.id)
    crud_fermes.detacher_ville(db, db_ville.id)
    crud_nettoyage.detacher_ville(db, db_ville.id)
    db.delete(db_ville)


def delete_ville(db: Session, user: schemas.Users, v_villeid: int):
    db_ville = get_ville_by_id(db, v_villeid)
    if not db_ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _check_civilisation_rights(db, user, db_ville.civilisation_id)
    try:
        _delete_ville_tree(db, db_ville)
        db.commit()
        return {"fonction": "delete_ville", "resultat": "Ville supprimée"}
        # script = f'; DELETE FROM `Cartographie` WHERE `type` = "quartier" AND `type_id` IN (SELECT `id` FROM `Quartiers` WHERE `ville_id` = "{v_villeid}")'
        # script += f'; DELETE FROM `Cartographie` WHERE `type` = "ville" AND `type_id` = "{v_villeid}"'
        # script += f'; DELETE FROM `Quartiers` WHERE `ville_id` = "{v_villeid}"'
        # script += f'; DELETE FROM `Villes` WHERE `id` = "{v_villeid}"'
    except Exception as e:
        print(f"Erreur lors de la suppression de la ville {v_villeid}: {e}")
        return {"fonction": "delete_ville", "erreur": "Une erreur est survenue lors de la suppression de la ville", "details": str(e)}


def update_ville(db: Session, user: schemas.Users, villeID: int, v_ville: schemas.Ville):
    # Vérification de l'existence de la ville
    db_ville = get_ville_by_id(db, villeID)
    if not db_ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _check_civilisation_rights(db, user, db_ville.civilisation_id)
    # Déplacer la ville vers une autre civilisation demande aussi des droits sur celle-ci
    if v_ville.civilisation_id is not None and v_ville.civilisation_id != db_ville.civilisation_id:
        if not get_civilisation_by_id(db, v_ville.civilisation_id):
            raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
        _check_civilisation_rights(db, user, v_ville.civilisation_id)
    avant = crud_historique.instantane_fiche("ville", db_ville)

    if db_ville:
        # Mise à jour des informations
        if v_ville.civilisation_id is not None:
            db_ville.civilisation_id = v_ville.civilisation_id
        if v_ville.title is not None:
            db_ville.title = v_ville.title
        if v_ville.description is not None:
            db_ville.description = v_ville.description
        # Introduction vidée : la carte reprend un extrait de la description
        if v_ville.introduction is not None:
            db_ville.introduction = v_ville.introduction.strip() or None
        # La population ne se saisit pas : ce sont les UC du score RP (score_rp.service.synchroniser)
        if v_ville.dimension_id is not None:
            db_ville.dimension_id = v_ville.dimension_id
        if v_ville.x is not None:
            db_ville.x = v_ville.x
        if v_ville.z is not None:
            db_ville.z = v_ville.z
        if v_ville.founded_date is not None:
            db_ville.founded_date = v_ville.founded_date
        if v_ville.is_capital is not None:
            from ..score_rp import service as score_rp  # import local : le score RP importe crud
            if v_ville.is_capital and not db_ville.is_capital and not score_rp.peut_etre_capitale(db, db_ville.id):
                raise HTTPException(status_code=400, detail=score_rp.MESSAGE_CAPITALE)
            db_ville.is_capital = v_ville.is_capital
        if v_ville.is_public is not None:
            db_ville.is_public = v_ville.is_public
            _visibilite_si_inactive(db, db_ville, db_ville.civilisation_id)
        ancienne_civilisation = avant.get("civilisation_id")
        db.add(db_ville)
        db.commit()
        db.refresh(db_ville)
        if ancienne_civilisation != db_ville.civilisation_id:
            # La ville emporte ses bâtiments : le score des deux civilisations change (groupes, plafond des soldats)
            from ..score_rp import service as score_rp
            score_rp.detacher_ville_du_commerce(db, db_ville.id)  # ses cessions et ses achats ne la suivent pas
            frontieres.noter_transfert(db, db_ville.id, ancienne_civilisation, db_ville.civilisation_id)
            crud_nettoyage.lever_occupations_ville(db, db_ville.id)  # ni les occupations de la guerre d'avant
            db.commit()
            score_rp.synchroniser(db, ancienne_civilisation)
            score_rp.synchroniser(db, db_ville.civilisation_id)
        crud_historique.enregistrer(db, user, "ville", villeID, avant, db_ville)
        return get_ville_by_id(db=db, ID=villeID)
    return {"error": 404, "text": "La ville n'a pas été trouvée"}
