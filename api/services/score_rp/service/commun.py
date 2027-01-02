"""Saisie, textes, historique et notifications partagés entre les modules."""
from fastapi import HTTPException
from sqlmodel import Session

from ....db import models
from ... import crud, crud_historique, crud_notifications
from .. import catalogue as cat
from .chargement import lire_animaux
from .droits import _ville_visible

NOM_MAX = 100
PRIX_MAX = 1_000_000                # petits tetras, cession ou annonce : garde-fou de saisie
PETITS_PAR_TETRA = 8                # monnaie du serveur (crud_catalogue)


def label_batiment(b) -> str:
    return (cat.batiment(b.type) or {}).get("label", b.type)


def label_item(item: str | None) -> str:
    if item in cat.ITEMS_BRUTS:
        return cat.ITEMS_BRUTS[item]
    return (cat.item(item or "") or {}).get("label", item or "?")


def description(db: Session, b: models.ScoreBatiments) -> str:
    """Texte lisible d'un bâtiment pour l'historique : « Immeuble », « Temple (Église de l'Aube) »."""
    texte = label_batiment(b)
    if b.religion_id:
        religion = crud.get_religion_by_id(db, b.religion_id)
        texte += f" ({religion.title if religion else 'religion supprimée'})"
    if b.commerce_id:
        commerce = crud.get_commerce_by_id(db, b.commerce_id)
        # L'historique d'une ville est public : un commerce privé n'y est pas nommé
        texte += f", exploité par {commerce.title if commerce.is_public is not False else 'un commerce privé'}" if commerce else ""
    animaux = lire_animaux(b.animaux)
    if animaux:
        texte += " : " + ", ".join(f"{n} {cat.ESPECES[e]['label'].lower()}" for e, n in animaux.items() if e in cat.ESPECES)
    if b.nombre is not None and b.type in cat.COMPTES:
        texte += f" : {b.nombre} {cat.COMPTES[b.type]['plusieurs' if b.nombre > 1 else 'un']}"
    if b.interieur_remparts:
        texte += ", dans les remparts"
    return texte


def _noter(db: Session, user, villeID: int, champs: list):
    # L'historique ne doit jamais faire échouer la déclaration elle-même
    try:
        crud_historique.noter(db, user, "ville", villeID, [c for c in champs if c["avant"] != c["apres"]], action="batiments")
    except Exception as e:
        db.rollback()
        print(f"Historique des bâtiments non enregistré (ville {villeID}) : {e}")


def _champ(cle: str, label: str, avant, apres) -> dict:
    return {"champ": cle, "label": label, "format": "valeur", "avant": avant, "apres": apres}


def _compte_items(besoins: dict[str, int]) -> str:
    return ", ".join(f"{n} × {cat.label_ingredient(item)}" for item, n in besoins.items() if n > 0)


def _entier(body: dict, cle: str, minimum: int, maximum: int, message: str) -> int:
    valeur = body.get(cle)
    if not isinstance(valeur, int) or isinstance(valeur, bool) or valeur < minimum or valeur > maximum:
        raise HTTPException(status_code=400, detail=message)
    return valeur


def _notifier_civilisation(db: Session, user, civilisationID: int | None, titre: str, texte: str | None, villeID: int):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "connexion",
                                    titre, texte, f"/ville/{villeID}#score-rp", sauf=user.id)
    except Exception as e:
        db.rollback()
        print(f"Notification de connexion non envoyée : {e}")


def _civilisation_courte(db: Session, civilisationID: int | None) -> dict | None:
    civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
    return {"id": civilisation.id, "title": civilisation.title} if civilisation else None


def lire_prix(body: dict) -> int | None:
    """Prix facultatif, en petits tetras ; 0 ou vide : aucun."""
    prix = body.get("prix_petits")
    if not prix:
        return None
    if not isinstance(prix, int) or isinstance(prix, bool) or not 1 <= prix <= PRIX_MAX:
        raise HTTPException(status_code=400, detail="Prix en tetras invalide")
    return prix


def prix_texte(petits: int) -> str:
    """12 -> « 1 tetra et 4 petits tetras »."""
    tetras, reste = divmod(petits, PETITS_PAR_TETRA)
    morceaux = [f"{tetras} tetra{'s' if tetras > 1 else ''}"] if tetras else []
    if reste:
        morceaux.append(f"{reste} petit{'s' if reste > 1 else ''} tetra{'s' if reste > 1 else ''}")
    return " et ".join(morceaux)


def _ville_courte(db: Session, user, villeID: int | None, villes: dict) -> dict | None:
    ville = villes.get(villeID) or (crud.get_ville_by_id(db, villeID) if villeID else None)
    if not ville:
        return None
    return {"id": ville.id, "title": ville.title} if _ville_visible(db, user, ville) else {"id": None, "title": "Ville privée"}
