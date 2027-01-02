"""Annonces et messages du serveur Discord."""
import asyncio
import json
import os
import threading

from ...core import utils
from ...integrations import discord_handler
from .. import messages_journaux


def discord_category(category_key: str):
    """Identifiant de la catégorie platforms.discord.categories.<category_key>, ou None si absente.
    Sans catégorie configurée, le salon est créé hors catégorie."""
    category_id = ((utils.PLATFORMS.get("discord") or {}).get("categories") or {}).get(category_key)
    return int(category_id) if category_id else None


def announce_discord(channel_key: str, content: str | None = None, embed: dict | None = None, texte: str | None = None):
    # Annonce dans le salon platforms.discord.channels.<channel_key>, en tâche de fond : ne bloque ni ne fait échouer la requête.
    # content : message texte ; embed : dictionnaire d'embed Discord (services/annonces.py), texte : sa version texte.
    # Sans salon configuré, rien n'est envoyé. Tests : SHARD_FAKE_DISCORD_ANNOUNCEMENTS désigne un fichier (une annonce JSON
    # par ligne, « content » : le texte, ou la version texte de l'embed).
    fake_file = os.environ.get("SHARD_FAKE_DISCORD_ANNOUNCEMENTS")
    if fake_file:
        with open(fake_file, "a", encoding="utf-8") as file:
            file.write(json.dumps({"channel": channel_key, "content": content or texte or "", "embed": embed}, ensure_ascii=False) + "\n")
        return True
    channel_id = ((utils.PLATFORMS.get("discord") or {}).get("channels") or {}).get(channel_key)
    if not channel_id:
        return False

    def send():
        try:
            asyncio.run(discord_handler.send_channel_message(str(channel_id), content, embed))
        except Exception as error:
            print(f"Annonce Discord ({channel_key}) impossible : {error}")

    threading.Thread(target=send, daemon=True).start()
    return True


def get_channel_message(channel_id: str, message_id: str):
    # Un seul message du salon (association aux personnages) ; None s'il n'existe pas. Lu dans le cache des messages
    # du journal s'il y est (services/messages_journaux.py), sinon sur Discord (ou dans le fichier simulé des tests).
    garde = messages_journaux.message_garde(channel_id, message_id)
    if garde is not None:
        return garde
    if os.environ.get("SHARD_FAKE_JOURNAL_MESSAGES"):
        return next((message for message in messages_journaux._lire_discord(channel_id, limit=100000) if str(message.get("id")) == str(message_id)), None)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(discord_handler.get_channel_message(channel_id, message_id))
    finally:
        loop.close()
