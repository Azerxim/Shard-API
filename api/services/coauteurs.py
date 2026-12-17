"""
Co-auteurs des livres et des journaux de la bibliothèque (table ecritscoauteurs).

- Un co-auteur a les droits d'écriture de l'auteur : informations de l'écrit, chapitres d'un livre, liens. Il ne
  supprime pas l'écrit et ne gère pas les co-auteurs (crud._check_livre_rights / crud._check_journal_rights).
- L'auteur (ou un administrateur du site) ajoute un co-auteur par son nom d'utilisateur du site, sans accord préalable :
  le co-auteur est prévenu par une notification et peut se retirer lui-même à tout moment.
- Un écrit privé est visible de ses co-auteurs comme de son auteur.
- Les co-auteurs disparaissent avec l'écrit (crud.delete_livre, crud.delete_journal) ou leur compte
  (crud_nettoyage.detacher_utilisateur), et au démarrage s'ils sont orphelins.
"""
from fastapi import HTTPException
from sqlmodel import Session, select

from ..db import models

SUPPORTS = {"livre": models.Livres, "journal": models.Journaux}
NOMS = {"livre": "le livre", "journal": "le journal"}


def _support(support: str):
    if support not in SUPPORTS:
        raise HTTPException(status_code=400, detail="Les co-auteurs concernent un livre ou un journal")
    return SUPPORTS[support]


def est_coauteur(db: Session, support: str, ecrit_id: int, user_id: int | None) -> bool:
    if not user_id:
        return False
    return db.exec(select(models.EcritsCoauteurs.id).where(
        models.EcritsCoauteurs.support == support, models.EcritsCoauteurs.ecrit_id == ecrit_id, models.EcritsCoauteurs.user_id == user_id,
    )).first() is not None


def _infos(db: Session, coauteur: models.EcritsCoauteurs):
    user = db.get(models.Users, coauteur.user_id)
    return {
        "id": coauteur.id, "support": coauteur.support, "ecrit_id": coauteur.ecrit_id, "user_id": coauteur.user_id,
        "username": user.username if user else None, "full_name": user.full_name if user else None,
        "image_url": user.image_url if user else None, "created_at": coauteur.created_at,
    }


def coauteurs_de(db: Session, support: str, ecrit_id: int):
    _support(support)
    lignes = db.exec(select(models.EcritsCoauteurs).where(models.EcritsCoauteurs.support == support, models.EcritsCoauteurs.ecrit_id == ecrit_id)).all()
    return sorted((_infos(db, ligne) for ligne in lignes), key=lambda info: (info["username"] or "").lower())


def tous(db: Session):
    # Pour la bibliothèque (« Mes écrits », écrits privés visibles des co-auteurs) : [{ support, ecrit_id, user_id }]
    return [{"support": c.support, "ecrit_id": c.ecrit_id, "user_id": c.user_id} for c in db.exec(select(models.EcritsCoauteurs)).all()]


def ecrits_de_user(db: Session, support: str, user_id: int) -> set[int]:
    lignes = db.exec(select(models.EcritsCoauteurs.ecrit_id).where(models.EcritsCoauteurs.support == support, models.EcritsCoauteurs.user_id == user_id)).all()
    return set(lignes)


def _peut_gerer(user, ecrit) -> bool:
    # Seuls l'auteur et les administrateurs du site choisissent les co-auteurs
    return bool(user and not user.is_disabled and (user.is_admin or (ecrit.user_id is not None and ecrit.user_id == user.id)))


def ajouter(db: Session, user, support: str, ecrit_id: int, username: str):
    from . import crud_notifications
    model = _support(support)
    ecrit = db.get(model, ecrit_id)
    if not ecrit:
        raise HTTPException(status_code=404, detail=f"{NOMS[support].capitalize()} n'existe pas")
    if not _peut_gerer(user, ecrit):
        raise HTTPException(status_code=403, detail=f"Seul l'auteur de {NOMS[support]} peut choisir ses co-auteurs")
    nom = (username or "").strip()
    cible = db.exec(select(models.Users).where(models.Users.username == nom)).first() if nom else None
    if not cible or cible.is_disabled:
        raise HTTPException(status_code=404, detail=f"Aucun compte actif ne porte le nom « {nom} »")
    if cible.id == ecrit.user_id:
        raise HTTPException(status_code=400, detail=f"{cible.username} est déjà l'auteur de {NOMS[support]}")
    if est_coauteur(db, support, ecrit_id, cible.id):
        raise HTTPException(status_code=400, detail=f"{cible.username} est déjà co-auteur de {NOMS[support]}")
    coauteur = models.EcritsCoauteurs(support=support, ecrit_id=ecrit_id, user_id=cible.id, added_by=user.id)
    db.add(coauteur)
    db.commit()
    db.refresh(coauteur)
    crud_notifications.notifier(
        db, [cible.id], "coauteur", f"Vous êtes co-auteur de « {ecrit.title} »",
        f"{user.username} vous a ajouté à {NOMS[support]} : vous pouvez désormais le modifier.",
        f"/bibliotheque/{support}/{ecrit_id}", sauf=user.id,
    )
    return _infos(db, coauteur)


def retirer(db: Session, user, coauteur_id: int):
    # L'auteur ou un administrateur retire n'importe quel co-auteur ; un co-auteur peut se retirer lui-même
    coauteur = db.get(models.EcritsCoauteurs, coauteur_id)
    if not coauteur:
        raise HTTPException(status_code=404, detail="Ce co-auteur n'existe pas")
    ecrit = db.get(_support(coauteur.support), coauteur.ecrit_id)
    soi_meme = user and not user.is_disabled and coauteur.user_id == user.id
    if not soi_meme and not (ecrit and _peut_gerer(user, ecrit)):
        raise HTTPException(status_code=403, detail=f"Seuls l'auteur de {NOMS[coauteur.support]} et le co-auteur lui-même peuvent le retirer")
    db.delete(coauteur)
    db.commit()
    return True


def supprimer_de_ecrit(db: Session, support: str, ecrit_id: int):
    # Sans commit : appelé dans la suppression de l'écrit
    for ligne in db.exec(select(models.EcritsCoauteurs).where(models.EcritsCoauteurs.support == support, models.EcritsCoauteurs.ecrit_id == ecrit_id)).all():
        db.delete(ligne)
