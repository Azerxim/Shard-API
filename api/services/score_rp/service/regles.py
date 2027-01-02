"""Application d'une modification : recalcul, refus si elle enfreint une règle ou si l'inventaire ne suffit pas."""
from fastapi import HTTPException
from sqlmodel import Session, select, col

from ....db import models
from ... import crud
from .. import catalogue as cat
from ..calcul import Etat, calculer, manques, nouvelles_anomalies
from .chargement import _villes, charger, CONNEXIONS_ACTIVES
from .commun import _compte_items
from .effets import synchroniser


def _message_manque(db: Session, perte: dict, etat: Etat, resultat: dict, nouveau=None) -> str:
    """« Forge du Val : il manque 1 × Minerai dans l'inventaire » (ou « … dans une ville coupée »). `nouveau` : bâtiment simulé, absent de la base."""
    def batiment(batimentID):
        return nouveau if nouveau and nouveau.id == batimentID else db.get(models.ScoreBatiments, batimentID)

    genre, ident = perte["genre"], perte["id"]
    detail = resultat[genre][ident]
    if genre == "productions":
        production = next(p for p in etat.productions if p.id == ident)
        b = batiment(production.batiment_id)
        besoins = {item: n * (detail["quantite"] - detail["produits"]) for item, n in cat.entrees(b.type, production.item).items()} if b else {}
        qui = f"« {b.nom} »" if b else "Une production"
    elif genre == "receptions":
        reception = next(r for r in etat.receptions if r.id == ident)
        b = batiment(reception.receveur_id)
        besoins = {reception.item: 1}
        qui = f"« {b.nom} »" if b else "Une réception"
    else:
        cession = next(c for c in etat.cessions if c.id == ident)
        acheteur = crud.get_civilisation_by_id(db, cession.acheteur_id)
        if detail["statut"] == "sans_liaison":
            return f"Cession à {acheteur.title if acheteur else 'une civilisation'} : aucune liaison commerciale ne la porte."
        besoins = {cession.item: detail["nombre"] - detail["servies"]}
        qui = f"La cession à {acheteur.title if acheteur else 'une civilisation'}"
    ou = "dans une ville coupée de son réseau" if detail["statut"] == "suspendue" else "dans l'inventaire"
    return f"{qui} : il manque {_compte_items(besoins) or 'des items'} {ou}."


def _refus(db: Session, avant: dict, apres: dict, etat: Etat, visees: set, cessions: bool = True, nouveau=None) -> str | None:
    """Pourquoi une modification est refusée (voir _appliquer), ou None."""
    nouvelles = nouvelles_anomalies(avant, apres)
    if nouvelles:
        return " ".join(dict.fromkeys(a["message"] for a in nouvelles))
    pertes = [p for p in manques(avant, apres)
              if (p["genre"], p["id"]) in visees or (cessions and p["genre"] == "cessions")]
    return " ".join(dict.fromkeys(_message_manque(db, p, etat, apres, nouveau) for p in pertes)) or None


def _appliquer(db: Session, civilisationID: int, modification, avec=(), declarees=None, cessions: bool = True):
    """Applique `modification()` dans la session, refuse si elle crée une anomalie ou si l'inventaire ne suffit pas,
    sinon valide. `avec` : autres civilisations concernées (connexion entre deux civilisations, cession).

    L'inventaire n'est jamais négatif : sont refusées une déclaration qui demande plus qu'il n'y a (`declarees()`,
    appelée après la modification : les { (genre, id) } déclarés), et, si `cessions`, toute modification qui ferait
    manquer une cession en cours (elle engage envers une autre civilisation). Les autres demandes qu'une modification
    prive d'items (une forge qui produit moins, une source supprimée) passent en manque : elles reviendront quand
    l'inventaire le permettra, et le site les signale."""
    avec = tuple(c for c in avec if c and c != civilisationID) or _voisines(db, civilisationID)
    avant = calculer(charger(db, civilisationID, avec)[0])
    try:
        resultat = modification()
        db.flush()
        etat = charger(db, civilisationID, avec)[0]
        apres = calculer(etat)
        refus = _refus(db, avant, apres, etat, declarees() if declarees else set(), cessions)
        if refus:
            raise HTTPException(status_code=400, detail=refus)
        db.commit()
    except Exception:
        db.rollback()
        raise
    for civID in (civilisationID, *avec):
        synchroniser(db, civID)
    return resultat


def _voisines(db: Session, civilisationID: int) -> tuple:
    """Civilisations reliées à celle-ci par une connexion : un port retiré peut rendre leur connexion
    invalide, il faut donc vérifier les deux bouts."""
    villes = [v.id for v in _villes(db, civilisationID)]
    if not villes:
        return ()
    C = models.ScoreConnexions
    autres = set()
    for c in db.exec(select(C).where(col(C.ville_a).in_(villes) | col(C.ville_b).in_(villes), col(C.status).in_(CONNEXIONS_ACTIVES))).all():
        for villeID in (c.ville_a, c.ville_b):
            ville = crud.get_ville_by_id(db, villeID)
            if ville and ville.civilisation_id and ville.civilisation_id != civilisationID:
                autres.add(ville.civilisation_id)
    return tuple(sorted(autres))
