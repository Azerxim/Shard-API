"""
Salons du serveur Discord lus dans la bibliothèque : la taverne, les rumeurs et le forum de la diplomatie.

- Lecture seule : le site affiche les messages, il n'écrit jamais dans ces salons.
- Chaque salon est désigné par platforms.discord.channels.<clé> (config.json) ; un salon sans identifiant est « non
  relié » et n'est pas lu.
- Salon textuel : ses messages, par pages et gardés quelques minutes comme ceux des journaux
  (services/messages_journaux.py).
- Forum (diplomatie) : la liste de ses fils, ouverts et archivés, gardée CACHE_SECONDES ; puis les messages d'un fil,
  comme ceux d'un salon. Seul un fil du forum peut être lu par cette voie.

Tests :
- SHARD_SALONS_LECTURE : identifiants des salons en JSON { "<clé>": "<id du salon>" }, à la place de config.json ;
- SHARD_FAKE_FORUM_THREADS : fichier JSON { "<id du forum>": [fils, du plus récent au plus ancien] } lu à la place de
  Discord ; les messages des salons et des fils sont lus dans SHARD_FAKE_JOURNAL_MESSAGES.
"""
import asyncio
import json
import os
import threading
import time

from ..core import utils
from ..integrations import discord_handler
from . import messages_journaux

# Dans l'ordre d'affichage de la bibliothèque (descriptions reprises de STRUCTURE_DISCORD.md)
SALONS = {
    "taverne": {
        "label": "Taverne",
        "description": "RP libre en texte : les personnages s'y parlent comme en jeu.",
        "forum": False,
    },
    "rumeurs": {
        "label": "Rumeurs",
        "description": "Ce qui se murmure dans les tavernes de Tetrago. Vrai ou faux, à chacun d'en juger.",
        "forum": False,
    },
    "diplomatie": {
        "label": "Diplomatie",
        "description": "Négociations entre civilisations et religions : un fil par négociation, en RP.",
        "forum": True,
    },
}

CACHE_SECONDES = messages_journaux.CACHE_SECONDES
RAFRAICHIR_SECONDES = messages_journaux.RAFRAICHIR_SECONDES

# { id du forum : { "fils": [...], "lu_le": time.monotonic() } }
_fils: dict[str, dict] = {}
_verrou_fils = threading.Lock()


class SalonInconnu(Exception):
    """Clé de salon inconnue, ou salon non relié (pas d'identifiant dans la configuration)."""


class FilInconnu(Exception):
    """Ce fil n'appartient pas au forum."""


class AccesRefuse(messages_journaux.LectureImpossible):
    """Le bot du site ne peut pas voir le salon, ou pas lire son historique, sur Discord."""


def channel_id(cle: str) -> str | None:
    # Identifiant Discord du salon, ou None s'il n'est pas relié
    if cle not in SALONS:
        return None
    test = os.environ.get("SHARD_SALONS_LECTURE")
    if test:
        identifiant = json.loads(test).get(cle)
    else:
        identifiant = (((utils.PLATFORMS or {}).get("discord") or {}).get("channels") or {}).get(cle)
    return str(identifiant) if identifiant else None


def liste() -> list:
    # [{ cle, label, description, forum, disponible }] : disponible = relié à un salon du serveur
    return [{"cle": cle, **infos, "disponible": channel_id(cle) is not None} for cle, infos in SALONS.items()]


def salon(cle: str, forum: bool | None = None) -> tuple[dict, str]:
    # (description du salon, identifiant Discord) ; forum : exige un forum (True) ou un salon textuel (False)
    identifiant = channel_id(cle)
    if identifiant is None:
        raise SalonInconnu(cle)
    infos = {"cle": cle, **SALONS[cle]}
    if forum is not None and infos["forum"] != forum:
        raise SalonInconnu(cle)
    return infos, identifiant


def _lire_fils_discord(forum_id: str) -> list:
    fichier = os.environ.get("SHARD_FAKE_FORUM_THREADS")
    if fichier:
        try:
            with open(fichier, encoding="utf-8") as source:
                return json.load(source).get(str(forum_id)) or []
        except FileNotFoundError:
            return []
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        fils = loop.run_until_complete(discord_handler.get_forum_threads(forum_id))
    except Exception as error:
        print(f"Fils du forum {forum_id} non lus : {error}")
        raise messages_journaux.LectureImpossible("Discord n'a pas pu être lu")
    finally:
        loop.close()
    if fils == "sans_acces":
        print(f"Forum {forum_id} : le bot n'a pas les permissions « Voir le salon » et « Voir les anciens messages »")
        raise AccesRefuse(forum_id)
    if fils is None:
        raise messages_journaux.LectureImpossible(f"Le salon {forum_id} n'est pas un forum du serveur")
    return fils


def fils(cle: str, rafraichir: bool = False) -> dict:
    """Fils du forum : { salon, fils, lu_le (secondes depuis la lecture sur Discord), en_cache }."""
    infos, forum_id = salon(cle, forum=True)
    with _verrou_fils:
        maintenant = time.monotonic()
        entree = _fils.get(forum_id)
        if entree is not None:
            age = maintenant - entree["lu_le"]
            if age > CACHE_SECONDES or (rafraichir and age >= RAFRAICHIR_SECONDES):
                entree = None
        en_cache = entree is not None
        if entree is None:
            entree = {"fils": _lire_fils_discord(forum_id), "lu_le": maintenant}
            _fils[forum_id] = entree
        return {"salon": infos, "fils": entree["fils"], "lu_le": round(maintenant - entree["lu_le"]), "en_cache": en_cache}


def _contenu(lecture: dict, skip: int, limit: int) -> dict:
    return {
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


def messages(cle: str, skip: int = 0, limit: int = 100, rafraichir: bool = False) -> dict:
    """Messages d'un salon textuel, du plus récent au plus ancien : { salon, messages, plus_anciens, complet, … }."""
    infos, identifiant = salon(cle, forum=False)
    return {"salon": infos, **_contenu(messages_journaux.page(identifiant, skip=skip, limit=limit, rafraichir=rafraichir), skip, limit)}


def fil(cle: str, fil_id: str) -> dict:
    """Un fil du forum { id, name, … } ; FilInconnu s'il n'est pas dans ce forum."""
    trouve = next((fil for fil in fils(cle)["fils"] if str(fil.get("id")) == str(fil_id)), None)
    if trouve is None:
        # Fil créé depuis la dernière lecture du forum : on relit la liste une fois
        trouve = next((fil for fil in fils(cle, rafraichir=True)["fils"] if str(fil.get("id")) == str(fil_id)), None)
    if trouve is None:
        raise FilInconnu(fil_id)
    return trouve


def messages_fil(cle: str, fil_id: str, skip: int = 0, limit: int = 100, rafraichir: bool = False) -> dict:
    """Messages d'un fil du forum : { salon, fil, messages, plus_anciens, complet, … } ; FilInconnu hors du forum."""
    infos, _ = salon(cle, forum=True)
    trouve = fil(cle, fil_id)
    lecture = messages_journaux.page(str(trouve["id"]), skip=skip, limit=limit, rafraichir=rafraichir)
    return {"salon": infos, "fil": trouve, **_contenu(lecture, skip, limit)}
