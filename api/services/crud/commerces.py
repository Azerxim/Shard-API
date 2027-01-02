"""Commerces, leurs membres et leurs magasins."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, crud_historique
from .lectures import get_dimension_by_id, get_ville_by_id
from .droits import _check_member_rights
from .utilisateurs import get_user_by_id
from .membres import _add_member, _get_member, _remove_member, _transfer_founder, _update_member, members_table


def _commerce_fondateur(db: Session, db_members):
    # Informations publiques du fondateur (jamais le mot de passe haché)
    db_founder = next((member for member in db_members if member.role == "Fondateur"), None)
    user = get_user_by_id(db=db, user_id=db_founder.user_id) if db_founder else None
    if not user:
        return None
    return {"id": user.id, "username": user.username, "full_name": user.full_name, "image_url": user.image_url}


def _commerce_gestionnaires(db: Session, db_commerce: models.Commerces):
    # Membres dont le rôle compte pour gérer le commerce : les siens, plus ceux de son commerce dirigeant s'il est
    # dirigé (un seul niveau : un commerce dirigeant n'est jamais lui-même dirigé)
    db_members = list(get_members_of_commerce(db, db_commerce.id))
    if db_commerce.is_commerce_dirigeant is False and db_commerce.dirigeant_commerce_id and db_commerce.dirigeant_commerce_id != db_commerce.id:
        db_members += get_members_of_commerce(db, db_commerce.dirigeant_commerce_id)
    return db_members


def _check_commerce_rights(db: Session, user: schemas.Users, db_commerce: models.Commerces):
    # Comme les religions : Fondateur ou Admin du commerce, ou administrateur du site ;
    # pour un commerce dirigé, le Fondateur et les Admins du commerce dirigeant ont les mêmes droits
    _check_member_rights(user, _commerce_gestionnaires(db, db_commerce))


def get_members_of_commerce(db: Session, commerceID: int, skip: int = 0, limit: int = 1000):
    statement = select(models.CommerceMembers).where(models.CommerceMembers.commerce_id == commerceID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_member_of_commerce(db: Session, commerceID: int, userID: int):
    return _get_member(db, models.CommerceMembers, "commerce_id", commerceID, userID)


def _get_commerce_for_members(db: Session, user: schemas.Users, commerceID: int):
    db_commerce = get_commerce_by_id(db, commerceID)
    if not db_commerce:
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    _check_commerce_rights(db, user, db_commerce)
    return db_commerce


def add_member_to_commerce(db: Session, user: schemas.Users, commerceID: int, new_member_id: int, role: str):
    _get_commerce_for_members(db, user, commerceID)
    return _add_member(db, models.CommerceMembers, "commerce_id", commerceID, new_member_id, role)


def remove_member_from_commerce(db: Session, user: schemas.Users, commerceID: int, member_id: int):
    _get_commerce_for_members(db, user, commerceID)
    return _remove_member(db, models.CommerceMembers, "commerce_id", commerceID, member_id)


def update_member_of_commerce(db: Session, user: schemas.Users, commerceID: int, member_id: int, member: schemas.CommerceMemberUpdate):
    _get_commerce_for_members(db, user, commerceID)
    return _update_member(db, models.CommerceMembers, "commerce_id", commerceID, member_id, member.role)


def transfer_founder_of_commerce(db: Session, user: schemas.Users, commerceID: int, new_founder_id: int, former_role: str = "Admin"):
    if not get_commerce_by_id(db, commerceID):
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    return _transfer_founder(db, user, models.CommerceMembers, "commerce_id", commerceID, new_founder_id, former_role, "le commerce")


def get_commerces(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Commerces).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_commerce_by_id(db: Session, ID: int):
    statement = select(models.Commerces).where(models.Commerces.id == ID)
    results = db.exec(statement)
    return results.first()


def get_commerces_by_member_id(db: Session, userID: int, skip: int = 0, limit: int = 100):
    statement = (
        select(models.Commerces)
        .join(models.CommerceMembers, models.CommerceMembers.commerce_id == models.Commerces.id)
        .where(models.CommerceMembers.user_id == userID)
        .offset(skip).limit(limit)
    )
    results = db.exec(statement)
    return results.all()


def get_magasins(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.CommerceMagasins).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_magasin_by_id(db: Session, ID: int):
    statement = select(models.CommerceMagasins).where(models.CommerceMagasins.id == ID)
    results = db.exec(statement)
    return results.first()


def get_magasins_by_commerce_id(db: Session, commerceID: int, skip: int = 0, limit: int = 1000):
    # Le siège en premier
    statement = (
        select(models.CommerceMagasins)
        .where(models.CommerceMagasins.commerce_id == commerceID)
        .order_by(models.CommerceMagasins.is_siege.desc(), models.CommerceMagasins.title)
        .offset(skip).limit(limit)
    )
    results = db.exec(statement)
    return results.all()


def get_magasins_by_ville_id(db: Session, villeID: int, skip: int = 0, limit: int = 100):
    statement = select(models.CommerceMagasins).where(models.CommerceMagasins.ville_id == villeID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_all_of_commerce_by_id(db: Session, ID: int):
    db_commerce = get_commerce_by_id(db, ID)
    if not db_commerce:
        return None
    db_members = get_members_of_commerce(db, db_commerce.id)
    return {
        'commerce': db_commerce,
        'fondateur': _commerce_fondateur(db, db_members),
        'members': members_table(db, db_members),
        'magasins': get_magasins_by_commerce_id(db, db_commerce.id),
    }


def get_diriges_of_commerce(db: Session, commerceID: int, skip: int = 0, limit: int = 1000):
    statement = select(models.Commerces).where(models.Commerces.dirigeant_commerce_id == commerceID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_commerce_links(db: Session, db_commerce: models.Commerces):
    # Commerce dirigeant (résumé) et commerces dirigés (avec fondateur, membres et magasins)
    dirigeant = get_commerce_by_id(db, db_commerce.dirigeant_commerce_id) if db_commerce.dirigeant_commerce_id else None
    return {
        # members : le Fondateur et les Admins du dirigeant gèrent aussi ce commerce (voir _check_commerce_rights)
        'dirigeant': {"id": dirigeant.id, "title": dirigeant.title, "is_public": dirigeant.is_public, "members": members_table(db, get_members_of_commerce(db, dirigeant.id))} if dirigeant else None,
        'diriges': [get_all_of_commerce_by_id(db, dirige.id) for dirige in get_diriges_of_commerce(db, db_commerce.id) if dirige.id != db_commerce.id],
    }


def _apply_commerce_dirigeant(db: Session, user: schemas.Users, db_commerce: models.Commerces, is_dirigeant: bool, dirigeant_id: int | None):
    # Un commerce dirigeant n'a pas de dirigeant. Un commerce dirigé est rattaché à un commerce dirigeant
    # existant (pas de chaîne), autre que lui-même, sur lequel l'utilisateur a des droits.
    if is_dirigeant:
        db_commerce.is_commerce_dirigeant = True
        db_commerce.dirigeant_commerce_id = 0
        return

    if db_commerce.id and get_diriges_of_commerce(db, db_commerce.id, limit=1):
        raise HTTPException(status_code=400, detail="Ce commerce dirige d'autres commerces : il ne peut pas être rattaché à un commerce dirigeant")
    if dirigeant_id:
        if db_commerce.id and dirigeant_id == db_commerce.id:
            raise HTTPException(status_code=400, detail="Un commerce ne peut pas se diriger lui-même")
        db_dirigeant = get_commerce_by_id(db, dirigeant_id)
        if not db_dirigeant:
            raise HTTPException(status_code=404, detail="Le commerce dirigeant n'existe pas")
        if db_dirigeant.is_commerce_dirigeant is False:
            raise HTTPException(status_code=400, detail="Le commerce choisi n'est pas un commerce dirigeant")
        dirigeant_members = get_members_of_commerce(db, db_dirigeant.id)
        if not (user.is_admin or any(member.user_id == user.id and member.role in ("Fondateur", "Admin") for member in dirigeant_members)):
            raise HTTPException(status_code=403, detail="Rattacher un commerce demande les droits sur le commerce dirigeant")

    db_commerce.is_commerce_dirigeant = False
    db_commerce.dirigeant_commerce_id = dirigeant_id or 0


def create_commerce(db: Session, user: schemas.Users, v_commerce: schemas.CommerceCreate):
    if user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")

    db_commerce = models.Commerces(
        title = v_commerce.title,
        description = v_commerce.description,
        date_founded = v_commerce.date_founded,
        is_public = v_commerce.is_public if v_commerce.is_public is not None else True,
        created_at = dt.datetime.today()
    )
    _apply_commerce_dirigeant(db, user, db_commerce, v_commerce.is_commerce_dirigeant is not False, v_commerce.dirigeant_commerce_id)
    db.add(db_commerce)
    db.commit()
    db.refresh(db_commerce)

    # Le créateur devient Fondateur du commerce
    db.add(models.CommerceMembers(
        user_id=user.id,
        commerce_id=db_commerce.id,
        role="Fondateur",
        joined_at=dt.datetime.today()
    ))
    db.commit()
    db.refresh(db_commerce)
    return db_commerce


def update_commerce(db: Session, user: schemas.Users, commerceID: int, v_commerce: schemas.CommerceUpdate):
    db_commerce = get_commerce_by_id(db, commerceID)
    if not db_commerce:
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    _check_commerce_rights(db, user, db_commerce)
    avant = crud_historique.instantane_fiche("commerce", db_commerce)

    data = v_commerce.model_dump(exclude_unset=True)
    is_dirigeant = data.pop("is_commerce_dirigeant", None)
    dirigeant_id = data.pop("dirigeant_commerce_id", None)
    if data.get("title") is None:
        data.pop("title", None)
    for key, value in data.items():
        setattr(db_commerce, key, value)

    # Lien dirigeant : revalidé seulement s'il change (le formulaire renvoie aussi les valeurs actuelles)
    if is_dirigeant is not None or dirigeant_id is not None:
        current_is = db_commerce.is_commerce_dirigeant is not False
        current_id = db_commerce.dirigeant_commerce_id or 0
        new_is = current_is if is_dirigeant is None else is_dirigeant
        new_id = current_id if dirigeant_id is None else (dirigeant_id or 0)
        if new_is != current_is or (not new_is and new_id != current_id):
            _apply_commerce_dirigeant(db, user, db_commerce, new_is, new_id)

    db.add(db_commerce)
    db.commit()
    db.refresh(db_commerce)
    crud_historique.enregistrer(db, user, "commerce", commerceID, avant, db_commerce)
    return db_commerce


def delete_commerce(db: Session, user: schemas.Users, commerceID: int):
    db_commerce = get_commerce_by_id(db, commerceID)
    if not db_commerce:
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    # Fondateur ou Admin du commerce (ou de son commerce dirigeant), ou administrateur du site
    _check_commerce_rights(db, user, db_commerce)

    # Les commerces dirigés redeviennent indépendants
    for db_dirige in get_diriges_of_commerce(db, commerceID):
        db_dirige.is_commerce_dirigeant = True
        db_dirige.dirigeant_commerce_id = 0
        db.add(db_dirige)
    from .. import crud_catalogue  # import local : crud_catalogue importe crud
    for db_magasin in get_magasins_by_commerce_id(db, commerceID):
        crud_catalogue.supprimer_articles_magasin(db, db_magasin.id)
        db.delete(db_magasin)
    crud_nettoyage.supprimer_liens_livres(db, "commerce", commerceID)
    crud_nettoyage.supprimer_historique(db, "commerce", commerceID)
    crud_nettoyage.detacher_sources_commerce(db, commerceID)
    crud_nettoyage.supprimer_abonnements(db, "commerce", commerceID)
    for vente in db.exec(select(models.CommerceVentes).where(models.CommerceVentes.commerce_id == commerceID)).all():
        db.delete(vente)
    for db_member in get_members_of_commerce(db, commerceID):
        db.delete(db_member)
    db.delete(db_commerce)
    db.commit()
    return True


def _check_magasin_references(db: Session, dimension_id: int | None, ville_id: int | None):
    if dimension_id is not None and not get_dimension_by_id(db, dimension_id):
        raise HTTPException(status_code=404, detail="La dimension n'existe pas")
    if ville_id is not None and not get_ville_by_id(db, ville_id):
        raise HTTPException(status_code=404, detail="La ville n'existe pas")


def _keep_single_siege(db: Session, db_magasin: models.CommerceMagasins):
    # Un seul siège par commerce : le magasin désigné remplace l'ancien siège
    if not db_magasin.is_siege:
        return
    for other in get_magasins_by_commerce_id(db, db_magasin.commerce_id):
        if other.id != db_magasin.id and other.is_siege:
            other.is_siege = False
            db.add(other)
    db.commit()


def create_magasin(db: Session, user: schemas.Users, v_magasin: schemas.MagasinCreate):
    db_commerce = get_commerce_by_id(db, v_magasin.commerce_id)
    if not db_commerce:
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    _check_commerce_rights(db, user, db_commerce)
    _check_magasin_references(db, v_magasin.dimension_id, v_magasin.ville_id)

    db_magasin = models.CommerceMagasins(
        commerce_id = v_magasin.commerce_id,
        title = v_magasin.title,
        description = v_magasin.description,
        founded_date = v_magasin.founded_date,
        dimension_id = v_magasin.dimension_id,
        x = v_magasin.x,
        z = v_magasin.z,
        is_siege = bool(v_magasin.is_siege),
        is_public = v_magasin.is_public if v_magasin.is_public is not None else True,
        ville_id = v_magasin.ville_id,
        created_at = dt.datetime.today()
    )
    db.add(db_magasin)
    db.commit()
    db.refresh(db_magasin)
    _keep_single_siege(db, db_magasin)
    if db_magasin.is_public:
        from .. import abonnements  # import local : les abonnements importent crud
        abonnements.prevenir(db, [("commerce", db_commerce.id)], f"Nouveau magasin : {db_magasin.title}", None,
                             f"/commerce/{db_commerce.id}#magasin-{db_magasin.id}", sauf=user.id)
    return get_magasin_by_id(db, db_magasin.id)


def update_magasin(db: Session, user: schemas.Users, magasinID: int, v_magasin: schemas.MagasinUpdate):
    db_magasin = get_magasin_by_id(db, magasinID)
    if not db_magasin:
        raise HTTPException(status_code=404, detail="Le magasin n'existe pas")
    _check_commerce_rights(db, user, get_commerce_by_id(db, db_magasin.commerce_id))

    # Seuls les champs envoyés sont modifiés (null permet d'effacer une ville ou une description)
    data = v_magasin.model_dump(exclude_unset=True)
    if data.get("title") is None:
        data.pop("title", None)
    _check_magasin_references(db, data.get("dimension_id"), data.get("ville_id"))
    for key, value in data.items():
        setattr(db_magasin, key, value)

    db.add(db_magasin)
    db.commit()
    db.refresh(db_magasin)
    _keep_single_siege(db, db_magasin)
    return get_magasin_by_id(db, magasinID)


def delete_magasin(db: Session, user: schemas.Users, magasinID: int):
    db_magasin = get_magasin_by_id(db, magasinID)
    if not db_magasin:
        raise HTTPException(status_code=404, detail="Le magasin n'existe pas")
    _check_commerce_rights(db, user, get_commerce_by_id(db, db_magasin.commerce_id))

    from .. import crud_catalogue  # import local : crud_catalogue importe crud
    crud_catalogue.supprimer_articles_magasin(db, db_magasin.id)
    db.delete(db_magasin)
    db.commit()
    return True
