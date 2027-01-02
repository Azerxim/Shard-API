from typing import List, Annotated
from fastapi import Depends
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse, FileResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.encoders import jsonable_encoder
from sqlmodel import Session

from ..db import schemas, models
from ..integrations import oauth
from ..services import crud
from ..db.database import get_db

# Créer un routeur pour les routes utilisateur
router = APIRouter(prefix="/api/users", tags=["Users"])

# -----------------------------------------------
#region Users
@router.post("/create", response_model=schemas.UserRead)
def create_user(user: schemas.UserLogin, db: Session = Depends(get_db)):
    """Créer un nouvel utilisateur"""
    db_user = crud.get_user_by_username(db, username=user.username)
    if db_user:
        raise HTTPException(status_code=400, detail="Ce nom d'utilisateur est déjà pris, choisissez-en un autre")

    db_user = crud.get_user_by_email(db, email=user.email)
    if db_user:
        raise HTTPException(status_code=400, detail="Un compte existe déjà avec cette adresse email : connectez-vous")
    return crud.create_user(db=db, user=user)

@router.put("/update/{user_id}", response_model=schemas.UserRead)
async def update_current_user(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], user_id: int, user_update: schemas.UserUpdate, db: Session = Depends(get_db)):
    """Mettre à jour un utilisateur (l'utilisateur lui-même ou un admin)"""
    from sqlmodel import select
    
    db_user = crud.get_user_by_id(db, user_id=user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Vérifier que l'utilisateur actuel est soit l'utilisateur lui-même, soit un admin
    if current_user.id != user_id and not current_user.is_admin and not current_user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")

    # Seul un administrateur attribue les rôles administrateur et modérateur RP
    if not current_user.is_admin and (user_update.is_admin is not None or user_update.is_moderateur is not None):
        raise HTTPException(status_code=403, detail="Seul un administrateur peut modifier les rôles")

    # Activation : mêmes règles que PUT /{user_id}/activation (jamais son propre compte)
    if user_update.is_disabled is not None and user_update.is_disabled != db_user.is_disabled:
        crud.definir_activation(db, current_user, user_id, not user_update.is_disabled)

    return crud.update_user(db=db, user_id=user_id, user_update=user_update)

@router.put("/{user_id}/activation", response_model=schemas.UserRead)
def update_activation(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], user_id: int, body: schemas.UserActivation, db: Session = Depends(get_db)):
    """Activer ou désactiver un compte (modérateur RP ou administrateur). Un compte désactivé lit, mais n'écrit plus."""
    return crud.definir_activation(db, current_user, user_id, body.actif)

@router.delete("/delete/{user_id}", tags=["Users"])
async def delete_current_user(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], user_id: int, db: Session = Depends(get_db)):
    """Supprimer un utilisateur (l'utilisateur lui-même ou un admin)"""
    from sqlmodel import select
    
    db_user = crud.get_user_by_id(db, user_id=user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Vérifier que l'utilisateur actuel est soit l'utilisateur lui-même, soit un admin
    if current_user.id != user_id and not current_user.is_admin and not current_user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")
    
    return crud.delete_user(db=db, user_id=user_id)

@router.get("/name/{username}", response_model=schemas.UserRead)
def read_user_by_username(username: str, viewer: Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)], db: Session = Depends(get_db)):
    """Récupérer un utilisateur par nom d'utilisateur (profil public ; e-mail seulement pour lui-même ou un admin)"""
    db_user = crud.get_user_by_username(db, username=username)
    if db_user is None:
        raise HTTPException(status_code=404, detail="Utilisateur non trouvé")
    return crud.build_user_read(db_user, include_email=crud.viewer_sees_private(viewer, db_user.id))

@router.get("/id/{user_id}", response_model=schemas.UserRead)
def read_user_by_id(user_id: int, viewer: Annotated[schemas.Users | None, Depends(crud.secu_get_current_user_optional)], db: Session = Depends(get_db)):
    """Récupérer un utilisateur par ID (profil public ; e-mail seulement pour lui-même ou un admin)"""
    db_user = crud.get_user_by_id(db, user_id=user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="Utilisateur non trouvé")
    return crud.build_user_read(db_user, include_email=crud.viewer_sees_private(viewer, db_user.id))

@router.get("/moderateurs")
def read_moderateurs(db: Session = Depends(get_db)):
    """Modérateurs RP puis administrateurs (mêmes pouvoirs de modération), comptes actifs : liste publique, pour savoir
    à qui s'adresser. Profils visibles seulement ; ni e-mail ni autre donnée privée."""
    return JSONResponse(content=jsonable_encoder(crud.get_moderateurs_publics(db)))

@router.get("/list", response_model=List[schemas.UserRead])
async def get_users_list(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], db: Session = Depends(get_db)):
    """Récupérer la liste de tous les utilisateurs (modérateurs RP et administrateurs)"""
    from sqlmodel import select

    crud.exiger_compte_actif(current_user)
    if not current_user.is_admin and not current_user.is_moderateur:
        raise HTTPException(status_code=403, detail="Accès réservé aux modérateurs RP et aux administrateurs")

    results = db.exec(select(models.Users)).all()
    # L'e-mail fait partie des informations d'administration : pas pour un modérateur RP
    return JSONResponse(content=jsonable_encoder([crud.build_user_read(user, include_email=bool(current_user.is_admin)) for user in results]))

#endregion
# -----------------------------------------------
#region Authentification
#region Comptes externes (voir oauth.py)
@router.get("/oauth/providers")
def read_oauth_providers():
    # [{ provider, label, enabled }]
    return JSONResponse(content=jsonable_encoder(oauth.providers_status()))

@router.get("/oauth/{provider}/login")
def start_oauth_login(provider: str, db: Session = Depends(get_db)):
    # { url } : adresse d'autorisation du fournisseur, pour se connecter avec un compte déjà lié
    return JSONResponse(content=jsonable_encoder(oauth.start_authorization(db, provider, "login")))

@router.get("/oauth/{provider}/link")
def start_oauth_link(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], provider: str, db: Session = Depends(get_db)):
    # { url } : adresse d'autorisation du fournisseur, pour lier un compte à l'utilisateur connecté
    crud.exiger_compte_actif(current_user)  # route GET, mais lier un compte est une modification
    return JSONResponse(content=jsonable_encoder(oauth.start_authorization(db, provider, "link", current_user)))

@router.get("/oauth/{provider}/callback")
def complete_oauth(provider: str, code: str, state: str, db: Session = Depends(get_db)):
    # Connexion : { mode: "login", access_token, user } ; liaison : { mode: "link", platform }
    return JSONResponse(content=jsonable_encoder(oauth.complete_authorization(db, provider, code, state)))

@router.get("/platforms")
def read_my_platforms(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], db: Session = Depends(get_db)):
    return JSONResponse(content=jsonable_encoder(oauth.list_platforms(db, current_user)))

@router.delete("/platforms/{provider}")
def unlink_my_platform(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], provider: str, db: Session = Depends(get_db)):
    return JSONResponse(content=jsonable_encoder(oauth.unlink_platform(db, current_user, provider)))

@router.get("/id/{user_id}/platforms")
def read_public_platforms(user_id: int, db: Session = Depends(get_db)):
    # Profil public : [{ platform: "microsoft", uid, username, avatar_url }] ; vide pour un profil privé ou désactivé
    return JSONResponse(content=jsonable_encoder(oauth.public_platforms(db, user_id)))
#endregion

@router.post("/login")
def login_user(user: schemas.UserLogin, db: Session = Depends(get_db)):
    username = "" if user.username is None else user.username
    email = "" if user.email is None else user.email
    password = "" if user.password is None else user.password
    
    if username == "" and email == "":
        func = {'code': 404, 'text': "Il manque les informations de login (username et email)"}
    else:
        if username != "" and email != "":
            (check, user) = crud.check_user_all(db=db, email=email, username=username, password=password)
        elif email != "":
            (check, user) = crud.check_user_from_email(db=db, email=email, password=password)
        else:
            (check, user) = crud.check_user_from_name(db=db, username=username, password=password)
        if check:
            func = {'code': 200, 'user': user}
        elif user is None:
            func = {'code': 404, 'user': {}, 'text': "Aucun utilisateur n'a été trouvé"}
        else:
            func = {'code': 204, 'user': {}, 'text': "Mot de passe incorrect"}
    return JSONResponse(content=jsonable_encoder(func))

@router.get("/me", response_model=schemas.UserRead)
async def read_current_user(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], db: Session = Depends(get_db)):
    """Récupérer les informations de l'utilisateur actuellement connecté"""
    user = crud.get_user_by_username(db, username=current_user.username)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return JSONResponse(content=jsonable_encoder(crud.build_user_read(user, include_email=True)))

@router.post("/token")
async def get_user_token(form_data: Annotated[OAuth2PasswordRequestForm, Depends()], expiry_hours: int = 24, db: Session = Depends(get_db)):
    """
    Authentification OAuth2
    
    Args:
        expiry_hours: Durée de validité du token en heures (par défaut 24h)
    """
    # # Vérifier le client_id et client_secret
    # if utils.CLIENT_ID and utils.CLIENT_SECRET:
    #     client_id = form_data.client_id if form_data.client_id else None
    #     client_secret = form_data.client_secret if form_data.client_secret else None

    #     if not client_id or client_id != utils.CLIENT_ID:
    #         raise HTTPException(status_code=400, detail="Invalid client_id")
    #     if not client_secret or client_secret != utils.CLIENT_SECRET:
    #         raise HTTPException(status_code=400, detail="Invalid client_secret")
    
    # Vérifier les credentials de l'utilisateur
    user_dict = crud.get_user_by_username(db, form_data.username)
    if not user_dict:
        raise HTTPException(status_code=400, detail="Incorrect username or password")
    
    # Vérifie l'empreinte scrypt (ou une ancienne empreinte SHA-256, alors migrée)
    if not crud.check_password(db, user_dict, form_data.password):
        raise HTTPException(status_code=400, detail="Incorrect username or password")

    session = crud.create_active_session(db, user_dict.username, expiry_hours=expiry_hours)
    return {"access_token": session.access_token, "token_type": "bearer"}

@router.get("/verify")
async def verify_token(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)]):
    """Vérifier la validité du token actuel"""
    return {"valid": True, "user": crud.build_user_read(current_user, include_email=True)}

#endregion
# -----------------------------------------------