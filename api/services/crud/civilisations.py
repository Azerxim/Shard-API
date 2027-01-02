"""Civilisations et leurs membres."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique
from .lectures import (
    get_civilisation_by_id,
    get_gouvernement_by_id,
    get_members_of_civilisation,
    get_quartiers_by_ville_id,
    get_villes_by_civilisation_id,
)
from .droits import _check_civilisation_rights
from .utilisateurs import get_user_by_id
from .villes import _delete_ville_tree
from .membres import members_table
from .religions import get_religions_by_ville_id
from .cartographie import delete_cartographies_by_types


def get_civilisations(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Civilisations).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_member_of_civilisation(db: Session, civilisationID: int, userID: int):
    statement = select(models.CivilisationMembers).where(
        models.CivilisationMembers.civilisation_id == civilisationID,
        models.CivilisationMembers.user_id == userID
    )
    results = db.exec(statement)
    return results.first()


def get_civilisation_by_title(db: Session, title: str):
    statement = select(models.Civilisations).where(models.Civilisations.title == title)
    results = db.exec(statement)
    return results.first()


def get_dirigees_of_civilisation(db: Session, civilisationID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Civilisations).where(models.Civilisations.dirigeante_civilisation_id == civilisationID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_all_of_civilisation_by_id(db: Session, ID: int):
    statement = select(models.Civilisations).where(models.Civilisations.id == ID)
    results = db.exec(statement)
    civ = results.first()
    if not civ:
        return None
    
    villes = get_villes_by_civilisation_id(db, civ.id)
    gouvernement = get_gouvernement_by_id(db, civ.gouvernement_id) if civ.gouvernement_id else None
    members = get_members_of_civilisation(db=db, civilisationID=civ.id)
    members_table = []
    villes_table = []
    for ville in villes:
        villeReligions = get_religions_by_ville_id(db=db, villeID=ville.id)
        villes_table.append({
            "id": ville.id,
            "title": ville.title,
            "description": ville.description,
            "introduction": ville.introduction,
            "population": ville.population,
            "founded_date": ville.founded_date,
            "dimension_id": ville.dimension_id,
            "x": ville.x,
            "z": ville.z,
            "is_public": ville.is_public,
            "is_capital": ville.is_capital,
            "created_at": ville.created_at,
            "civilisation_id": ville.civilisation_id,
            "religions": villeReligions if villeReligions else []
        })
    for member in members:
        user = get_user_by_id(db=db, user_id=member.user_id)
        members_table.append({
            "user_id": member.user_id,
            "role": member.role,
            "joined_at": member.joined_at,
            "username": user.username if user else None
        })
    civ_all = {
        'civilisation': civ,
        'members': members_table if members_table else [],
        'gouvernement': gouvernement if gouvernement else None,
        'villes': villes_table if villes_table else [],
    }
    return civ_all


def create_civilisation(db: Session, user: schemas.Users, v_civilisation: schemas.CivilisationCreate):
    db_civilisation = models.Civilisations(
        title = v_civilisation.title,
        description = v_civilisation.description,
        date_founded = v_civilisation.date_founded,
        color = (v_civilisation.color or "").strip() or None,
        icon = (v_civilisation.icon or "").strip() or None,
        is_public = v_civilisation.is_public,
        is_civilisation_dirigeante = v_civilisation.is_civilisation_dirigeante,
        dirigeante_civilisation_id = v_civilisation.dirigeante_civilisation_id,
        created_at = dt.datetime.today()
    )
    
    db.add(db_civilisation)
    db.commit()
    db.refresh(db_civilisation)  # Rafraîchir pour obtenir l'ID généré

    db_member = models.CivilisationMembers(
        user_id=user.id,
        civilisation_id=db_civilisation.id,
        role="Fondateur",
        joined_at=dt.datetime.today()
    )

    db.add(db_member)
    db.commit()
    db.refresh(db_member)

    db_gouv = models.Gouvernements(
        civilisation_id=db_civilisation.id,
        title=f"Gouvernement de {v_civilisation.title}",
        description=f"Gouvernement de la civilisation {v_civilisation.title}",
        created_at=dt.datetime.today(),
        type="Primitif",
    )
    db.add(db_gouv)
    db.commit()
    db.refresh(db_gouv)
    db_civilisation.gouvernement_id = db_gouv.id
    db.add(db_civilisation)
    db.commit()

    return get_civilisation_by_id(db=db, ID=db_civilisation.id), db_member, db_gouv


def delete_civilisation(db: Session, user: schemas.Users, civilisationID: int):
    # Vérification de l'existence de la civilisation
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    _check_civilisation_rights(db, user, civilisationID)
    db_members = get_members_of_civilisation(db, civilisationID, limit=10000)
    db_gouvernement = get_gouvernement_by_id(db, db_civilisation.gouvernement_id) if db_civilisation.gouvernement_id else None
    
    try:
        # Villes et quartiers disparaissent avec la civilisation ; alliances, guerres, personnages… sont détachés
        for db_ville in get_villes_by_civilisation_id(db, civilisationID, limit=10000):
            _delete_ville_tree(db, db_ville)
        crud_nettoyage.detacher_civilisation(db, civilisationID, db_civilisation.title)
        delete_cartographies_by_types(db, "civilisation", civilisationID)
        db.delete(db_civilisation)
        for member in db_members:
            db.delete(member)
        if db_gouvernement:
            db.delete(db_gouvernement)
        db.commit()
        return {"fonction": "delete_civilisation", "resultat": "Civilisation supprimée"}
    except Exception as e:
        print(f"Erreur lors de la suppression de la civilisation {civilisationID}: {e}")
        return {"fonction": "delete_civilisation", "erreur": "Une erreur est survenue lors de la suppression de la civilisation", "details": str(e)}


    # script = ''
    # try:
    #     script += f'; DELETE FROM `Cartographie` WHERE `type` = "quartier" AND `type_id` IN (SELECT `id` FROM `Quartiers` WHERE `ville_id` IN (SELECT `id` FROM `Villes` WHERE `civilisation_id` = "{civilisationID}"))'
    #     script += f'; DELETE FROM `Cartographie` WHERE `type` = "ville" AND `type_id` IN (SELECT `id` FROM `Villes` WHERE `civilisation_id` = "{civilisationID}")'
    #     script += f'; DELETE FROM `Cartographie` WHERE `type` = "civilisation" AND `type_id` = "{civilisationID}"'
    #     script += f'; DELETE FROM `Gouvernements` WHERE `civilisation_id` = "{civilisationID}"'
    #     script += f'; DELETE FROM `Quartiers` WHERE `ville_id` IN (SELECT `id` FROM `Villes` WHERE `civilisation_id` = "{civilisationID}")'
    #     script += f'; DELETE FROM `Villes` WHERE `civilisation_id` = "{civilisationID}"'
    #     script += f'; DELETE FROM `CivilisationMembers` WHERE `civilisation_id` = "{civilisationID}"'
    #     script += f'; DELETE FROM `Civilisations` WHERE `id` = "{civilisationID}"'
    #     db.execute(script)
    #     db.commit()
    #     return True
    # except Exception as e:
    #     print(f"Erreur lors de la suppression de la civilisation {civilisationID}: {e}")
    # return False
def update_civilisation(db: Session, user: schemas.Users, civilisationID: int, v_civilisation: schemas.Civilisation):
    # Vérification de l'existence de la civilisation
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")

    # print(f"Updating civilisation {civilisationID} with values: {v_civilisation}")

    _check_civilisation_rights(db, user, civilisationID)
    avant = crud_historique.instantane_fiche("civilisation", db_civilisation)

    if db_civilisation:
        # Mise à jour des informations
        if v_civilisation.title is not None:
            db_civilisation.title = v_civilisation.title
        if v_civilisation.description is not None:
            db_civilisation.description = v_civilisation.description
        if v_civilisation.date_founded is not None:
            db_civilisation.date_founded = v_civilisation.date_founded
        # Inactive : la civilisation reste privée, sa visibilité ne change qu'à la réactivation (modération)
        if v_civilisation.is_public is not None and not db_civilisation.is_inactive:
            db_civilisation.is_public = v_civilisation.is_public
        if v_civilisation.gouvernement_id is not None:
            db_civilisation.gouvernement_id = v_civilisation.gouvernement_id
        # Chaîne vide : couleur ou icône retirée (retour aux valeurs par défaut)
        if v_civilisation.color is not None:
            db_civilisation.color = v_civilisation.color.strip() or None
        if v_civilisation.icon is not None:
            db_civilisation.icon = v_civilisation.icon.strip() or None
        if v_civilisation.is_civilisation_dirigeante is not None:
            db_civilisation.is_civilisation_dirigeante = v_civilisation.is_civilisation_dirigeante
            if v_civilisation.is_civilisation_dirigeante:
                db_civilisation.dirigeante_civilisation_id = 0
        if v_civilisation.dirigeante_civilisation_id is not None:
            db_civilisation.dirigeante_civilisation_id = v_civilisation.dirigeante_civilisation_id
        db.add(db_civilisation)
        db.commit()
        db.refresh(db_civilisation)
        crud_historique.enregistrer(db, user, "civilisation", civilisationID, avant, db_civilisation)
        return get_civilisation_by_id(db=db, ID=civilisationID)
    return {"error": 404, "text": "La civilisation n'a pas été trouvée"}


def _elements_de_civilisation(db: Session, civilisationID: int):
    # La civilisation, ses villes et leurs quartiers : tout ce que l'inactivité rend privé
    villes = get_villes_by_civilisation_id(db, civilisationID, limit=10000)
    quartiers = [quartier for ville in villes for quartier in get_quartiers_by_ville_id(db, ville.id, limit=10000)]
    return villes + quartiers


def set_civilisation_inactive(db: Session, user: schemas.Users, civilisationID: int, inactive: bool):
    # Modérateurs RP et administrateurs seulement. Inactive : plus rien de la civilisation n'est public (fiche, villes,
    # quartiers, carte, listes) ; ses membres la voient toujours. Réactivée : chacun retrouve sa visibilité d'avant.
    if not (user and not user.is_disabled and (user.is_admin or user.is_moderateur)):
        raise HTTPException(status_code=403, detail="Seul un modérateur RP ou un administrateur peut rendre une civilisation inactive")
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    if bool(db_civilisation.is_inactive) == inactive:
        return db_civilisation

    for element in [db_civilisation, *_elements_de_civilisation(db, civilisationID)]:
        if inactive:
            element.is_public_avant_inactivite = element.is_public
            element.is_public = False
        else:
            if element.is_public_avant_inactivite is not None:
                element.is_public = element.is_public_avant_inactivite
            element.is_public_avant_inactivite = None
        db.add(element)
    db_civilisation.is_inactive = inactive
    db_civilisation.inactive_at = dt.datetime.now() if inactive else None
    db_civilisation.inactive_by = user.id if inactive else None
    db.commit()
    db.refresh(db_civilisation)

    from .. import crud_notifications  # import local : crud_notifications importe crud
    if inactive:
        crud_notifications.notifier(
            db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "decision",
            f"{db_civilisation.title} est inactive",
            "La modération l'a rendue inactive : elle, ses villes et ses quartiers ne sont plus visibles du public. Contactez un modérateur RP (liste dans Aides, onglet Modérateurs RP) pour la réactiver.",
            f"/civilisation/{civilisationID}", sauf=user.id)
    else:
        crud_notifications.notifier(
            db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "decision",
            f"{db_civilisation.title} est de nouveau active",
            "La modération l'a réactivée : elle, ses villes et ses quartiers retrouvent leur visibilité.",
            f"/civilisation/{civilisationID}", sauf=user.id)
    return db_civilisation


def add_member_to_civilisation(db: Session, user: schemas.Users, civilisationID: int, new_member_id: int, role: str):
    # Vérification de l'existence de la civilisation
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        return {"fonction": "add_member_to_civilisation", "erreur": "La civilisation n'existe pas"}
    _check_civilisation_rights(db, user, civilisationID)
    
    # Le rôle de Fondateur ne s'obtient que par transfert
    if role == "Fondateur":
        raise HTTPException(status_code=400, detail="Utiliser le transfert pour changer de fondateur")
    if get_member_of_civilisation(db, civilisationID, new_member_id):
        raise HTTPException(status_code=400, detail="Cet utilisateur est déjà membre de la civilisation")

    try:
        db_member = models.CivilisationMembers(
            user_id=new_member_id,
            civilisation_id=civilisationID,
            role=role,
            joined_at=dt.datetime.today()
        )
        db.add(db_member)
        db.commit()
        db.refresh(db_member)
        return {"fonction": "add_member_to_civilisation", "resultat": "Membre ajouté", "member": db_member}
    except Exception as e:
        print(f"Erreur lors de l'ajout du membre {new_member_id} à la civilisation {civilisationID}: {e}")
        return {"fonction": "add_member_to_civilisation", "erreur": "Une erreur est survenue lors de l'ajout du membre à la civilisation", "details": str(e)}


def remove_member_from_civilisation(db: Session, user: schemas.Users, civilisationID: int, member_id: int):
    # Vérification de l'existence de la civilisation
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        return {"fonction": "remove_member_from_civilisation", "erreur": "La civilisation n'existe pas"}
    _check_civilisation_rights(db, user, civilisationID)
    
    # Le fondateur ne peut pas être retiré : transférer d'abord la civilisation
    target = get_member_of_civilisation(db, civilisationID, member_id)
    if target and target.role == "Fondateur":
        raise HTTPException(status_code=400, detail="Le fondateur ne peut pas être retiré : transférer d'abord la civilisation")

    try:
        member = db.exec(
            select(models.CivilisationMembers).where(
                models.CivilisationMembers.civilisation_id == civilisationID,
                models.CivilisationMembers.user_id == member_id
            )
        ).first()
        if member:
            db.delete(member)
            db.commit()
            return {"fonction": "remove_member_from_civilisation", "resultat": "Membre retiré"}
        else:
            return {"fonction": "remove_member_from_civilisation", "erreur": "Le membre n'est pas dans la civilisation"}
    except Exception as e:
        print(f"Erreur lors du retrait du membre {member_id} de la civilisation {civilisationID}: {e}")
        return {"fonction": "remove_member_from_civilisation", "erreur": "Une erreur est survenue lors du retrait du membre de la civilisation", "details": str(e)}


def update_member_of_civilisation(db: Session, user: schemas.Users, civilisationID: int, member_id: int, member: schemas.CivilisationMemberUpdate):
    # Vérification de l'existence de la civilisation
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        return {"fonction": "update_member_of_civilisation", "erreur": "La civilisation n'existe pas"}
    _check_civilisation_rights(db, user, civilisationID)
    
    # Le rôle de Fondateur ne se modifie que par transfert
    target = get_member_of_civilisation(db, civilisationID, member_id)
    if (target and target.role == "Fondateur") or member.role == "Fondateur":
        raise HTTPException(status_code=400, detail="Utiliser le transfert pour changer de fondateur")

    try:
        db_member = db.exec(
            select(models.CivilisationMembers).where(
                models.CivilisationMembers.civilisation_id == civilisationID,
                models.CivilisationMembers.user_id == member_id
            )
        ).first()

        if db_member:
            # Mise à jour des informations
            if member.role is not None:
                db_member.role = member.role
            db.add(db_member)
            db.commit()
            db.refresh(db_member)
            return {"fonction": "update_member_of_civilisation", "resultat": "Membre mis à jour", "member": db_member}
        return {"fonction": "update_member_of_civilisation", "erreur": "Le membre n'est pas dans la civilisation"}
    except Exception as e:
        print(f"Erreur lors de la mise à jour du membre {member_id} de la civilisation {civilisationID}: {e}")
        return {"fonction": "update_member_of_civilisation", "erreur": "Une erreur est survenue lors de la mise à jour du membre de la civilisation", "details": str(e)}


def transfer_founder_of_civilisation(db: Session, user: schemas.Users, civilisationID: int, new_founder_id: int, former_role: str = "Admin"):
    db_civilisation = get_civilisation_by_id(db, civilisationID)
    if not db_civilisation:
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")

    db_members = get_members_of_civilisation(db, civilisationID, limit=10000)
    db_founder = next((member for member in db_members if member.role == "Fondateur"), None)

    # Seul le fondateur actuel ou un administrateur du site peut transférer
    if not user.is_admin and (db_founder is None or db_founder.user_id != user.id):
        raise HTTPException(status_code=403, detail="Seul le fondateur ou un administrateur peut transférer la civilisation")

    if former_role not in ("Admin", "Membre"):
        raise HTTPException(status_code=400, detail="Le rôle de l'ancien fondateur doit être \"Admin\" ou \"Membre\"")
    if not get_user_by_id(db=db, user_id=new_founder_id):
        raise HTTPException(status_code=404, detail="L'utilisateur n'existe pas")
    if db_founder and db_founder.user_id == new_founder_id:
        raise HTTPException(status_code=400, detail="Cet utilisateur est déjà le fondateur de la civilisation")

    # L'ancien fondateur reste membre avec le rôle choisi
    if db_founder:
        db_founder.role = former_role
        db.add(db_founder)

    # Le nouveau fondateur est ajouté à la civilisation s'il n'en est pas encore membre
    db_new_founder = get_member_of_civilisation(db, civilisationID, new_founder_id)
    if db_new_founder:
        db_new_founder.role = "Fondateur"
    else:
        db_new_founder = models.CivilisationMembers(
            user_id=new_founder_id,
            civilisation_id=civilisationID,
            role="Fondateur",
            joined_at=dt.datetime.today()
        )
    db.add(db_new_founder)
    db.commit()

    return get_members_of_civilisation(db, civilisationID, limit=10000)
