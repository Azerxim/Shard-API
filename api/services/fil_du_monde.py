"""
Le fil du monde (/bibliotheque/fil sur le site) : les messages de tous les journaux lisibles par le visiteur, en un seul
fil, du plus récent au plus ancien.

- Les messages viennent du cache des journaux (services/messages_journaux.py) : un journal déjà lu dans les dernières
  minutes ne coûte rien ; sinon sa lecture se fait une fois pour tous les visiteurs.
- profondeur : messages lus au plus par journal (PAS de plus à chaque « Charger plus » du site). Pour ne pas laisser de
  trou, le fil s'arrête au plus récent des « plus anciens messages lus » des journaux qui en ont encore : en dessous,
  un journal pourrait avoir des messages pas encore lus.
- Filtres : catégorie du journal, civilisation liée au journal (journauxliens), personnage signataire
  (personnagemessages). Les choix proposés (catégories, civilisations, personnages) viennent des journaux lisibles.
- Un journal illisible par Discord (bot absent…) est passé, et signalé dans « indisponibles ».
"""
import logging
from datetime import datetime

from sqlmodel import Session, select

from ..db import models
from . import acces_ecrits, messages_journaux

logger = logging.getLogger(__name__)

PAS = 25
PROFONDEUR_MAX = 500
# Journaux lus au plus par appel : au-delà, les moins actifs (créés le plus tôt) attendent
JOURNAUX_MAX = 60


def _horodatage(message) -> str:
    return str(message.get("timestamp") or "")


def _instant(texte: str):
    try:
        return datetime.fromisoformat(texte.replace("Z", "+00:00"))
    except ValueError:
        return None


def fil(db: Session, user=None, profondeur: int = PAS, categorie: str | None = None, civilisation: int | None = None,
        personnage: int | None = None) -> dict:
    profondeur = min(max(int(profondeur or PAS), 1), PROFONDEUR_MAX)
    lecteur = acces_ecrits.Lecteur(db, user)
    journaux = [journal for journal in db.exec(select(models.Journaux).where(models.Journaux.uid.is_not(None))).all()
                if lecteur.peut_lire("journal", journal)]
    journaux.sort(key=lambda journal: journal.id, reverse=True)
    ids = [journal.id for journal in journaux]

    # Civilisations liées aux journaux lisibles, et signatures de leurs messages
    liens = db.exec(select(models.JournauxLiens).where(models.JournauxLiens.journal_id.in_(ids), models.JournauxLiens.entity_type == "civilisation")).all() if ids else []
    civs_par_journal: dict[int, set[int]] = {}
    for lien in liens:
        civs_par_journal.setdefault(lien.journal_id, set()).add(lien.entity_id)
    civilisations = {civ.id: civ for civ in db.exec(select(models.Civilisations).where(models.Civilisations.id.in_({lien.entity_id for lien in liens}))).all()} if liens else {}
    signatures = db.exec(select(models.PersonnageMessages).where(models.PersonnageMessages.journal_id.in_(ids))).all() if ids else []
    personnages = {p.id: p for p in db.exec(select(models.Personnages).where(models.Personnages.id.in_({s.personnage_id for s in signatures if s.personnage_id}))).all()} if signatures else {}
    signature_de = {(s.journal_id, str(s.message_id)): personnages.get(s.personnage_id) for s in signatures}

    choix = {
        "categories": sorted({journal.categorie or "divers" for journal in journaux}),
        "civilisations": sorted(({"id": civ.id, "title": civ.title} for civ in civilisations.values()), key=lambda c: c["title"].lower()),
        "personnages": sorted(({"id": p.id, "name": p.name} for p in {p.id: p for p in signature_de.values() if p}.values()), key=lambda p: p["name"].lower()),
    }

    retenus = [journal for journal in journaux
               if (not categorie or (journal.categorie or "divers") == categorie)
               and (not civilisation or civilisation in civs_par_journal.get(journal.id, set()))]
    if personnage:
        retenus = [journal for journal in retenus if any(s.journal_id == journal.id and s.personnage_id == personnage for s in signatures)]
    retenus = retenus[:JOURNAUX_MAX]

    messages, coupure, indisponibles, suite = [], None, [], False
    for journal in retenus:
        try:
            lecture = messages_journaux.page(journal.uid, skip=0, limit=profondeur)
        except Exception as erreur:  # Discord illisible : le journal est passé
            logger.warning("Fil du monde : journal %s illisible (%s)", journal.id, erreur)
            indisponibles.append({"id": journal.id, "title": journal.title})
            continue
        lus = lecture["messages"]
        if lecture["plus_anciens"] and lus:
            suite = True
            plus_ancien = _instant(_horodatage(lus[-1]))
            if plus_ancien is not None and (coupure is None or plus_ancien > coupure):
                coupure = plus_ancien
        infos = {"id": journal.id, "title": journal.title, "categorie": journal.categorie or "divers",
                 "cover_icon": journal.cover_icon, "cover_color": journal.cover_color}
        for message in lus:
            p = signature_de.get((journal.id, str(message.get("id"))))
            if personnage and (not p or p.id != personnage):
                continue
            messages.append({
                **message,
                "journal": infos,
                "personnage": {"id": p.id, "name": p.name, "image_url": p.image_url, "minecraft_uuid": p.minecraft_uuid, "status": p.status} if p else None,
            })

    # Les horodatages de Discord (ISO 8601) se comparent comme des instants : on les trie sur l'instant lu
    def cle(message):
        instant = _instant(_horodatage(message))
        return instant.timestamp() if instant else 0.0
    messages.sort(key=cle, reverse=True)
    if coupure is not None:
        messages = [message for message in messages if (_instant(_horodatage(message)) or coupure) >= coupure]

    return {
        "messages": messages,
        "profondeur": profondeur,
        "plus_anciens": suite and profondeur < PROFONDEUR_MAX,
        "journaux": len(retenus),
        "indisponibles": indisponibles,
        "choix": choix,
    }
