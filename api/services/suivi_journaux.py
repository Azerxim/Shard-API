"""
Suivre un journal : prévenir ses abonnés (abonnements.py) des nouveaux messages de son salon Discord.

- Les messages s'écrivent sur Discord : une boucle lancée avec l'API passe toutes les INTERVALLE secondes. Une seule
  requête donne le dernier message de tous les salons du serveur ; seuls les journaux suivis qui ont bougé sont lus.
- journauxsuivis garde, par journal, le dernier message annoncé. Les identifiants de Discord portent leur date : au
  premier abonné, le repère part de l'instant présent, sans annoncer les anciens messages. Une coupure de l'API ne perd
  rien : les messages écrits entre-temps sont annoncés à la reprise.
- Une notification par journal et par passage, quel que soit le nombre de messages. Celui qui a tout écrit (compte
  Discord lié) n'est pas prévenu. Un texte masqué sur Discord (||spoiler||) reste masqué.
- Tests : avec SHARD_FAKE_JOURNAL_MESSAGES, les salons sont lus dans ce fichier ; SHARD_SUIVI_JOURNAUX_SECONDES règle
  l'intervalle.
"""
import asyncio
import json
import os
import re
import time

import requests
from sqlmodel import Session, col, select

from ..core import utils
from ..db import models
from . import abonnements, messages_journaux

INTERVALLE = float(os.environ.get("SHARD_SUIVI_JOURNAUX_SECONDES", 300))
DISCORD = "https://discord.com/api/v10"
EPOQUE_DISCORD = 1420070400000  # 1er janvier 2015, en millisecondes
LUS_MAX = 100
EXTRAIT_MAX = 180
TYPES_ECRITS = (0, 19)          # message et réponse ; les autres types sont des annonces de Discord (épingle, arrivée…)


def repere_present() -> int:
    return (int(time.time() * 1000) - EPOQUE_DISCORD) << 22

def commencer(db: Session, journalID: int):
    """Avant un abonnement : sans autre abonné, le repère part de maintenant. Sans commit."""
    A = models.Abonnements
    repere = db.get(models.JournauxSuivis, journalID)
    if repere and db.exec(select(A.id).where(A.entity_type == "journal", A.entity_id == journalID)).first():
        return
    repere = repere or models.JournauxSuivis(journal_id=journalID, message_id="0")
    repere.message_id = str(repere_present())
    db.add(repere)


#region Lecture de Discord

def _fichier_simule() -> dict | None:
    fichier = os.environ.get("SHARD_FAKE_JOURNAL_MESSAGES")
    if not fichier:
        return None
    try:
        with open(fichier, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}

def _discord(chemin: str, **params):
    reponse = requests.get(f"{DISCORD}{chemin}", params=params, timeout=10,
                           headers={"Authorization": f"Bot {utils.PLATFORMS['discord']['token']}"})
    reponse.raise_for_status()
    return reponse.json()

def _derniers_messages() -> dict[str, int]:
    """{ salon: identifiant de son dernier message }"""
    simules = _fichier_simule()
    if simules is not None:
        return {salon: max(int(m["id"]) for m in messages) for salon, messages in simules.items() if messages}
    discord = (utils.PLATFORMS or {}).get("discord") or {}
    if not discord.get("token") or not discord.get("guild_id"):
        return {}
    return {salon["id"]: int(salon["last_message_id"]) for salon in _discord(f"/guilds/{discord['guild_id']}/channels")
            if salon.get("last_message_id")}

def _messages_apres(salon: str, repere: int) -> list[dict]:
    """Messages écrits après le repère, du plus ancien au plus récent."""
    simules = _fichier_simule()
    if simules is not None:
        lus = [m for m in simules.get(salon, []) if int(m["id"]) > repere]
    else:
        lus = _discord(f"/channels/{salon}/messages", after=repere, limit=LUS_MAX)
    return sorted(lus, key=lambda m: int(m["id"]))[:LUS_MAX]

#endregion
#region Annonce

def extrait(message: dict) -> str:
    texte = message.get("content") or ""
    texte = re.sub(r"\|\|.+?\|\|", "[masqué]", texte, flags=re.DOTALL)
    noms = {str(m.get("id")): m.get("global_name") or m.get("username") for m in message.get("mentions") or []}
    texte = re.sub(r"<@!?(\d+)>", lambda m: f"@{noms.get(m[1]) or 'quelqu’un'}", texte)
    texte = re.sub(r"<@&\d+>|<#\d+>", "…", texte)
    texte = re.sub(r"<a?(:\w+:)\d+>", r"\1", texte)
    texte = " ".join(re.sub(r"[*_~`]{2,}|^[#>\s-]+", "", texte, flags=re.MULTILINE).split())
    return texte if len(texte) <= EXTRAIT_MAX else texte[:EXTRAIT_MAX].rstrip() + "…"

def _auteur_unique(db: Session, messages: list[dict]) -> set[int]:
    uids = {str((m.get("author") or {}).get("id")) for m in messages}
    U = models.UserPlatforms
    return set(db.exec(select(U.user_id).where(U.platform == "discord", col(U.uid).in_(uids))).all()) if len(uids) == 1 else set()

def relever(db: Session) -> int:
    """Annonce les nouveaux messages des journaux suivis ; renvoie le nombre de journaux annoncés."""
    A, J = models.Abonnements, models.Journaux
    suivis = db.exec(select(J).where(col(J.uid).is_not(None), col(J.id).in_(select(A.entity_id).where(A.entity_type == "journal")))).all()
    if not suivis:
        return 0
    derniers = _derniers_messages()
    annonces = 0
    for journalID, salon, titre in [(j.id, str(j.uid), j.title) for j in suivis]:
        try:
            repere = db.get(models.JournauxSuivis, journalID)
            if not repere:
                commencer(db, journalID)
                db.commit()
                continue
            dernier = derniers.get(salon, 0)
            if dernier <= int(repere.message_id):
                continue
            lus = _messages_apres(salon, int(repere.message_id))
            # Page pleine : la suite au prochain passage. Sinon le repère va au dernier message, même s'il a été effacé
            repere.message_id = str(int(lus[-1]["id"]) if len(lus) == LUS_MAX else max([dernier] + [int(m["id"]) for m in lus]))
            db.add(repere)
            db.commit()
            messages = [m for m in lus if m.get("type", 0) in TYPES_ECRITS]
            if not messages:
                continue
            messages_journaux.oublier(salon)  # la page du journal montrera ces messages
            abonnements.prevenir(
                db, [("journal", journalID)],
                f"{len(messages)} nouveaux messages dans « {titre} »" if len(messages) > 1 else f"Nouveau message dans « {titre} »",
                extrait(messages[-1]) or None, f"/bibliotheque/journal/{journalID}#message-{messages[0]['id']}",
                deja=_auteur_unique(db, messages),
            )
            annonces += 1
        except Exception as erreur:
            db.rollback()
            print(f"Nouveaux messages du journal {journalID} non lus : {type(erreur).__name__}")
    return annonces

def _relever_dans_sa_session():
    from ..db.database import engine
    with Session(engine) as db:
        relever(db)

async def boucle():
    while True:
        try:
            await asyncio.to_thread(_relever_dans_sa_session)
        except Exception as erreur:
            print(f"Journaux suivis non relevés : {type(erreur).__name__}")
        await asyncio.sleep(INTERVALLE)

#endregion
