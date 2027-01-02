"""Journaux de la bibliothèque (salons Discord)."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ...db import models, schemas
from .. import crud_nettoyage, salons_journaux, messages_journaux, coauteurs, acces_ecrits
from .droits import _check_owner_rights


def get_journaux(db: Session, skip: int = 0, limit: int = 100):
    statement = select(models.Journaux).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_journal(db: Session, ID: int):
    statement = select(models.Journaux).where(models.Journaux.id == ID)
    results = db.exec(statement)
    return results.first()


def get_journaux_by_user(db: Session, userID: int, skip: int = 0, limit: int = 100):
    statement = select(models.Journaux).where(models.Journaux.user_id == userID).offset(skip).limit(limit)
    results = db.exec(statement)
    return results.all()


def get_journal_contents(db: Session, journalID: int, skip: int = 0, limit: int = 100, rafraichir: bool = False):
    """
    Messages Discord d'un journal, par pages, du plus récent au plus ancien (services/messages_journaux.py : gardés
    quelques minutes en mémoire ; rafraichir relit le salon).

    Returns:
        dict: { journal_id, journal_title, channel_id, messages, messages_count, skip, limit, plus_anciens, complet,
        total_messages (messages lus jusqu'ici, tout le salon quand complet), lu_le, en_cache }, ou { error, message }
    """
    try:
        journal = get_journal(db, journalID)
        if not journal:
            return {"error": 404, "message": "Journal non trouvé"}
        if not journal.uid:
            return {"error": 400, "message": "Ce journal n'a pas de canal Discord associé"}

        lecture = messages_journaux.page(journal.uid, skip=skip, limit=limit, rafraichir=rafraichir)
        return {
            "journal_id": journalID,
            "journal_title": journal.title,
            "channel_id": journal.uid,
            "total_messages": lecture["gardes"],
            "messages_count": len(lecture["messages"]),
            "skip": skip,
            "limit": limit,
            "plus_anciens": lecture["plus_anciens"],
            "complet": lecture["complet"],
            "lu_le": lecture["lu_le"],
            "en_cache": lecture["en_cache"],
            "messages": lecture["messages"],
        }
    except messages_journaux.LectureImpossible:
        return {"error": 502, "message": "Discord n'a pas pu être lu : réessayez dans un instant"}
    except Exception as e:
        print(f"Erreur lors de la récupération des messages du journal {journalID}: {e}")
        return {"error": 500, "message": f"Erreur serveur: {str(e)}"}


def create_journal(db: Session, user: schemas.Users, v_journal: schemas.Journal):
    # Salon Discord créé par le site, ou salon existant lié (services/salons_journaux.py)
    categorie = salons_journaux.categorie_valide(v_journal.categorie, user)
    if v_journal.salon == "lier":
        channel_uid = salons_journaux.verifier_salon_a_lier(db, user, v_journal.uid)
        salon_cree = False
    elif v_journal.salon in (None, "", "creer"):
        channel_uid = salons_journaux.creer_salon(v_journal.title, v_journal.description, categorie) if v_journal.title else None
        salon_cree = True if channel_uid else None
    else:
        raise HTTPException(status_code=400, detail="Salon Discord : « creer » ou « lier »")

    db_journal = models.Journaux(
        user_id = user.id,
        author = v_journal.author,
        title = v_journal.title,
        description = v_journal.description,
        cover_url = v_journal.cover_url,
        cover_icon = v_journal.cover_icon,
        cover_color = v_journal.cover_color,
        link = "",
        uid = channel_uid,
        salon_cree = salon_cree,
        categorie = categorie,
        published_date = v_journal.published_date,
        is_public = v_journal.is_public if v_journal.is_public is not None else True,
        created_at = dt.datetime.today()
    )
    # Visibilité : public, réservé aux membres des civilisations et religions liées, ou privé (services/acces_ecrits.py)
    acces_ecrits.appliquer_visibilite(db_journal, v_journal.visibilite, v_journal.is_public)
    
    db.add(db_journal)
    db.commit()
    db.refresh(db_journal)
    db_journal.link = f"/bibliotheque/journal/{db_journal.id}"
    db.add(db_journal)
    db.commit()
    db.refresh(db_journal)
    return db_journal


def create_journal_db(db: Session, user: schemas.Users, v_journal: schemas.Journal):
    # Import en base sans toucher à Discord : réservé aux administrateurs du site (le salon indiqué n'est pas vérifié)
    if user.is_disabled or not user.is_admin:
        raise HTTPException(status_code=403, detail="Accès refusé")
    db_journal = models.Journaux(
        user_id = user.id,
        author = v_journal.author,
        title = v_journal.title,
        description = v_journal.description,
        cover_url = v_journal.cover_url,
        cover_icon = v_journal.cover_icon,
        cover_color = v_journal.cover_color,
        link = v_journal.link,
        uid = v_journal.uid,
        salon_cree = False if v_journal.uid else None,
        categorie = salons_journaux.categorie_valide(v_journal.categorie, user),
        published_date = v_journal.published_date,
        is_public = v_journal.is_public if v_journal.is_public is not None else True,
        created_at = dt.datetime.today()
    )
    # Visibilité : public, réservé aux membres des civilisations et religions liées, ou privé (services/acces_ecrits.py)
    acces_ecrits.appliquer_visibilite(db_journal, v_journal.visibilite, v_journal.is_public)

    db.add(db_journal)
    db.commit()
    db.refresh(db_journal)
    return db_journal


def _check_journal_rights(db: Session, user: schemas.Users, journal: models.Journaux):
    # Modifier un journal (informations, liens) : son auteur, un co-auteur (services/coauteurs.py) ou un administrateur ;
    # le supprimer reste à l'auteur (_check_owner_rights)
    if not user.is_disabled and coauteurs.est_coauteur(db, "journal", journal.id, user.id):
        return
    _check_owner_rights(user, journal.user_id)


def delete_journal(db: Session, user: schemas.Users, v_journalid: int, supprimer_salon: bool = True):
    # supprimer_salon : supprime aussi le salon Discord créé par le site ; sinon il est seulement délié et reste sur Discord.
    # Un salon lié (salon_cree False) n'est jamais supprimé. Anciens journaux (salon_cree None) : salon créé par le site.
    journal = get_journal(db, v_journalid)
    if not journal:
        raise HTTPException(status_code=404, detail="Le journal n'existe pas")
    _check_owner_rights(user, journal.user_id)

    try:
        salon = "aucun"
        if journal.uid:
            if supprimer_salon and journal.salon_cree is not False:
                salon = "supprime" if salons_journaux.supprimer_salon(journal.uid) else "introuvable"
            else:
                salon = "delie"

        messages_journaux.oublier(journal.uid)
        # Supprimer le journal de la base de données
        crud_nettoyage.supprimer_liens_journal(db, v_journalid)
        coauteurs.supprimer_de_ecrit(db, "journal", v_journalid)
        from .. import citations_chroniques, recueils
        citations_chroniques.supprimer_de_ecrit(db, "journal", v_journalid)
        recueils.supprimer_de_ecrit(db, "journal", v_journalid)
        db.delete(journal)
        db.commit()
        return {"fonction": "delete_journal", "resultat": "Journal supprimé", "salon": salon}
    except Exception as e:
        print(f"Erreur lors de la suppression du journal {v_journalid}: {e}")
        return {"fonction": "delete_journal", "erreur": "Une erreur est survenue lors de la suppression du journal", "details": str(e)}


async def update_journal(db: Session, user: schemas.Users, journalID: int, v_journal: schemas.Journal):
    # Vérification de l'existence du journal
    db_journal = get_journal(db, journalID)
    if not db_journal:
        raise HTTPException(status_code=404, detail="Le journal n'existe pas")
    _check_journal_rights(db, user, db_journal)

    categorie = salons_journaux.categorie_valide(v_journal.categorie, user, db_journal.categorie) if v_journal.categorie is not None else None
    # Nom, sujet et catégorie Discord du salon créé par le site (un salon lié n'est pas modifié)
    await salons_journaux.mettre_a_jour_salon(
        db_journal,
        titre=v_journal.title if v_journal.title is not None and v_journal.title != db_journal.title else None,
        description=v_journal.description if v_journal.description is not None and v_journal.description != db_journal.description else None,
        categorie=categorie if categorie and categorie != db_journal.categorie else None,
    )
    # Mise à jour des informations
    if v_journal.title is not None:
        db_journal.title = v_journal.title
    if v_journal.author is not None:
        db_journal.author = v_journal.author
    if v_journal.description is not None:
        db_journal.description = v_journal.description
    if v_journal.cover_url is not None:
        db_journal.cover_url = v_journal.cover_url
    if v_journal.cover_icon is not None:
        db_journal.cover_icon = v_journal.cover_icon
    if v_journal.cover_color is not None:
        db_journal.cover_color = v_journal.cover_color
    if v_journal.published_date is not None:
        db_journal.published_date = v_journal.published_date
    if v_journal.visibilite is not None or v_journal.is_public is not None:
        acces_ecrits.appliquer_visibilite(db_journal, v_journal.visibilite, v_journal.is_public)
    if categorie is not None:
        db_journal.categorie = categorie
    db.add(db_journal)
    db.commit()
    db.refresh(db_journal)
    return get_journal(db=db, ID=journalID)
