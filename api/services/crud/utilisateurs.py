"""Comptes des utilisateurs."""
from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage
from .mots_de_passe import check_password, hash_password


def check_user_from_name(db: Session, username, password):
    statement = select(models.Users).where(models.Users.username == username)
    results = db.exec(statement)
    result = results.first()
    if result is not None:
        user = build_user_read(result, include_email=True)
        if check_password(db, result, password):
            return True, user
        return False, user
    return False, None


def check_user_from_email(db: Session, email, password):
    statement = select(models.Users).where(models.Users.email == email)
    results = db.exec(statement)
    result = results.first()
    if result is not None:
        user = build_user_read(result, include_email=True)
        if check_password(db, result, password):
            return True, user
        return False, user
    return False, None


def check_user_all(db: Session, username, email, password):
    statement = select(models.Users).where(models.Users.username == username).where(models.Users.email == email)
    results = db.exec(statement)
    result = results.first()
    if result is not None:
        user = build_user_read(result, include_email=True)
        if check_password(db, result, password):
            return True, user
        return False, user
    return False, None


def get_user_by_username(db: Session, username: str):
    statement = select(models.Users).where(models.Users.username == username)
    results = db.exec(statement)
    return results.first()


def get_user_by_email(db: Session, email: str):
    statement = select(models.Users).where(models.Users.email == email)
    results = db.exec(statement)
    return results.first()


def get_user_by_id(db: Session, user_id: int):
    statement = select(models.Users).where(models.Users.id == user_id)
    results = db.exec(statement)
    return results.first()


def get_users(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Users).where(models.Users.is_disabled == False).where(models.Users.is_visible == True).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_moderateurs_publics(db: Session):
    # Liste publique de l'équipe de modération (routes/users.py, /users/moderateurs) : modérateurs RP d'abord, puis
    # administrateurs, chacun par nom ; un administrateur aussi modérateur RP n'apparaît qu'une fois. Profils masqués
    # exclus (choix du joueur ; écarte aussi le compte technique d'administration)
    statement = select(models.Users).where(
        models.Users.is_disabled == False, models.Users.is_visible != False,  # noqa: E712
        (models.Users.is_moderateur == True) | (models.Users.is_admin == True),  # noqa: E712
    )
    users = sorted(db.exec(statement).all(), key=lambda u: (0 if u.is_moderateur else 1, (u.full_name or u.username or "").lower()))
    return [
        {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "image_url": user.image_url,
            "is_moderateur": bool(user.is_moderateur),
            "is_admin": bool(user.is_admin),
        }
        for user in users
    ]


def build_user_read(user: models.Users, include_email: bool = False):
    """Profil renvoyé par l'API. L'e-mail n'est joint que pour le propriétaire du compte
    ou un administrateur (include_email=True) : il ne sort jamais d'un profil public."""
    return schemas.UserRead(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        email=user.email if include_email else None,
        image_url=user.image_url,
        arrival=user.arrival,
        is_disabled=user.is_disabled,
        is_admin=user.is_admin,
        is_moderateur=user.is_moderateur,
        is_visible=user.is_visible,
        created_at=user.created_at
    )


def create_user(db: Session, user):
    db_user = models.Users(
        username=user.username,
        full_name=(user.full_name or "").strip() or user.username,
        email=user.email,
        hashed_password=hash_password(user.password),
        is_admin=False,
        is_disabled=True,  # activé ensuite par un modérateur RP ou un administrateur (definir_activation)
        is_visible=True
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    from .. import crud_notifications  # import local : crud_notifications importe crud
    crud_notifications.annoncer_inscription(db, db_user)
    db.refresh(db_user)
    return build_user_read(db_user, include_email=True)


def update_user(db: Session, user_id: int, user_update: schemas.UserUpdate):
    user = get_user_by_id(db, user_id)
    if not user:
        return None
    if user_update.username is not None:
        user.username = user_update.username
    if user_update.full_name is not None:
        user.full_name = user_update.full_name
    if user_update.email is not None:
        user.email = user_update.email
    if user_update.password is not None:
        user.hashed_password = hash_password(user_update.password)
    if user_update.is_disabled is not None:
        user.is_disabled = user_update.is_disabled
    if user_update.is_visible is not None:
        user.is_visible = user_update.is_visible
    if user_update.image_url is not None:
        user.image_url = user_update.image_url
    # Rôles : la route n'accepte ces champs que d'un administrateur
    if user_update.is_admin is not None:
        user.is_admin = user_update.is_admin
    if user_update.is_moderateur is not None:
        user.is_moderateur = user_update.is_moderateur
    db.add(user)
    db.commit()
    db.refresh(user)
    # La route n'autorise la mise à jour qu'au propriétaire du compte ou à un administrateur
    return build_user_read(user, include_email=True)


def definir_activation(db: Session, current_user, user_id: int, actif: bool):
    """Active ou désactive un compte : modérateurs RP et administrateurs. Jamais le sien ; celui d'un administrateur
    seulement par un administrateur."""
    if current_user.is_disabled or not (current_user.is_admin or current_user.is_moderateur):
        raise HTTPException(status_code=403, detail="Seul un modérateur RP ou un administrateur peut activer ou désactiver un compte")
    user = get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Cet utilisateur n'existe pas")
    if user.id == current_user.id:
        raise HTTPException(status_code=403, detail="Vous ne pouvez pas activer ou désactiver votre propre compte")
    if user.is_admin and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Seul un administrateur peut activer ou désactiver le compte d'un administrateur")
    change = user.is_disabled == actif
    user.is_disabled = not actif
    db.add(user)
    db.commit()
    if actif and change:
        from .. import crud_notifications  # import local : crud_notifications importe crud
        crud_notifications.clore_inscription(db, user.id)
        crud_notifications.annoncer_activation(db, user.id)
    db.refresh(user)
    return build_user_read(user, include_email=bool(current_user.is_admin))


def delete_user(db: Session, user_id: int):
    user = get_user_by_id(db, user_id)
    if not user:
        return {"fonction": "delete_user", "erreur": "L'utilisateur n'existe pas"}
    # Un fondateur doit d'abord transmettre son rôle : sinon civilisation, religion ou commerce resteraient sans fondateur
    fondations = crud_nettoyage.fondations_utilisateur(db, user.id)
    if fondations:
        raise HTTPException(status_code=400, detail=f"Ce compte est encore fondateur de {', '.join(fondations)} : transférez d'abord ce rôle")
    crud_nettoyage.detacher_utilisateur(db, user)
    from .. import crud_fermes  # import local : crud_fermes importe crud
    crud_fermes.supprimer_fermes_utilisateur(db, user.id)
    db.delete(user)
    db.commit()
    from .. import crud_notifications
    crud_notifications.clore_inscription(db, user_id)
    return {"fonction": "delete_user", "resultat": "Utilisateur supprimé"}
