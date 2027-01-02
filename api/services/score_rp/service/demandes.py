"""Productions et réceptions des bâtiments."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select

from ....db import models
from .. import catalogue as cat
from .chargement import _item_source, lire_animaux
from .droits import _require_batiment
from .commun import _champ, _noter, label_item
from .regles import _appliquer
from .lecture import score_ville


def _productions_de(db: Session, batimentID: int) -> list[models.ScoreProductions]:
    P = models.ScoreProductions
    return db.exec(select(P).where(P.batiment_id == batimentID).order_by(P.id)).all()


def _receptions_de(db: Session, batimentID: int) -> list[models.ScoreReceptions]:
    R = models.ScoreReceptions
    return db.exec(select(R).where(R.receveur_id == batimentID).order_by(R.id)).all()


def _elaguer_choix(db: Session, paturage: models.ScoreBatiments):
    # Pâturage qui a changé d'animaux : son item choisi n'est gardé que si ses espèces le produisent encore
    produits = cat.items_bruts_produits(paturage.type, lire_animaux(paturage.animaux))
    for ligne in _productions_de(db, paturage.id):
        if ligne.item not in produits:
            db.delete(ligne)


def _production_texte(lignes) -> str | None:
    return ", ".join(f"{l.quantite} × {label_item(l.item)}" for l in lignes) or None


def _productions_voulues(type_: str, animaux: dict, body: dict) -> dict[str, int]:
    """{ item: quantité } demandé par `productions` (atelier) ou `item` (source), vérifié."""
    info = cat.batiment(type_) or {}
    if info.get("categorie") == "bonus":
        maximum = cat.production_max(type_)
        demandees = body.get("productions")
        if not isinstance(demandees, dict):
            raise HTTPException(status_code=400, detail="Indiquez ce que produit l'atelier, recette par recette")
        recettes = cat.recettes(type_)
        voulues = {}
        for item, nombre in demandees.items():
            if item not in recettes:
                raise HTTPException(status_code=400, detail=f"{info['label']} ne produit pas : {label_item(item)}")
            if not isinstance(nombre, int) or isinstance(nombre, bool) or not 0 <= nombre <= maximum:
                raise HTTPException(status_code=400, detail=f"{label_item(item)} : un nombre de 0 à {maximum}")
            if nombre:
                voulues[item] = nombre
        if sum(voulues.values()) > maximum:
            raise HTTPException(status_code=400, detail=f"{info['label']} produit au plus {maximum} items en tout")
        return voulues
    if info.get("categorie") == "source":
        produits = cat.items_bruts_produits(type_, animaux)
        item = body.get("item")
        if item not in produits:
            raise HTTPException(status_code=400, detail=f"{info['label']} produit l'un de ces items : "
                                + ", ".join(label_item(i) for i in produits))
        return {item: cat.places_source(type_, animaux)}
    raise HTTPException(status_code=400, detail="Seuls une source et un atelier déclarent ce qu'ils produisent")


def _receptions_voulues(type_: str, items) -> list[str]:
    """Items reçus demandés, vérifiés : finis ou complexes, de ceux que ce bâtiment reçoit, ses emplacements au plus."""
    label = (cat.batiment(type_) or {}).get("label", type_)
    if type_ not in cat.receveurs():
        raise HTTPException(status_code=400, detail=f"{label} ne reçoit pas d'items")
    if not isinstance(items, list) or any(not isinstance(i, str) for i in items):
        raise HTTPException(status_code=400, detail="Liste d'items invalide")
    place = cat.emplacements(type_)
    if len(items) > place:
        raise HTTPException(status_code=400, detail=f"{label} reçoit au plus {place} item{'s' if place > 1 else ''}")
    for item in items:
        info = cat.item(item)
        if info is None or type_ not in info["donne_a"]:
            raise HTTPException(status_code=400, detail=f"{label_item(item)} ne se donne pas à : {label}")
    return list(items)


def _actuels(db: Session, batiment: models.ScoreBatiments) -> tuple[dict, list]:
    """(productions, items reçus) déjà déclarés : un item désactivé depuis se garde, sans pouvoir augmenter."""
    productions = {p.item: p.quantite for p in _productions_de(db, batiment.id)}
    if not productions and (item := _item_source(batiment.type, lire_animaux(batiment.animaux))):
        productions = {item: cat.TAUX_MAX}
    return productions, [r.item for r in _receptions_de(db, batiment.id)]


def _verifier_actifs(type_: str, productions: dict | None, receptions: list | None, actuels: tuple[dict, list]):
    source = (cat.batiment(type_) or {}).get("categorie") == "source"
    for item, nombre in (productions or {}).items():
        ouvert = cat.item_actif(item) if source else cat.recette_active(type_, item)
        if not ouvert and (item not in actuels[0] or (not source and nombre > actuels[0][item])):
            raise HTTPException(status_code=400, detail=f"{label_item(item)} : production indisponible pour le moment")
    for item in set(receptions or ()):
        if not cat.item_actif(item) and receptions.count(item) > actuels[1].count(item):
            raise HTTPException(status_code=400, detail=f"{label_item(item)} n'est pas disponible pour le moment")


def _demandes(type_: str, animaux: dict, body: dict, actuels: tuple[dict, list] = ({}, [])) -> tuple[dict | None, list | None]:
    """(productions, réceptions) que `body` déclare ; None : il n'en parle pas. actuels : celles du bâtiment modifié."""
    productions = _productions_voulues(type_, animaux, body) if body.get("productions") is not None or body.get("item") is not None else None
    receptions = _receptions_voulues(type_, body["items"]) if body.get("items") is not None else None
    possibles = cat.items_bruts_produits(type_, animaux)
    if productions is None and possibles and not any(i in possibles for i in actuels[0]) and not cat.item_actif(possibles[0]):
        # Source sans choix : elle prendrait son premier item, désactivé ; elle prend le premier qui est ouvert
        item = next((i for i in possibles if cat.item_actif(i)), possibles[0])
        productions = {item: cat.places_source(type_, animaux)}
    _verifier_actifs(type_, productions, receptions, actuels)
    return productions, receptions


def _remplacer(db: Session, batimentID: int, productions: dict | None, receptions: list | None):
    # Une ligne qui reste garde son ancienneté (l'ordre de service)
    if productions is not None:
        restantes = dict(productions)
        for ligne in _productions_de(db, batimentID):
            if ligne.item in restantes:
                ligne.quantite, ligne.updated_at = restantes.pop(ligne.item), dt.datetime.now()
                db.add(ligne)
            else:
                db.delete(ligne)
        for item, nombre in restantes.items():
            db.add(models.ScoreProductions(batiment_id=batimentID, item=item, quantite=nombre))
    if receptions is not None:
        restants = list(receptions)
        for ligne in _receptions_de(db, batimentID):
            if ligne.item in restants:
                restants.remove(ligne.item)
            else:
                db.delete(ligne)
        for item in restants:
            db.add(models.ScoreReceptions(receveur_id=batimentID, item=item))


def _declarees(db: Session, batimentID: int, productions, receptions) -> set[tuple]:
    visees = {("productions", l.id) for l in _productions_de(db, batimentID)} if productions is not None else set()
    return visees | ({("receptions", l.id) for l in _receptions_de(db, batimentID)} if receptions is not None else set())


def _textes_demandes(db: Session, batimentID: int) -> tuple[str | None, str | None]:
    return (_production_texte(_productions_de(db, batimentID)),
            ", ".join(label_item(r.item) for r in _receptions_de(db, batimentID)) or None)


def _champs_demandes(batiment, avant: tuple, apres: tuple) -> list[dict]:
    return [_champ(f"production-{batiment.id}", f"Production de « {batiment.nom} »", avant[0], apres[0]),
            _champ(f"receptions-{batiment.id}", f"Items reçus par « {batiment.nom} »", avant[1], apres[1])]


def _definir(db: Session, user, batiment, ville, productions, receptions) -> dict:
    avant = _textes_demandes(db, batiment.id)
    _appliquer(db, ville.civilisation_id, lambda: _remplacer(db, batiment.id, productions, receptions),
               declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    _noter(db, user, ville.id, _champs_demandes(batiment, avant, _textes_demandes(db, batiment.id)))
    return score_ville(db, user, ville.id)


def definir_production(db: Session, user, batimentID: int, body: dict) -> dict:
    """Atelier : { productions: { item: quantité } } (PRODUCTION_MAX items en tout ; 0 ou absent : il ne le produit
    pas) ; source : { item } (le type d'item brut qu'elle produit, parmi les possibles). Refusé si l'inventaire ne suffit
    pas."""
    batiment, ville = _require_batiment(db, user, batimentID)
    productions = _productions_voulues(batiment.type, lire_animaux(batiment.animaux), body)
    _verifier_actifs(batiment.type, productions, None, _actuels(db, batiment))
    return _definir(db, user, batiment, ville, productions, None)


def definir_receptions(db: Session, user, batimentID: int, items: list) -> dict:
    """Items finis ou complexes que reçoit un bâtiment civil, militaire ou religieux (ses emplacements au plus ; le même
    peut revenir). Refusé si l'inventaire ne suffit pas."""
    batiment, ville = _require_batiment(db, user, batimentID)
    receptions = _receptions_voulues(batiment.type, items)
    _verifier_actifs(batiment.type, None, receptions, _actuels(db, batiment))
    return _definir(db, user, batiment, ville, None, receptions)
