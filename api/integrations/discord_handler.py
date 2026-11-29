"""
Module pour gérer les interactions avec Discord.
Gère la création de salons et récupération des IDs.
"""

import discord
from discord.ext import commands
import asyncio
from ..core import utils


class DiscordHandler:
    """Classe pour gérer les opérations Discord."""
    
    def __init__(self):
        self.bot = None
        self.is_ready = False
        self.loop = None
        self.guild_id = None
        
    async def initialize(self):
        """Initialise la connexion au bot Discord."""
        if self.is_ready:
            return
            
        try:
            token = utils.PLATFORMS.get('discord', {}).get('token')
            self.guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
            
            if not token:
                raise ValueError("Discord token non configuré dans config.json")
            if not self.guild_id:
                raise ValueError("Discord guild_id non configuré dans config.json")
            
            intents = discord.Intents.default()
            intents.message_content = True
            self.bot = commands.Bot(command_prefix="!", intents=intents)
            
            @self.bot.event
            async def on_ready():
                print(f"Discord bot connecté en tant que {self.bot.user}")
                self.is_ready = True
            
            # Démarrer le bot dans un thread séparé
            await self.bot.start(token)
            
        except Exception as e:
            print(f"Erreur lors de l'initialisation du bot Discord: {e}")
            raise
    
    async def create_channel(self, channel_name: str, category_id: int = None) -> str:
        """
        Crée un nouveau salon Discord et retourne son ID.
        
        Args:
            channel_name: Le nom du salon à créer
            category_id: L'ID de la catégorie (optionnel)
        
        Returns:
            str: L'ID du salon créé
        """
        if not self.is_ready:
            await self.initialize()
        
        try:
            guild = self.bot.get_guild(self.guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {self.guild_id} non trouvé")
            
            print(f"Création du salon '{channel_name}' sur le serveur '{guild.name}'")
            # Créer le salon
            if category_id:
                category = guild.get_channel(category_id)
                print(f"Création du salon '{channel_name}' dans la catégorie '{category.name}' sur le serveur '{guild.name}'")
                channel = await guild.create_text_channel(channel_name, category=category)
            else:
                print(f"Création du salon '{channel_name}' sans catégorie sur le serveur '{guild.name}'")
                channel = await guild.create_text_channel(channel_name)
            
            return str(channel.id)
        
        except Exception as e:
            print(f"Erreur lors de la création du salon Discord: {e}")
            raise
    
    async def delete_channel(self, channel_id: int) -> bool:
        """
        Supprime un salon Discord.
        
        Args:
            channel_id: L'ID du salon à supprimer
        
        Returns:
            bool: True si la suppression a réussi, False sinon
        """
        if not self.is_ready:
            await self.initialize()
        
        try:
            guild = self.bot.get_guild(self.guild_id)
            channel = guild.get_channel(int(channel_id))
            
            if channel:
                await channel.delete()
                return True
            return False
        
        except Exception as e:
            print(f"Erreur lors de la suppression du salon Discord: {e}")
            return False


# Instance globale du gestionnaire Discord
_discord_handler = None


def get_discord_handler():
    """Retourne l'instance globale du gestionnaire Discord."""
    global _discord_handler
    if _discord_handler is None:
        _discord_handler = DiscordHandler()
    return _discord_handler


async def create_channel(title: str, description: str = "", category_id: int = None) -> str:
    """
    Crée un salon Discord en une seule opération rapide.
    Utilisé pour l'API FastAPI (mode synchrone).
    
    Args:
        title: Le titre du journal
        description: La description du journal (optionnel)
        category_id: L'ID de la catégorie (optionnel)
    Returns:
        str: L'ID du salon créé
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")
    
    # Nettoyer le nom du salon
    channel_name = title.lower().replace(" ", "-")[:32]
    
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    channel_id = None
    bot_ready = asyncio.Event()
    
    @bot.event
    async def on_ready():
        nonlocal channel_id
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            
            if category_id:
                category = guild.get_channel(category_id)
                print(f"Création du salon '{channel_name}' dans la catégorie '{category.name}' sur le serveur '{guild.name}'")
                channel = await guild.create_text_channel(channel_name, category=category, topic=description)
            else:
                print(f"Création du salon '{channel_name}' sans catégorie sur le serveur '{guild.name}'")
                channel = await guild.create_text_channel(channel_name, topic=description)
            
            channel_id = str(channel.id)
        except Exception as e:
            print(f"Erreur: {e}")
        finally:
            bot_ready.set()
    
    bot_task = None
    try:
        # Lancer le bot et attendre qu'il soit prêt
        bot_task = asyncio.create_task(bot.start(token))
        
        # Attendre avec timeout
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")
            
    except Exception as e:
        raise ValueError(f"Erreur création salon Discord: {e}")
    finally:
        await bot.close()
        if bot_task and not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    
    if not channel_id:
        raise ValueError("Impossible de créer le salon Discord")
    
    return channel_id


async def delete_channel(channel_id: str) -> bool:
    """
    Supprime un salon Discord en une seule opération rapide.
    Utilisé pour l'API FastAPI (mode synchrone).
    
    Args:
        channel_id: L'ID du salon à supprimer
    
    Returns:
        bool: True si la suppression a réussi, False sinon
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")
    
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    success = False
    bot_ready = asyncio.Event()
    
    @bot.event
    async def on_ready():
        nonlocal success
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            
            channel = guild.get_channel(int(channel_id))
            if channel:
                await channel.delete()
                success = True
            else:
                print(f"Avertissement: Salon Discord {channel_id} non trouvé")
                success = False
        except Exception as e:
            print(f"Erreur: {e}")
            success = False
        finally:
            bot_ready.set()
    
    bot_task = None
    try:
        # Lancer le bot et attendre qu'il soit prêt
        bot_task = asyncio.create_task(bot.start(token))
        
        # Attendre avec timeout
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")

    except Exception as e:
        print(f"Erreur suppression salon Discord: {e}")
        success = False
    finally:
        await bot.close()
        if bot_task and not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    
    return success


async def get_channel_messages(channel_id: str, limit: int = 100, before: str | None = None) -> list | None:
    """
    Récupère les messages d'un salon Discord.
    
    Args:
        channel_id: L'ID du salon Discord
        limit: Le nombre maximum de messages à récupérer (par défaut 100)
        before: Seulement les messages antérieurs à ce message (identifiant), pour lire le salon par pages
    
    Returns:
        list: Liste des messages, du plus récent au plus ancien ; None si Discord n'a pas pu être lu
        (le salon introuvable donne une liste vide)
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")
    
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    messages = []
    echec = False
    bot_ready = asyncio.Event()
    
    @bot.event
    async def on_ready():
        nonlocal echec
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            
            # Salon, ou fil d'un forum (salons lus par la bibliothèque) ; un fil archivé n'est pas en cache : on le demande
            channel = guild.get_channel_or_thread(int(channel_id))
            if not channel:
                try:
                    channel = await guild.fetch_channel(int(channel_id))
                except (discord.NotFound, discord.Forbidden):
                    channel = None
            if not channel:
                print(f"Avertissement: Salon Discord {channel_id} non trouvé")
                bot_ready.set()
                return

            # Récupérer les messages
            async for message in channel.history(limit=limit, before=discord.Object(id=int(before)) if before else None):
                messages.append(_message_data(message))
        except Exception as e:
            echec = True
            print(f"Erreur lors de la récupération des messages: {e}")
        finally:
            bot_ready.set()
    
    bot_task = None
    try:
        # Lancer le bot et attendre qu'il soit prêt
        bot_task = asyncio.create_task(bot.start(token))
        
        # Attendre avec timeout
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")

    except Exception as e:
        echec = True
        print(f"Erreur récupération messages Discord: {e}")
    finally:
        await bot.close()
        if bot_task and not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    
    return None if echec else messages

def _message_data(message) -> dict:
    # Message Discord sérialisé pour l'API (fil des journaux, association aux personnages)
    return {
        "id": str(message.id),
        "author": {
            "name": message.author.name,
            "id": str(message.author.id),
            "is_bot": message.author.bot
        },
        # Mentions (<@id>, <@&id>, <#id>) remplacées par les noms ; le Markdown Discord est interprété par le site
        "content": message.clean_content,
        "timestamp": message.created_at.isoformat(),
        "edited_at": message.edited_at.isoformat() if message.edited_at else None,
        "attachments": [
            {
                "url": att.url,
                "filename": att.filename,
                "size": att.size
            }
            for att in message.attachments
        ],
        "embeds": len(message.embeds),
        "reactions": {
            str(reaction.emoji): reaction.count
            for reaction in message.reactions
        }
    }

async def get_channel_message(channel_id: str, message_id: str) -> dict | None:
    """
    Récupère un seul message d'un salon Discord (sans relire tout l'historique).

    Returns:
        dict | None: Le message, ou None s'il n'existe pas dans ce salon
    Raises:
        ValueError: Configuration incomplète ou bot injoignable
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")

    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)

    result = {"message": None, "error": None}
    bot_ready = asyncio.Event()

    @bot.event
    async def on_ready():
        try:
            guild = bot.get_guild(guild_id)
            # Salon, ou fil d'un forum (un fil archivé n'est pas en cache : on le demande)
            channel = guild.get_channel_or_thread(int(channel_id)) if guild else None
            if guild and not channel:
                try:
                    channel = await guild.fetch_channel(int(channel_id))
                except (discord.NotFound, discord.Forbidden):
                    channel = None
            if channel:
                try:
                    result["message"] = _message_data(await channel.fetch_message(int(message_id)))
                except discord.NotFound:
                    result["message"] = None
        except Exception as e:
            result["error"] = e
        finally:
            bot_ready.set()

    bot_task = asyncio.create_task(bot.start(token))
    try:
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")
    finally:
        await bot.close()
        if not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass

    if result["error"]:
        raise ValueError(f"Lecture du message Discord impossible : {result['error']}")
    return result["message"]

async def send_channel_message(channel_id: str, content: str | None = None, embed: dict | None = None) -> bool:
    """
    Publie un message dans un salon Discord (annonces : guerres…), en texte et/ou en embed (dictionnaire au format de
    l'API Discord, voir services/annonces.py).

    Returns:
        bool: True si le message a été envoyé
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")

    intents = discord.Intents.default()
    bot = commands.Bot(command_prefix="!", intents=intents)
    result = {"sent": False}
    bot_ready = asyncio.Event()

    @bot.event
    async def on_ready():
        try:
            guild = bot.get_guild(guild_id)
            channel = guild.get_channel(int(channel_id)) if guild else None
            if channel:
                # Limite Discord : 2000 caractères par message
                await channel.send(content=content[:2000] if content else None,
                                   embed=discord.Embed.from_dict(embed) if embed else None)
                result["sent"] = True
            else:
                print(f"Avertissement: Salon d'annonces Discord {channel_id} non trouvé")
        except Exception as e:
            print(f"Erreur lors de l'envoi du message Discord: {e}")
        finally:
            bot_ready.set()

    bot_task = asyncio.create_task(bot.start(token))
    try:
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")
    finally:
        await bot.close()
        if not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    return result["sent"]

async def update_channel_name(channel_id: str, new_name: str) -> bool:
    """
    Met à jour le nom d'un salon Discord.
    
    Args:
        channel_id: L'ID du salon à renommer
        new_name: Le nouveau nom du salon
    
    Returns:
        bool: True si la mise à jour a réussi, False sinon
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")
    
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    success = False
    bot_ready = asyncio.Event()
    
    @bot.event
    async def on_ready():
        nonlocal success
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            
            channel = guild.get_channel(int(channel_id))
            if channel:
                await channel.edit(name=new_name)
                success = True
            else:
                print(f"Avertissement: Salon Discord {channel_id} non trouvé")
                success = False
        except Exception as e:
            print(f"Erreur: {e}")
            success = False
        finally:
            bot_ready.set()
    
    bot_task = None
    try:
        # Lancer le bot et attendre qu'il soit prêt
        bot_task = asyncio.create_task(bot.start(token))
        
        # Attendre avec timeout
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")

    except Exception as e:
        print(f"Erreur mise à jour nom salon Discord: {e}")
        success = False
    finally:
        await bot.close()
        if bot_task and not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    
    return success

async def update_channel_description(channel_id: str, new_description: str) -> bool:
    """
    Met à jour la description d'un salon Discord.
    
    Args:
        channel_id: L'ID du salon à mettre à jour
        new_description: La nouvelle description du salon
    
    Returns:
        bool: True si la mise à jour a réussi, False sinon
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")
    
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    success = False
    bot_ready = asyncio.Event()
    
    @bot.event
    async def on_ready():
        nonlocal success
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            
            channel = guild.get_channel(int(channel_id))
            if channel:
                await channel.edit(topic=new_description)
                success = True
            else:
                print(f"Avertissement: Salon Discord {channel_id} non trouvé")
                success = False
        except Exception as e:
            print(f"Erreur: {e}")
            success = False
        finally:
            bot_ready.set()
    
    bot_task = None
    try:
        # Lancer le bot et attendre qu'il soit prêt
        bot_task = asyncio.create_task(bot.start(token))
        
        # Attendre avec timeout
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")

    except Exception as e:
        print(f"Erreur mise à jour description salon Discord: {e}")
        success = False
    finally:
        await bot.close()
        if bot_task and not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
    
    return success

async def _guild_action(action):
    """
    Connecte un bot le temps d'exécuter action(guild) sur le serveur configuré, puis le déconnecte.

    Returns:
        Le résultat de action(guild)
    Raises:
        ValueError: Configuration incomplète, bot injoignable ou échec de l'action
    """
    token = utils.PLATFORMS.get('discord', {}).get('token')
    guild_id = utils.PLATFORMS.get('discord', {}).get('guild_id')
    if not token or not guild_id:
        raise ValueError("Configuration Discord incomplète")

    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    result = {"value": None, "error": None}
    bot_ready = asyncio.Event()

    @bot.event
    async def on_ready():
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                raise ValueError(f"Serveur Discord avec l'ID {guild_id} non trouvé")
            result["value"] = await action(guild)
        except Exception as e:
            result["error"] = e
        finally:
            bot_ready.set()

    bot_task = asyncio.create_task(bot.start(token))
    try:
        try:
            await asyncio.wait_for(bot_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            raise ValueError("Timeout: bot Discord n'a pas pu se connecter")
    finally:
        await bot.close()
        if not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass

    if result["error"]:
        raise ValueError(f"Action Discord impossible : {result['error']}")
    return result["value"]

async def get_channel_info(channel_id: str) -> dict | None:
    """Salon du serveur : { id, name, category_id, type } (type « text » pour un salon textuel), ou None s'il n'y est pas."""
    async def action(guild):
        channel = guild.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await guild.fetch_channel(int(channel_id))
            except discord.NotFound:
                return None
        return {
            "id": str(channel.id),
            "name": channel.name,
            "category_id": str(channel.category_id) if getattr(channel, "category_id", None) else None,
            "type": "text" if isinstance(channel, discord.TextChannel) else str(channel.type),
        }
    return await _guild_action(action)

def _fil_data(thread) -> dict:
    # Fil d'un forum sérialisé pour l'API (salons lus par la bibliothèque)
    return {
        "id": str(thread.id),
        "name": thread.name,
        "created_at": thread.created_at.isoformat() if thread.created_at else None,
        # Dernier message : son identifiant Discord donne sa date (fils triés du plus récent au plus ancien)
        "last_message_id": str(thread.last_message_id) if thread.last_message_id else None,
        # Discord ne compte pas le message d'ouverture d'un fil : on l'ajoute
        "message_count": (thread.message_count or 0) + 1,
        "archived": thread.archived,
        "locked": thread.locked,
        "tags": [tag.name for tag in getattr(thread, "applied_tags", [])],
    }

async def get_forum_threads(channel_id: str) -> list | None:
    """
    Fils d'un forum du serveur, ouverts et archivés, du plus récemment actif au plus ancien.

    Returns:
        list: [{ id, name, created_at, last_message_id, message_count, archived, locked, tags }] ; None si le salon
        n'est pas un forum du serveur ; "sans_acces" si le bot ne peut pas voir le forum ou lire son historique
    Raises:
        ValueError: Configuration incomplète ou bot injoignable
    """
    async def action(guild):
        forum = guild.get_channel(int(channel_id))
        if forum is None:
            try:
                forum = await guild.fetch_channel(int(channel_id))
            except discord.NotFound:
                return None
        if not isinstance(forum, discord.ForumChannel):
            return None
        # Sans ces droits, Discord refuse la liste des fils archivés (403 Missing Access)
        permissions = forum.permissions_for(guild.me)
        if not (permissions.view_channel and permissions.read_message_history):
            return "sans_acces"
        fils = {thread.id: thread for thread in forum.threads}
        async for thread in forum.archived_threads(limit=None):
            fils.setdefault(thread.id, thread)
        return sorted((_fil_data(thread) for thread in fils.values()), key=lambda fil: int(fil["last_message_id"] or fil["id"]), reverse=True)
    return await _guild_action(action)

async def move_channel(channel_id: str, category_id: int) -> bool:
    """Range un salon dans une catégorie du serveur ; False si le salon ou la catégorie n'existe pas."""
    async def action(guild):
        channel = guild.get_channel(int(channel_id))
        category = guild.get_channel(int(category_id))
        if channel is None or not isinstance(category, discord.CategoryChannel):
            return False
        await channel.edit(category=category)
        return True
    return await _guild_action(action)

async def _scheduled_event(guild, event_id: str):
    return guild.get_scheduled_event(int(event_id)) or await guild.fetch_scheduled_event(int(event_id))

async def create_scheduled_event(name: str, start_time, end_time, location: str, description: str = "") -> str:
    """
    Crée un événement programmé du serveur (calendrier RP), de type « lieu externe ».
    Discord exige pour ce type une fin et un lieu ; les dates doivent porter un fuseau horaire.

    Returns:
        str: L'ID de l'événement Discord
    """
    async def action(guild):
        event = await guild.create_scheduled_event(
            name=name[:100], start_time=start_time, end_time=end_time,
            entity_type=discord.EntityType.external, privacy_level=discord.PrivacyLevel.guild_only,
            location=location[:100], description=(description or "")[:1000],
        )
        return str(event.id)
    return await _guild_action(action)

async def edit_scheduled_event(event_id: str, name: str, start_time, end_time, location: str, description: str = "") -> bool:
    """Met à jour un événement programmé ; False s'il n'existe plus sur Discord."""
    async def action(guild):
        try:
            event = await _scheduled_event(guild, event_id)
        except discord.NotFound:
            return False
        await event.edit(
            name=name[:100], start_time=start_time, end_time=end_time,
            entity_type=discord.EntityType.external, location=location[:100], description=(description or "")[:1000],
        )
        return True
    return await _guild_action(action)

async def delete_scheduled_event(event_id: str) -> bool:
    """Supprime un événement programmé (annulation) ; False s'il n'existait plus."""
    async def action(guild):
        try:
            event = await _scheduled_event(guild, event_id)
        except discord.NotFound:
            return False
        await event.delete()
        return True
    return await _guild_action(action)
