"""Connexion : jetons, sessions et utilisateur courant des routes."""
import datetime as dt
import json
import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlmodel import Session, select
from topazdevsdk import colors

from ...db import models, schemas
from ...db.database import get_db
from .mots_de_passe import hash_password
from .utilisateurs import get_user_by_username


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/users/token")


# auto_error=False : l'absence d'en-tête Authorization ne fait pas échouer la requête
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="/api/users/token", auto_error=False)


async def secu_get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: Session = Depends(get_db)):
    user = secu_decode_token(db, token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


COMPTE_INACTIF = "Votre compte n'est pas actif : vous pouvez consulter le site, mais pas ajouter, modifier ou supprimer. Un modérateur RP ou un administrateur doit l'activer."


def exiger_compte_actif(user):
    if user.is_disabled:
        raise HTTPException(status_code=403, detail=COMPTE_INACTIF)


async def secu_get_current_active_user(request: Request, current_user: Annotated[schemas.Users, Depends(secu_get_current_user)]):
    """Utilisateur connecté. Un compte désactivé peut lire (GET), jamais écrire ; une route GET qui engage une
    modification appelle elle-même exiger_compte_actif."""
    if request.method not in ("GET", "HEAD"):
        exiger_compte_actif(current_user)
    return current_user


async def secu_get_current_active_admin(current_user: Annotated[schemas.Users, Depends(secu_get_current_user)]):
    exiger_compte_actif(current_user)
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    return current_user


async def secu_get_current_user_optional(token: Annotated[str | None, Depends(oauth2_scheme_optional)], db: Session = Depends(get_db)):
    """Utilisateur connecté, ou None : pour une route publique dont la réponse dépend du demandeur."""
    if not token:
        return None
    user = secu_decode_token(db, token)
    if user is None or user.is_disabled:
        return None
    return user


def viewer_sees_private(viewer, user_id: int) -> bool:
    """Le demandeur a-t-il droit aux champs privés (e-mail) de ce profil : lui-même ou un administrateur."""
    if viewer is None:
        return False
    return viewer.id == user_id or bool(viewer.is_admin)


def secu_decode_token(db: Session, token: str):
    now = dt.datetime.now()
    statement = select(models.ActiveSession).where(
        models.ActiveSession.access_token == token
    ).where(models.ActiveSession.expiry_time > now)
    session = db.exec(statement).first()
    if not session:
        return None
    return get_user_by_username(db, session.username)


def create_active_session(db: Session, username: str, expiry_hours: int = 24):
    """Crée une session active pour l'utilisateur, supprime les anciennes sessions"""
    # Supprimer les sessions précédentes de cet utilisateur
    old_sessions = db.exec(
        select(models.ActiveSession).where(models.ActiveSession.username == username)
    ).all()
    for s in old_sessions:
        db.delete(s)
    db.commit()

    token = secrets.token_hex(32)
    session = models.ActiveSession(
        username=username,
        access_token=token,
        expiry_time=dt.datetime.now() + dt.timedelta(hours=expiry_hours)
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def loadsecurity(db: Session, json):
    # Gestion du password vide
    if json['password']=="":
        print(f"{colors.BColors.RED}ERROR{colors.BColors.END}:    Security load error, password null")
        return {"fonction": "loadsecurity", "erreur": 'Le mot de passe ne peut pas être vide'}
    try:
        user = get_user_by_username(db, json['username'])     
        user_dict = models.Users(
            username = json['username'],
            full_name = json['full_name'],
            email = json.get('email', json['username'] + '@admin.local'),
            hashed_password = hash_password(json['password']),
            is_admin = True,
            is_disabled = False,
            is_visible = False
        )
        if not user:
            db.add(user_dict)
            db.commit()
            db.refresh(user_dict)
            print(f"{colors.BColors.GREEN}INFO{colors.BColors.END}:     Utilisateur de sécurité créé")
            return {"result": 'Utilisateur de sécurité créé'}
        else:
            statement = select(models.Users).where(models.Users.username == user_dict.username)
            result = db.exec(statement).one()
            result.username = user_dict.username
            result.full_name = user_dict.full_name
            result.email = user_dict.email
            result.hashed_password = user_dict.hashed_password
            result.is_admin = True
            result.is_disabled = False
            result.is_visible = False
            db.add(result)
            db.commit()
            db.refresh(result)
            
            print(f"{colors.BColors.GREEN}INFO{colors.BColors.END}:     Utilisateur de sécurité modifié")
            return {"result": 'Utilisateur de sécurité modifié'}
    except:
        print(f"{colors.BColors.RED}ERROR{colors.BColors.END}:    Erreur lors du chargement de la sécurité")
        return {"fonction": "loadsecurity", "erreur": 'Erreur lors du chargement de la sécurité'}
