"""
Qui peut lire un livre ou un journal de la bibliothèque.

- Ceux qui le gèrent le lisent toujours : son auteur, ses co-auteurs, les administrateurs du site et, pour un livre,
  les dirigeants (Fondateur, Admin) d'une civilisation liée (crud._check_livre_rights / crud._check_journal_rights).
- Visibilité (colonne visibilite, tenue d'accord avec is_public) :
  public : tout le monde ; reserve : les membres (tous rôles) des civilisations et des religions liées à l'écrit
  (table livresliens / journauxliens) ; prive : personne d'autre.
- Livre à paraître : tant que sa date RP de publication (published_date) n'est pas atteinte (temporalite.date_rp_du_jour),
  il n'est lisible que de ceux qui le gèrent.
- Ces règles s'appliquent aux listes, aux fiches, aux chapitres, aux messages d'un journal, à la recherche dans le texte
  et aux citations des chroniques. Un écrit illisible est absent des listes ; demandé seul, il répond comme s'il
  n'existait pas.
- Chaque écrit renvoyé porte « acces » : { gere, a_paraitre, parution_rp, reserve, reserve_a: [noms] }.
"""
from fastapi import HTTPException
from sqlmodel import Session, select

from ..db import models
from . import coauteurs, temporalite

VISIBILITES = ("public", "reserve", "prive")
MODES_LECTURE = ("continu", "chapitres")
SUPPORTS = {
    "livre": {"model": models.Livres, "liens": models.LivresLiens, "fk": "livre_id"},
    "journal": {"model": models.Journaux, "liens": models.JournauxLiens, "fk": "journal_id"},
}


def visibilite_de(ecrit) -> str:
    if ecrit.visibilite in VISIBILITES:
        return ecrit.visibilite
    return "prive" if ecrit.is_public is False else "public"


def appliquer_visibilite(ecrit, visibilite: str | None = None, is_public: bool | None = None):
    # visibilite prioritaire ; un ancien client qui n'envoie que is_public garde un écrit réservé s'il reste visible
    if visibilite is not None:
        if visibilite not in VISIBILITES:
            raise HTTPException(status_code=400, detail="Visibilité inconnue : public, reserve ou prive")
        ecrit.visibilite = visibilite
    elif is_public is not None:
        ecrit.visibilite = "prive" if not is_public else ("reserve" if visibilite_de(ecrit) == "reserve" else "public")
    ecrit.is_public = visibilite_de(ecrit) != "prive"


def mode_lecture_valide(mode: str | None) -> str | None:
    if mode is None:
        return None
    if mode not in MODES_LECTURE:
        raise HTTPException(status_code=400, detail="Mode de lecture inconnu : continu ou chapitres")
    return mode


class Lecteur:
    """Le demandeur (ou None), avec ses adhésions lues une seule fois par requête."""

    def __init__(self, db: Session, user=None):
        self.db = db
        self.user = user if user is not None and not user.is_disabled else None
        self.admin = bool(self.user and self.user.is_admin)
        self._civs = self._religions = self._dirigees = None
        self._coecrits = {}
        self.aujourdhui = temporalite.date_rp_du_jour()

    def _adhesions(self):
        if self._civs is None:
            uid = self.user.id if self.user else None
            civs = self.db.exec(select(models.CivilisationMembers).where(models.CivilisationMembers.user_id == uid)).all() if uid else []
            self._civs = {m.civilisation_id for m in civs}
            self._dirigees = {m.civilisation_id for m in civs if m.role in ("Fondateur", "Admin")}
            religions = self.db.exec(select(models.ReligionMembers.religion_id).where(models.ReligionMembers.user_id == uid)).all() if uid else []
            self._religions = set(religions)

    def _coauteur(self, support: str, ecrit_id: int) -> bool:
        if not self.user:
            return False
        if support not in self._coecrits:
            self._coecrits[support] = coauteurs.ecrits_de_user(self.db, support, self.user.id)
        return ecrit_id in self._coecrits[support]

    def liens(self, support: str, ecrit_id: int):
        conf = SUPPORTS[support]
        model = conf["liens"]
        return self.db.exec(select(model).where(getattr(model, conf["fk"]) == ecrit_id)).all()

    def gere(self, support: str, ecrit, liens=None) -> bool:
        if not self.user:
            return False
        if self.admin or (ecrit.user_id is not None and ecrit.user_id == self.user.id) or self._coauteur(support, ecrit.id):
            return True
        if support == "livre":
            self._adhesions()
            liens = self.liens(support, ecrit.id) if liens is None else liens
            return any(l.entity_type == "civilisation" and l.entity_id in self._dirigees for l in liens)
        return False

    def a_paraitre(self, support: str, ecrit) -> bool:
        return support == "livre" and ecrit.published_date is not None and ecrit.published_date > self.aujourdhui

    def acces(self, support: str, ecrit) -> dict:
        liens = self.liens(support, ecrit.id)
        gere = self.gere(support, ecrit, liens)
        visibilite = visibilite_de(ecrit)
        a_paraitre = self.a_paraitre(support, ecrit)
        lisible = gere
        if not gere and visibilite != "prive" and not a_paraitre:
            if visibilite == "public":
                lisible = True
            elif self.user:
                self._adhesions()
                lisible = any(
                    (l.entity_type == "civilisation" and l.entity_id in self._civs) or (l.entity_type == "religion" and l.entity_id in self._religions)
                    for l in liens
                )
        reserve_a = []
        if visibilite == "reserve":
            for lien in liens:
                if lien.entity_type in ("civilisation", "religion"):
                    model = models.Civilisations if lien.entity_type == "civilisation" else models.Religions
                    entite = self.db.get(model, lien.entity_id)
                    if entite:
                        reserve_a.append({"type": lien.entity_type, "id": entite.id, "title": entite.title})
        return {
            "lisible": lisible, "gere": gere, "visibilite": visibilite, "a_paraitre": a_paraitre,
            "parution_rp": ecrit.published_date if support == "livre" else None, "reserve_a": reserve_a,
        }

    def peut_lire(self, support: str, ecrit) -> bool:
        return bool(ecrit) and self.acces(support, ecrit)["lisible"]

    def exiger(self, support: str, ecrit):
        # Écrit illisible : 404, comme s'il n'existait pas
        if not self.peut_lire(support, ecrit):
            raise HTTPException(status_code=404, detail="Cet écrit n'existe pas ou ne vous est pas ouvert")
        return ecrit

    def avec_acces(self, support: str, ecrit) -> dict | None:
        # L'écrit en dictionnaire, avec « acces », ou None s'il n'est pas lisible
        acces = self.acces(support, ecrit)
        if not acces["lisible"]:
            return None
        donnees = ecrit.model_dump()
        donnees["visibilite"] = acces["visibilite"]
        donnees["acces"] = {k: v for k, v in acces.items() if k != "lisible"}
        return donnees

    def filtrer(self, support: str, ecrits) -> list[dict]:
        return [d for d in (self.avec_acces(support, e) for e in ecrits) if d is not None]
