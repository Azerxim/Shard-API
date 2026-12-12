from typing import List, Annotated
from fastapi import Depends
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse, FileResponse
from sqlmodel import Session

from ..db import schemas
from ..services import crud, crud_adhesions
from ..db.database import get_db

# Créer un routeur pour les routes utilisateur
router = APIRouter(prefix="/api/civilisations")

# -----------------------------------------------
# region Civilisations

@router.get("/list", tags=["Civilisations"])
def read_civilisations(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    result = crud.get_civilisations(db=db, skip=skip, limit=limit)
    table = []
    for civilisation in result:
        table.append(crud.get_all_of_civilisation_by_id(db=db, ID=civilisation.id))
    return JSONResponse(content=jsonable_encoder(table))

@router.get("/read/{CivilisationID}", tags=["Civilisations"])
def read_civilisation(CivilisationID: int, db: Session = Depends(get_db)):
    civilisation = crud.get_civilisation_by_id(db=db, ID=CivilisationID)
    if civilisation is None:
        func = {'error': 404, 'message': f"Civilisation with ID {CivilisationID} not found"}
    else:
        infos = crud.get_all_of_civilisation_by_id(db=db, ID=CivilisationID)
        if infos is None:
            func = {'error': 404, 'message': f"Civilisation with ID {CivilisationID} not found"}
        else:
            func = {'error': 200, 'civilisation': infos['civilisation'], 'members': jsonable_encoder(infos['members']) if infos['members'] else [], 'gouvernement': jsonable_encoder(infos['gouvernement']) if infos['gouvernement'] else None, 'villes': jsonable_encoder(infos['villes']) if infos['villes'] else []}
    return JSONResponse(content=jsonable_encoder(func))

@router.get("/get/{CivilisationID}/dirigees", tags=["Civilisations"])
def get_civilisation_dirigees(CivilisationID: int, db: Session = Depends(get_db)):
    dirigees = crud.get_dirigees_of_civilisation(db=db, civilisationID=CivilisationID)
    return JSONResponse(content=jsonable_encoder(dirigees))

@router.post("/create", tags=["Civilisations"])
def create_civilisation(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], civilisation: schemas.CivilisationCreate, db: Session = Depends(get_db)):
    result = crud.create_civilisation(
        db=db,
        user=current_user,
        v_civilisation=civilisation
    )
    return JSONResponse(content=jsonable_encoder({'error': 200, 'civilisation': result[0], 'member': result[1], 'gouvernement': result[2]}))

@router.delete("/delete/{CivilisationID}", tags=["Civilisations"])
def delete_civilisation(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, db: Session = Depends(get_db)): 
    delete = crud.delete_civilisation(db=db, user=current_user, civilisationID=CivilisationID)
    if not delete:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'error': 400, 'text': f"Une erreur est survenue lors de la suppression de la civilisation"}))
    return JSONResponse(content=jsonable_encoder({'error': 200, 'text': f"La civilisation et ses dépendances ont été supprimées"}))

@router.put("/update/{CivilisationID}", tags=["Civilisations"])
def update_civilisation(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, civilisation: schemas.CivilisationCreate, db: Session = Depends(get_db)):
    update = crud.update_civilisation(db=db, user=current_user, civilisationID=CivilisationID, v_civilisation=civilisation)
    if not update:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'code': 400, 'text': f"Une erreur est survenue lors de la mise à jour de la civilisation"}))
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': f"La civilisation a été mise à jour", 'civilisation': update}))

@router.put("/{CivilisationID}/inactivite", tags=["Civilisations"])
def set_civilisation_inactivite(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, body: schemas.CivilisationInactivite, db: Session = Depends(get_db)):
    # Modérateurs RP et administrateurs : une civilisation inactive (et ses villes, ses quartiers) n'est plus publique
    civilisation = crud.set_civilisation_inactive(db=db, user=current_user, civilisationID=CivilisationID, inactive=body.inactive)
    texte = "La civilisation est désormais inactive : elle n'apparaît plus en public" if civilisation.is_inactive else "La civilisation est de nouveau active"
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': texte, 'civilisation': civilisation}))

#endregion
# -----------------------------------------------
# region Members

def members_table(db: Session, members):
    table = []
    for member in members:
        user = crud.get_user_by_id(db=db, user_id=member.user_id)
        table.append({
            "user_id": member.user_id,
            "role": member.role,
            "joined_at": member.joined_at,
            "username": user.username if user else None
        })
    return table

@router.get("/members/{CivilisationID}/list", tags=["Civilisations"])
def list_civilisation_members(CivilisationID: int, db: Session = Depends(get_db)):
    members = crud.get_members_of_civilisation(db=db, civilisationID=CivilisationID)
    return JSONResponse(content=jsonable_encoder(members_table(db, members)))

@router.put("/members/{CivilisationID}/transfer", tags=["Civilisations"])
def transfer_civilisation_founder(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, transfer: schemas.CivilisationFounderTransfer, db: Session = Depends(get_db)):
    members = crud.transfer_founder_of_civilisation(
        db=db,
        user=current_user,
        civilisationID=CivilisationID,
        new_founder_id=transfer.user_id,
        former_role=transfer.former_role
    )
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': "Le fondateur de la civilisation a été transféré", 'members': members_table(db, members)}))

@router.get("/members/{CivilisationID}/{MemberID}/read", tags=["Civilisations"])
def read_civilisation_member(CivilisationID: int, MemberID: int, db: Session = Depends(get_db)):
    member = crud.get_member_of_civilisation(db=db, civilisationID=CivilisationID, userID=MemberID)
    if member is None:
        func = {'error': 404, 'message': f"User {MemberID} is not a member of civilisation {CivilisationID}"}
    else:
        user = crud.get_user_by_id(db=db, user_id=member.user_id)
        infos = {
            "user_id": member.user_id,
            "role": member.role,
            "joined_at": member.joined_at,
            "username": user.username if user else None
        }
        # "civilisation_member_edit" : clé lue par la modale d'édition (Config_Modal_Civilisation_Member_Edit)
        func = {'error': 200, 'member': infos, 'civilisation_member_edit': infos}
    return JSONResponse(content=jsonable_encoder(func))

@router.post("/members/{CivilisationID}/add", tags=["Civilisations"])
def add_civilisation_member(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, member: schemas.CivilisationMemberAdd, db: Session = Depends(get_db)):
    return crud.add_member_to_civilisation(
        db=db,
        user=current_user,
        civilisationID=CivilisationID,
        new_member_id=int(member.user_id),
        role=member.role
    )

@router.delete("/members/{CivilisationID}/remove", tags=["Civilisations"])
def remove_civilisation_member(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, member_id: int, db: Session = Depends(get_db)):
    return crud.remove_member_from_civilisation(
        db=db,
        user=current_user,
        civilisationID=CivilisationID,
        member_id=member_id
    )

@router.put("/members/{CivilisationID}/{MemberID}/update", tags=["Civilisations"])
def update_civilisation_member(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, MemberID: int, member: schemas.CivilisationMemberUpdate, db: Session = Depends(get_db)):
    return crud.update_member_of_civilisation(
        db=db,
        user=current_user,
        civilisationID=CivilisationID,
        member_id=MemberID,
        member=member
    )

#endregion
# -----------------------------------------------
# region Demandes d'adhésion (voir crud_adhesions)

@router.get("/demandes/mine", tags=["Civilisations"])
def read_my_demandes(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], db: Session = Depends(get_db)):
    # [{ id, civilisation_id, civilisation, status, message, created_at }] : demandes du joueur encore en attente
    return JSONResponse(content=jsonable_encoder(crud_adhesions.mes_demandes(db, current_user)))

@router.get("/demandes/{CivilisationID}/list", tags=["Civilisations"])
def list_demandes(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, db: Session = Depends(get_db)):
    # Demandes en attente, pour le Fondateur, les Admins de la civilisation et les administrateurs du site
    return JSONResponse(content=jsonable_encoder(crud_adhesions.demandes_de_civilisation(db, current_user, CivilisationID)))

@router.post("/demandes/{CivilisationID}", tags=["Civilisations"])
def create_demande(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], CivilisationID: int, body: schemas.DemandeAdhesion, db: Session = Depends(get_db)):
    return JSONResponse(content=jsonable_encoder({'code': 200, **crud_adhesions.demander(db, current_user, CivilisationID, body)}))

@router.put("/demandes/{DemandeID}/repondre", tags=["Civilisations"])
def answer_demande(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], DemandeID: int, body: schemas.ReponseInvitation, db: Session = Depends(get_db)):
    return JSONResponse(content=jsonable_encoder({'code': 200, **crud_adhesions.repondre(db, current_user, DemandeID, body.accepter)}))

@router.delete("/demandes/{DemandeID}", tags=["Civilisations"])
def cancel_demande(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], DemandeID: int, db: Session = Depends(get_db)):
    return JSONResponse(content=jsonable_encoder({'code': 200, **crud_adhesions.retirer(db, current_user, DemandeID)}))

#endregion
# -----------------------------------------------
# region Gouvernements

@router.get("/gouvernement/list", tags=["Gouvernements"])
def read_gouvernements(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    result = crud.get_gouvernements(db=db, skip=skip, limit=limit)
    return JSONResponse(content=jsonable_encoder(result))

@router.get("/gouvernement/read/{GouvernementID}", tags=["Gouvernements"])
def read_gouvernement(GouvernementID: int, db: Session = Depends(get_db)):
    gouvernement = crud.get_gouvernement_by_id(db=db, ID=GouvernementID)
    if gouvernement is None:
        func = {'error': 404, 'gouvernement': gouvernement}
    else:
        func = {'error': 200, 'gouvernement': gouvernement}
    return JSONResponse(content=jsonable_encoder(func))

@router.post("/gouvernement/create", tags=["Gouvernements"])
def create_gouvernement(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], gouvernement: schemas.GouvernementCreate, db: Session = Depends(get_db)):
    return crud.create_gouvernement(
        db=db,
        user=current_user,
        v_gouvernement=gouvernement
    )

@router.delete("/gouvernement/delete", tags=["Gouvernements"])
def delete_gouvernement(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], GouvernementID: int, db: Session = Depends(get_db)):
    delete=crud.delete_gouvernement(db=db, user=current_user, v_gouvernementid=GouvernementID)
    if not delete:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'error': 400, 'text': f"Une erreur est survenue lors de la suppression du gouvernement"}))
    return JSONResponse(content=jsonable_encoder({'error': 200, 'text': f"Le gouvernement a été supprimé"}))

@router.put("/gouvernement/update/{GouvernementID}", tags=["Gouvernements"])
def update_gouvernement(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], GouvernementID: int, gouvernement: schemas.GouvernementCreate, db: Session = Depends(get_db)):
    update = crud.update_gouvernement(
        db=db,
        user=current_user,
        gouvernementID=GouvernementID,
        v_gouvernement=gouvernement
    )
    if not update:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'code': 400, 'text': f"Une erreur est survenue lors de la mise à jour du gouvernement"}))
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': f"Le gouvernement a été mis à jour", 'gouvernement': update}))

#endregion
# -----------------------------------------------
# region Villes

@router.get("/villes/list", tags=["Villes"])
def read_villes(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    result = crud.get_villes(db=db, skip=skip, limit=limit)
    return JSONResponse(content=jsonable_encoder(result))

@router.get("/villes/id/{VilleID}", tags=["Villes"])
def read_ville(VilleID: int, db: Session = Depends(get_db)):
    ville = crud.get_ville_by_id(db=db, ID=VilleID)
    if ville is None:
        func = {'error': 404, 'ville': ville}
    else:
        func = {'error': 200, 'ville': ville}
    return JSONResponse(content=jsonable_encoder(func))

@router.post("/villes/create", tags=["Villes"])
def create_ville(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], ville: schemas.VilleCreate, db: Session = Depends(get_db)):
    return crud.create_ville(
        db=db,
        user=current_user,
        v_ville=ville
    )

@router.delete("/villes/delete", tags=["Villes"])
def delete_ville(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], VilleID: int, db: Session = Depends(get_db)):
    delete=crud.delete_ville(db=db, user=current_user, v_villeid=VilleID)
    if not delete:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'error': 400, 'text': f"Une erreur est survenue lors de la suppression de la ville"}))
    return JSONResponse(content=jsonable_encoder({'error': 200, 'text': f"La ville et ses dépendances ont été supprimées"}))

@router.put("/villes/update/{VilleID}", tags=["Villes"])
def update_ville(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], VilleID: int, ville: schemas.Ville, db: Session = Depends(get_db)):
    return crud.update_ville(
        db=db,
        user=current_user,
        villeID=VilleID,
        v_ville=ville
    )

#endregion
# -----------------------------------------------
# region Quartiers

@router.get("/quartiers/list", tags=["Quartiers"])
def read_quartiers(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    result = crud.get_quartiers(db=db, skip=skip, limit=limit)
    return JSONResponse(content=jsonable_encoder(result))

@router.get("/quartiers/id/{QuartierID}", tags=["Quartiers"])
def read_quartier(QuartierID: int, db: Session = Depends(get_db)):
    quartier = crud.get_quartier_by_id(db=db, ID=QuartierID)
    if quartier is None:
        func = {'error': 404, 'quartier': quartier}
    else:
        func = {'error': 200, 'quartier': quartier}
    return JSONResponse(content=jsonable_encoder(func))

@router.get("/quartiers/read/{QuartierID}", tags=["Quartiers"])
def read_quartier_all(QuartierID: int, db: Session = Depends(get_db)):
    # quartier, ville et religions (même format que les religions d'une ville)
    infos = crud.get_all_of_quartier_by_id(db=db, ID=QuartierID)
    if infos is None:
        raise HTTPException(status_code=404, detail=f"Le quartier {QuartierID} n'existe pas")
    return JSONResponse(content=jsonable_encoder({'error': 200, **infos}))

@router.get("/quartiers/ville/{VilleID}", tags=["Quartiers"])
def read_quartiers_by_ville(VilleID: int, skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    result = crud.get_quartiers_by_ville_id(db=db, villeID=VilleID, skip=skip, limit=limit)
    return JSONResponse(content=jsonable_encoder(result))

@router.post("/quartiers/create", tags=["Quartiers"])
def create_quartier(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], quartier: schemas.QuartierCreate, db: Session = Depends(get_db)):
    result = crud.create_quartier(
        db=db,
        user=current_user,
        v_quartier=quartier
    )
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': "Le quartier a été créé", 'quartier': result}))

@router.delete("/quartiers/delete", tags=["Quartiers"])
def delete_quartier(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], QuartierID: int, db: Session = Depends(get_db)):
    delete=crud.delete_quartier(db=db, user=current_user, v_quartierid=QuartierID)
    if not delete:
        raise HTTPException(status_code=400, detail=jsonable_encoder({'error': 400, 'text': f"Une erreur est survenue lors de la suppression du quartier"}))
    return JSONResponse(content=jsonable_encoder({'error': 200, 'text': f"Le quartier a été supprimé"}))

@router.put("/quartiers/update/{QuartierID}", tags=["Quartiers"])
def update_quartier(current_user: Annotated[schemas.Users, Depends(crud.secu_get_current_active_user)], QuartierID: int, quartier: schemas.QuartierUpdate, db: Session = Depends(get_db)):
    result = crud.update_quartier(
        db=db,
        user=current_user,
        quartierID=QuartierID,
        v_quartier=quartier
    )
    return JSONResponse(content=jsonable_encoder({'code': 200, 'text': "Le quartier a été mis à jour", 'quartier': result}))

#endregion
# -----------------------------------------------