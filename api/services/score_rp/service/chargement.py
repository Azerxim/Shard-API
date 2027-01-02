"""Lecture de la base pour le calcul : villes, bâtiments, connexions et cessions en cours, catalogue."""
import datetime as dt
import json

from sqlmodel import Session, select, col

from ....db import models
from ... import crud, temporalite
from .. import catalogue as cat
from ..calcul import Batiment, Cession, Connexion, Etat, Production, Reception

CONNEXIONS_ACTIVES = ("proposee", "ouverte", "coupee", "occupee")


def lire_animaux(texte: str | None) -> dict:
    try:
        animaux = json.loads(texte) if texte else {}
    except (TypeError, ValueError):
        return {}
    return {espece: int(nombre) for espece, nombre in animaux.items() if isinstance(nombre, (int, float))} if isinstance(animaux, dict) else {}


def _villes(db: Session, civilisationID: int) -> list[models.Villes]:
    return crud.get_villes_by_civilisation_id(db, civilisationID, limit=100000)


def _batiments_db(db: Session, villeIDs: list[int]) -> list[models.ScoreBatiments]:
    if not villeIDs:
        return []
    return db.exec(select(models.ScoreBatiments).where(col(models.ScoreBatiments.ville_id).in_(villeIDs))
                   .order_by(models.ScoreBatiments.id)).all()


def cessions_en_cours(db: Session, civilisationID: int | None = None) -> list[models.ScoreCessions]:
    """Cessions actives et pas encore échues (de la civilisation, comme cédante ou acheteuse, si elle est donnée)."""
    C = models.ScoreCessions
    conditions = [C.status == "active", col(C.item).is_not(None),
                  col(C.fin_at).is_(None) | (col(C.fin_at) > dt.datetime.now())]
    if civilisationID:
        conditions.append((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID))
    return db.exec(select(C).where(*conditions).order_by(C.id)).all()


def debut_interruption(db: Session, c: models.ScoreConnexions) -> dt.datetime | None:
    """Depuis quand une connexion est coupée (coupe_at) ou occupée (déclaration de l'occupation active)."""
    if c.status == "coupee":
        return c.coupe_at
    if c.status == "occupee":
        O = models.ScoreOccupations
        occupation = db.exec(select(O).where(O.connexion_id == c.id, col(O.status).in_(("active", "contestee")))
                             .order_by(col(O.id).desc())).first()
        return occupation.declared_at if occupation else None
    return None


def jours_rp_depuis(instant: dt.datetime | None) -> float | None:
    if instant is None:
        return None
    return (dt.datetime.now() - instant) / temporalite.duree_jours_rp(1)


def fins_alerte(db: Session, c: models.ScoreConnexions) -> dict | None:
    """Jusqu'à quand ce qui passait par une connexion coupée ou occupée reste en alerte, sans et avec entrepôt dans la
    ville qui le reçoit (None si elle n'est pas interrompue, ou si on ne sait pas depuis quand)."""
    debut = debut_interruption(db, c)
    if debut is None:
        return None
    return {"alerte_jusqu_a": debut + temporalite.duree_jours_rp(cat.ALERTE_JOURS_RP),
            "alerte_entrepot_jusqu_a": debut + temporalite.duree_jours_rp(cat.ALERTE_ENTREPOT_JOURS_RP)}


def rafraichir_catalogue(db: Session) -> None:
    """Relit dans le catalogue, avant un calcul ou une lecture, les réglages des administrateurs (bâtiments, taux et
    items complexes, score_rp/admin.py) puis les monuments retenus (score_rp/monuments.py)."""
    cat.appliquer_reglages(db.exec(select(models.ScoreCatalogueBatiments)).all(), db.exec(select(models.ScoreReglages)).all(),
                           db.exec(select(models.ScoreCatalogueItems)).all(), db.exec(select(models.ScoreCatalogueInactifs)).all())
    M = models.ScoreMonuments
    cat.enregistrer_monuments(db.exec(select(M).where(M.status == "retenu").order_by(M.id)).all())


def catalogue_joueurs(db: Session) -> dict:
    """Le catalogue public : sans ce qui est désactivé, sauf ce que des villes ont encore."""
    batiments = db.exec(select(models.ScoreBatiments)).all()
    utilises = {*db.exec(select(models.ScoreProductions.item)).all(), *db.exec(select(models.ScoreReceptions.item)).all(),
                *(c.item for c in cessions_en_cours(db))}
    choisies = set(db.exec(select(models.ScoreProductions.batiment_id)).all())
    for b in batiments:
        if cat.produit_sans_source(b.type):
            utilises.add(cat.item_fini(b.type))
        elif b.id not in choisies:
            utilises.add(_item_source(b.type, lire_animaux(b.animaux)))
    return cat.catalogue_public({b.type for b in batiments}, utilises)


def _item_source(type_: str, animaux: dict) -> str | None:
    """Ce que produit une source sans choix déclaré : le premier de ses items (calcul.py)."""
    return next(iter(cat.items_bruts_produits(type_, animaux)), None)


def charger(db: Session, civilisationID: int, avec=()):
    """(etat, villes, batiments) d'une civilisation (et des civilisations `avec`, pour vérifier une connexion entre
    elles, et de celles qui lui sont liées par des cessions en cours, de proche en proche) : l'état pour le calcul, et
    les lignes de la base par identifiant. `villes` contient donc aussi celles des autres civilisations chargées."""
    rafraichir_catalogue(db)
    civilisations = list(dict.fromkeys([civilisationID, *[c for c in avec if c]]))
    cessions = {}
    a_voir = list(civilisations)
    while a_voir:
        for cession in cessions_en_cours(db, a_voir.pop()):
            cessions[cession.id] = cession
            for autre in (cession.cedant_id, cession.acheteur_id):
                if autre not in civilisations:
                    civilisations.append(autre)
                    a_voir.append(autre)
    villes = {}
    for civID in civilisations:
        villes.update({ville.id: ville for ville in _villes(db, civID)})
    batiments = {b.id: b for b in _batiments_db(db, list(villes))}
    ids = list(batiments)
    P, R = models.ScoreProductions, models.ScoreReceptions
    productions = db.exec(select(P).where(col(P.batiment_id).in_(ids)).order_by(P.id)).all() if ids else []
    receptions = db.exec(select(R).where(col(R.receveur_id).in_(ids)).order_by(R.id)).all() if ids else []
    connexions = db.exec(select(models.ScoreConnexions).where(
        (col(models.ScoreConnexions.ville_a).in_(list(villes))) | (col(models.ScoreConnexions.ville_b).in_(list(villes))),
        col(models.ScoreConnexions.status).in_(CONNEXIONS_ACTIVES),
    )).all() if villes else []
    etat = Etat(
        villes={villeID: ville.civilisation_id for villeID, ville in villes.items()},
        batiments=[Batiment(id=b.id, ville_id=b.ville_id, type=b.type, religion_id=b.religion_id,
                            animaux=lire_animaux(b.animaux), occupe=b.occupe_par is not None) for b in batiments.values()],
        productions=[Production(id=p.id, batiment_id=p.batiment_id, item=p.item, quantite=p.quantite) for p in productions],
        receptions=[Reception(id=r.id, receveur_id=r.receveur_id, item=r.item) for r in receptions],
        connexions=[Connexion(id=c.id, ville_a=c.ville_a, ville_b=c.ville_b, etat=c.status, type=c.type, longueur=c.longueur,
                              relais=c.relais or 0, bateau_a=bool(c.bateau_a), bateau_b=bool(c.bateau_b),
                              caravanier=bool(c.caravanier), depuis_jours_rp=jours_rp_depuis(debut_interruption(db, c)))
                    for c in connexions],
        cessions=[Cession(id=c.id, cedant_id=c.cedant_id, acheteur_id=c.acheteur_id, item=c.item,
                          cedant_ville_id=c.cedant_ville_id, acheteur_ville_id=c.acheteur_ville_id, nombre=c.nombre)
                  for c in cessions.values()],
    )
    return etat, villes, batiments
