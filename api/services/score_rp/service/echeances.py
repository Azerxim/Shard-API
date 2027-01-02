"""Cessions arrivées à leur terme : clôture, annonces, et remise à jour de toutes les civilisations."""
import datetime as dt

from sqlmodel import Session, select, col

from ....db import models
from ... import annonces, crud, crud_notifications, temporalite
from .chargement import _villes
from .droits import _ville_visible
from .commun import _civilisation_courte, label_item, prix_texte
from .effets import scores_villes, soldats, synchroniser

STATUTS_CESSION = {"active": "en cours", "terminee": "terminée", "annulee": "révoquée"}


def cession_texte(db: Session, cession: models.ScoreCessions) -> str:
    """« 2 × Pain cédés à Crépuscule jusqu'au 3 mars de l'an 12 »."""
    acheteur = _civilisation_courte(db, cession.acheteur_id)
    pluriel = "s" if cession.nombre > 1 else ""
    texte = f"{cession.nombre} × {label_item(cession.item)} cédé{pluriel} à {acheteur['title'] if acheteur else 'une civilisation disparue'}"
    if cession.prix_petits:
        texte += f", pour {prix_texte(cession.prix_petits)},"
    if cession.fin_rp:
        texte += f" jusqu'au {temporalite.date_rp_texte(cession.fin_rp)}"
    if cession.status != "active":
        texte += f" ({STATUTS_CESSION.get(cession.status, cession.status)})"
    return texte


def _notifier_commerce(db: Session, user, civilisationID: int | None, titre: str, texte: str | None = None):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "commerce",
                                    titre, texte, f"/civilisation/{civilisationID}#commerce", sauf=user.id if user else None)
    except Exception as e:
        db.rollback()
        print(f"Notification de commerce non envoyée : {e}")


def _annoncer_cession(db: Session, cession: models.ScoreCessions, titre: str, fin: str | None = None):
    """Salon Discord « marches » ; rien si l'une des civilisations est privée, et une ville privée n'est pas nommée.
    fin : la phrase d'une cession révoquée ou terminée."""
    cedant, acheteur = (crud.get_civilisation_by_id(db, ID) for ID in (cession.cedant_id, cession.acheteur_id))
    if not cedant or not acheteur or cedant.is_public is False or acheteur.is_public is False:
        return
    items = f"**{cession.nombre} × {label_item(cession.item)}**"
    phrase = f"{items}, de **{cedant.title}** à **{acheteur.title}** : {fin}." if fin else f"**{cedant.title}** cède {items} à **{acheteur.title}**."

    def nom(villeID):
        ville = crud.get_ville_by_id(db, villeID) if villeID else None
        return ville.title if ville and _ville_visible(db, None, ville) else None
    champs = [] if fin else [
        annonces.champ("De", nom(cession.cedant_ville_id)),
        annonces.champ("Vers", nom(cession.acheteur_ville_id)),
        annonces.champ("Jusqu'au", temporalite.date_rp_texte(cession.fin_rp) if cession.fin_rp else None),
        annonces.champ("Prix", prix_texte(cession.prix_petits) if cession.prix_petits else None),
    ]
    annonces.annoncer("marches", titre, phrase, f"/civilisation/{cedant.id}", champs, annonces.GRIS if fin else None)


def cloturer_echues(db: Session, notifier: bool = True) -> int:
    """Clôt les cessions arrivées à leur terme : les items reviennent au cédant, les deux civilisations sont prévenues
    et leur population recalculée. Appelée à la lecture des scores ; ne lève jamais d'erreur."""
    C = models.ScoreCessions
    try:
        echues = db.exec(select(C).where(C.status == "active", col(C.fin_at).is_not(None), col(C.fin_at) <= dt.datetime.now())).all()
        if not echues:
            return 0
        civilisations = set()
        textes = []
        for cession in echues:
            textes.append((cession, cession_texte(db, cession)))
            cession.status = "terminee"
            db.add(cession)
            civilisations |= {cession.cedant_id, cession.acheteur_id}
        db.commit()
        for civilisationID in civilisations:
            synchroniser(db, civilisationID)
        if notifier:
            for cession, texte in textes:
                _annoncer_cession(db, cession, "⚖️ Cession terminée", "la cession est arrivée à son terme")
                for civilisationID in (cession.cedant_id, cession.acheteur_id):
                    _notifier_commerce(db, None, civilisationID, "Cession terminée", texte)
        return len(echues)
    except Exception as e:
        db.rollback()
        print(f"Clôture des cessions échues impossible : {e}")
        return 0


def armees_publiques(db: Session) -> dict:
    """{ id de ville: soldats } des villes publiques des civilisations publiques (popups de la carte Shard-Maps).
    Les habitants y sont déjà : villes.population."""
    cloturer_echues(db)
    armees = {}
    publiques = db.exec(select(models.Civilisations.id).where(models.Civilisations.is_public == True)).all()  # noqa: E712
    for civilisationID in publiques:
        villes = scores_villes(db, civilisationID)
        if not villes:
            continue
        for ville in _villes(db, civilisationID):
            if ville.is_public and ville.id in villes:
                armees[ville.id] = soldats(villes[ville.id])
    return armees


def synchroniser_tout(db: Session) -> int:
    """Au démarrage : toutes les civilisations (remplace les populations mesurées et influences saisies d'avant)."""
    cloturer_echues(db, notifier=False)
    civilisations = db.exec(select(models.Civilisations.id)).all()
    for civilisationID in civilisations:
        synchroniser(db, civilisationID, commit=False)
    db.commit()
    return len(civilisations)
