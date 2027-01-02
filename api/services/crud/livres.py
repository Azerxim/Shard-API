"""Livres de la bibliothèque et leurs chapitres."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, categories_livres, coauteurs, acces_ecrits
from .lectures import get_members_of_civilisation
from .droits import _check_civilisation_rights


def get_livres(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Livres).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_livre(db: Session, ID: int):
    statement = select(models.Livres).where(models.Livres.id == ID)
    results = db.exec(statement)
    return results.first()


def get_livres_by_user(db: Session, userID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Livres).where(models.Livres.user_id == userID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_livres_by_civilisation(db: Session, civilisationID: int, skip: int = 0, limit: int = 100):
    # Livres liés à la civilisation (table livresliens)
    statement = (
        select(models.Livres)
        .join(models.LivresLiens, models.LivresLiens.livre_id == models.Livres.id)
        .where(models.LivresLiens.entity_type == "civilisation", models.LivresLiens.entity_id == civilisationID)
        .offset(skip).limit(limit)
    )
    results = db.exec(statement)
    return results.all()


def get_civilisations_of_livre(db: Session, livreID: int):
    statement = select(models.LivresLiens.entity_id).where(models.LivresLiens.livre_id == livreID, models.LivresLiens.entity_type == "civilisation")
    return db.exec(statement).all()


def create_livre(db: Session, user: schemas.Users, v_livre: schemas.Livre):
    # Rattacher le livre à une civilisation demande des droits sur celle-ci (elle en reçoit la gestion)
    if v_livre.civilisation_id:
        _check_civilisation_rights(db, user, v_livre.civilisation_id)
    categorie = categories_livres.categorie_valide(v_livre.categorie, user)
    db_livre = models.Livres(
        user_id = user.id,
        author = v_livre.author,
        title = v_livre.title,
        description = v_livre.description,
        cover_url = v_livre.cover_url,
        cover_icon = v_livre.cover_icon,
        cover_color = v_livre.cover_color,
        pages = v_livre.pages,
        language = v_livre.language,
        link = v_livre.link,
        categorie = categorie,
        published_date = v_livre.published_date,
        # Comme les journaux : public sauf demande contraire (la valeur était ignorée à la création)
        is_public = v_livre.is_public if v_livre.is_public is not None else True,
        mode_lecture = acces_ecrits.mode_lecture_valide(v_livre.mode_lecture),
        created_at = dt.datetime.today()
    )
    acces_ecrits.appliquer_visibilite(db_livre, v_livre.visibilite, v_livre.is_public)
    
    db.add(db_livre)
    db.commit()
    db.refresh(db_livre)
    db_livre.link = f"/bibliotheque/livre/{db_livre.id}"
    db.add(db_livre)
    if v_livre.civilisation_id:
        db.add(models.LivresLiens(livre_id=db_livre.id, entity_type="civilisation", entity_id=v_livre.civilisation_id, created_by=user.id))
    db.commit()
    db.refresh(db_livre)
    return db_livre


def _check_livre_rights(db: Session, user: schemas.Users, livre: models.Livres, suppression: bool = False):
    # Mêmes règles que LivreDetail côté ShardUI-2 : son auteur, un co-auteur (services/coauteurs.py), le Fondateur ou un
    # Admin d'une civilisation liée au livre, ou un administrateur du site. Un co-auteur ne supprime pas le livre.
    if user.is_disabled:
        raise HTTPException(status_code=403, detail="Accès refusé")
    if user.is_admin or livre.user_id == user.id:
        return
    if not suppression and coauteurs.est_coauteur(db, "livre", livre.id, user.id):
        return
    for civilisationID in get_civilisations_of_livre(db, livre.id):
        if any(m.user_id == user.id and m.role in ("Fondateur", "Admin") for m in get_members_of_civilisation(db, civilisationID, limit=10000)):
            return
    raise HTTPException(status_code=403, detail="Seuls l'auteur du livre et les dirigeants d'une civilisation liée peuvent le modifier")


def delete_livre(db: Session, user: schemas.Users, livreID: int):
    livre = get_livre(db, livreID)
    if not livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, livre, suppression=True)

    try:
        # Suppression du livre, de ses chapitres, de ses liens (religion, commerce, alliance, personnage) et de ses co-auteurs
        for contenu in get_livre_contenus(db, livre.id):
            db.delete(contenu)
        crud_nettoyage.supprimer_liens_livres(db, "livre", livre.id)
        coauteurs.supprimer_de_ecrit(db, "livre", livre.id)
        from .. import citations_chroniques, recueils
        citations_chroniques.supprimer_de_ecrit(db, "livre", livre.id)
        recueils.supprimer_de_ecrit(db, "livre", livre.id)
        db.delete(livre)
        db.commit()
        return {"fonction": "delete_livre", "resultat": "Livre supprimé"}
    except Exception as e:
        print(f"Erreur lors de la suppression du livre {livreID}: {e}")
        return {"fonction": "delete_livre", "erreur": "Une erreur est survenue lors de la suppression du livre", "details": str(e)}


def update_livre(db: Session, user: schemas.Users, livreID: int, v_livre: schemas.Livre):
    # Vérification de l'existence du livre
    db_livre = get_livre(db, livreID)
    if not db_livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, db_livre)
    # Les civilisations liées se gèrent par les liens du livre (crud_livres), pas par cette route

    if db_livre:
        # Mise à jour des informations
        if v_livre.title is not None:
            db_livre.title = v_livre.title
        if v_livre.author is not None:
            db_livre.author = v_livre.author
        if v_livre.description is not None:
            db_livre.description = v_livre.description
        if v_livre.cover_url is not None:
            db_livre.cover_url = v_livre.cover_url
        if v_livre.cover_icon is not None:
            db_livre.cover_icon = v_livre.cover_icon
        if v_livre.cover_color is not None:
            db_livre.cover_color = v_livre.cover_color
        if v_livre.pages is not None:
            db_livre.pages = v_livre.pages
        if v_livre.language is not None:
            db_livre.language = v_livre.language
        if v_livre.link is not None:
            db_livre.link = v_livre.link
        if v_livre.published_date is not None:
            db_livre.published_date = v_livre.published_date
        if v_livre.visibilite is not None or v_livre.is_public is not None:
            acces_ecrits.appliquer_visibilite(db_livre, v_livre.visibilite, v_livre.is_public)
        if v_livre.mode_lecture is not None:
            db_livre.mode_lecture = acces_ecrits.mode_lecture_valide(v_livre.mode_lecture)
        if v_livre.categorie is not None:
            db_livre.categorie = categories_livres.categorie_valide(v_livre.categorie, user, db_livre.categorie)
        db.add(db_livre)
        db.commit()
        db.refresh(db_livre)
        return get_livre(db=db, ID=livreID)
    return {"error": 404, "text": "Le livre n'a pas été trouvé"}


def get_livre_contenu(db: Session, ID: int):
    statement = select(models.LivresContenus).where(models.LivresContenus.id == ID)
    results = db.exec(statement)
    return results.first()


def get_livre_contenus(db: Session, livreID: int):
    # Dans l'ordre de lecture (colonne ordre, puis ordre de création)
    statement = select(models.LivresContenus).where(models.LivresContenus.livre_id == livreID).order_by(models.LivresContenus.ordre, models.LivresContenus.id)
    results = db.exec(statement)
    return results.all()


def reordonner_livre_contenus(db: Session, user: schemas.Users, livreID: int, ids: list[int]):
    # Nouvel ordre des chapitres : ids = tous les chapitres du livre, chacun une fois, dans l'ordre voulu (0, 1, 2…)
    livre = get_livre(db, livreID)
    if not livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, livre)
    contenus = {contenu.id: contenu for contenu in get_livre_contenus(db, livreID)}
    if len(ids) != len(set(ids)) or set(ids) != set(contenus):
        raise HTTPException(status_code=400, detail="L'ordre doit reprendre chaque chapitre du livre une seule fois : rechargez la page, un chapitre a peut-être été ajouté ou supprimé entre-temps")
    for ordre, contenuID in enumerate(ids):
        contenus[contenuID].ordre = ordre
        db.add(contenus[contenuID])
    db.commit()
    return get_livre_contenus(db, livreID)


def create_livre_contenu(db: Session, user: schemas.Users, v_livre: schemas.LivreContenu):
    db_livre = get_livre(db, v_livre.livre_id)
    if not db_livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, db_livre)

    last_ordre_livre = db.exec(
        select(models.LivresContenus).where(models.LivresContenus.livre_id == v_livre.livre_id).order_by(models.LivresContenus.ordre.desc())
    ).first()

    db_livre_contenu = models.LivresContenus(
        livre_id = v_livre.livre_id,
        chapitre = v_livre.chapitre,
        sous_chapitre = v_livre.sous_chapitre,
        ordre= last_ordre_livre.ordre + 1 if last_ordre_livre else 0,
        indent= v_livre.indent,
        content = v_livre.content,
        page_number = v_livre.page_number
    )

    db.add(db_livre_contenu)
    db.commit()
    db.refresh(db_livre_contenu)
    return db_livre_contenu


def delete_livre_contenu(db: Session, user: schemas.Users, contenuID: int):
    contenu = get_livre_contenu(db, contenuID)
    if not contenu:
        raise HTTPException(status_code=404, detail="Le contenu n'existe pas")
    livre = get_livre(db, contenu.livre_id)
    if not livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, livre)

    try:
        # Suppression du contenu ; ses citations dans les chroniques restent attachées au livre
        from .. import citations_chroniques
        citations_chroniques.detacher_chapitre(db, contenu.id)
        db.delete(contenu)
        db.commit()
        return {"fonction": "delete_livre_contenu", "resultat": "Contenu supprimé"}
    except Exception as e:
        print(f"Erreur lors de la suppression du contenu {contenuID}: {e}")
        return {"fonction": "delete_livre_contenu", "erreur": "Une erreur est survenue lors de la suppression du contenu", "details": str(e)}


def update_livre_contenu(db: Session, user: schemas.Users, contenuID: int, v_livre: schemas.LivreContenu):
    # Vérification de l'existence du livre
    db_contenu = get_livre_contenu(db, contenuID)
    if not db_contenu:
        raise HTTPException(status_code=404, detail="Le contenu n'existe pas")
    db_livre = get_livre(db, db_contenu.livre_id)
    if not db_livre:
        raise HTTPException(status_code=404, detail="Le livre n'existe pas")
    _check_livre_rights(db, user, db_livre)
    # Déplacer le contenu vers un autre livre demande aussi des droits sur celui-ci
    if v_livre.livre_id is not None and v_livre.livre_id != db_contenu.livre_id:
        target_livre = get_livre(db, v_livre.livre_id)
        if not target_livre:
            raise HTTPException(status_code=404, detail="Le livre n'existe pas")
        _check_livre_rights(db, user, target_livre)

    if db_contenu:
        # Mise à jour des informations
        if v_livre.livre_id is not None:
            db_contenu.livre_id = v_livre.livre_id
        if v_livre.chapitre is not None:
            db_contenu.chapitre = v_livre.chapitre
        if v_livre.sous_chapitre is not None:
            db_contenu.sous_chapitre = v_livre.sous_chapitre
        # ordre : seulement par reordonner_livre_contenus (un formulaire qui l'omettrait remettrait le chapitre en tête)
        if v_livre.indent is not None:
            db_contenu.indent = v_livre.indent
        if v_livre.content is not None:
            db_contenu.content = v_livre.content
        if v_livre.page_number is not None:
            db_contenu.page_number = v_livre.page_number
        db.add(db_contenu)
        db.commit()
        db.refresh(db_contenu)
        return get_livre_contenu(db=db, ID=contenuID)
    return {"error": 404, "text": "Le contenu n'a pas été trouvé"}
