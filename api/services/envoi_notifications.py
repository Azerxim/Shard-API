"""
Canaux des notifications : le site (cloche), Discord (message privé du bot) et le téléphone ou l'ordinateur (Web Push).

- Chaque joueur choisit ses canaux par famille (FAMILLES). Sans choix : le site, et ses appareils s'il en a abonné.
- Discord : il faut un compte Discord lié, un bot configuré, et que le joueur accepte les messages du serveur.
- Web Push : clés VAPID créées au premier usage (table pushcles). L'adresse d'envoi vient du navigateur : seuls les
  services connus (HOTES_PUSH) sont acceptés, pour que l'API n'appelle jamais une adresse choisie par un joueur. Un
  appareil désabonné (404 ou 410) est oublié.
- Envois en tâche de fond : ils ne bloquent ni ne font échouer la requête.
- Tests : avec SHARD_FAKE_DISCORD_ANNOUNCEMENTS, les deux canaux écrivent dans ce fichier (« channel » : mp:<uid Discord>
  ou push:<id de l'appareil>) au lieu d'envoyer.
"""
import base64
import json
import os
import threading
from urllib.parse import urlparse

import requests
from fastapi import HTTPException
from sqlmodel import Session, col, delete, select

from ..core import utils
from ..db import models

FAMILLES = {
    "conflits": {"label": "Guerres", "aide": "Appels aux armes, début et fin d'une guerre, mercenaires, occupations", "types": ("appel", "guerre", "mercenaires", "occupation")},
    "royaume": {"label": "Mes civilisations et religions", "aide": "Adhésions, élections, connexions entre villes, monuments", "types": ("civilisation", "election", "connexion", "monument")},
    "echanges": {"label": "Commerce et contrats", "aide": "Cessions, petites annonces, contrats, sources confiées", "types": ("commerce", "annonce", "contrat")},
    "diplomatie": {"label": "Invitations et secrets", "aide": "Alliances, liens de parenté, pactes, révélations, co-auteurs", "types": ("invitation", "lien", "lecture", "revelation", "coauteur")},
    "moderation": {"label": "Modération et décisions", "aide": "Décisions rendues sur vos demandes ; dossiers à traiter pour les modérateurs", "types": ("decision", "moderation")},
    "suivis": {"label": "Fiches suivies", "aide": "Ce qui arrive aux fiches, journaux et recueils que vous suivez", "types": ("suivi",)},
    "autres": {"label": "Événements et reste", "aide": "Événements annulés, personnages, tout le reste", "types": ()},
}
CANAUX = ("site", "discord", "telephone")
DEFAUT = {"site": True, "discord": False, "telephone": True}
HOTES_PUSH = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
SUFFIXES_PUSH = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")
APPAREILS_MAX = 10
_verrou_cles = threading.Lock()


def famille(type_: str) -> str:
    return next((cle for cle, f in FAMILLES.items() if type_ in f["types"]), "autres")

def _simulation(canal: str, texte: str) -> bool:
    fichier = os.environ.get("SHARD_FAKE_DISCORD_ANNOUNCEMENTS")
    if not fichier:
        return False
    with open(fichier, "a", encoding="utf-8") as f:
        f.write(json.dumps({"channel": canal, "content": texte, "embed": None}, ensure_ascii=False) + "\n")
    return True

def _site() -> str:
    site = ((utils.PLATFORMS or {}).get("discord") or {}).get("site_url")
    return str(site or "https://tetrago.fr").rstrip("/")


#region Clés et appareils

def cles(db: Session) -> models.PushCles:
    existantes = db.exec(select(models.PushCles)).first()
    if existantes:
        return existantes
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with _verrou_cles:
        existantes = db.exec(select(models.PushCles)).first()
        if existantes:
            return existantes
        cle = ec.generate_private_key(ec.SECP256R1())
        b64 = lambda octets: base64.urlsafe_b64encode(octets).rstrip(b"=").decode()  # noqa: E731
        nouvelles = models.PushCles(
            publique=b64(cle.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
            privee=b64(cle.private_numbers().private_value.to_bytes(32, "big")),
        )
        db.add(nouvelles)
        db.commit()
        db.refresh(nouvelles)
        return nouvelles

def _hote_connu(endpoint: str) -> bool:
    try:
        url = urlparse(endpoint)
        hote, port = url.hostname or "", url.port
    except ValueError:
        return False
    return url.scheme == "https" and port in (None, 443) and not url.username and (hote in HOTES_PUSH or hote.endswith(SUFFIXES_PUSH))

def abonner_appareil(db: Session, user, body: dict) -> dict:
    endpoint = str(body.get("endpoint") or "")
    if len(endpoint) > 2000 or not _hote_connu(endpoint):
        raise HTTPException(status_code=400, detail="Ce navigateur utilise un service de notifications que le site ne connaît pas")
    try:
        point = base64.urlsafe_b64decode(body["p256dh"] + "==")
        secret = base64.urlsafe_b64decode(body["auth"] + "==")
    except (KeyError, TypeError, ValueError):
        point = secret = b""
    if len(point) != 65 or len(secret) != 16:
        raise HTTPException(status_code=400, detail="Abonnement du navigateur illisible")
    P = models.PushAppareils
    # Un navigateur partagé suit le dernier joueur connecté
    appareil = db.exec(select(P).where(P.endpoint == endpoint)).first() or P(user_id=user.id, endpoint=endpoint, p256dh="", auth="")
    appareil.user_id, appareil.p256dh, appareil.auth = user.id, body["p256dh"], body["auth"]
    appareil.nom = (str(body.get("nom") or "").strip() or None) and str(body["nom"]).strip()[:60]
    db.add(appareil)
    db.commit()
    for ancien in db.exec(select(P).where(P.user_id == user.id).order_by(col(P.id).desc()).offset(APPAREILS_MAX)).all():
        db.delete(ancien)
    db.commit()
    return appareils(db, user)

def retirer_appareil(db: Session, user, ID: int | None = None, endpoint: str | None = None) -> dict:
    P = models.PushAppareils
    condition = P.id == ID if ID is not None else P.endpoint == (endpoint or "")
    for appareil in db.exec(select(P).where(P.user_id == user.id, condition)).all():
        db.delete(appareil)
    db.commit()
    return appareils(db, user)

def appareils(db: Session, user) -> list:
    P = models.PushAppareils
    return [{"id": a.id, "nom": a.nom or "Navigateur", "created_at": a.created_at, "endpoint": a.endpoint}
            for a in db.exec(select(P).where(P.user_id == user.id).order_by(P.id)).all()]

#endregion
#region Préférences

def preferences(db: Session, user) -> dict:
    N = models.NotificationPreferences
    lignes = {p.famille: p for p in db.exec(select(N).where(N.user_id == user.id)).all()}
    U = models.UserPlatforms
    lie = db.exec(select(U.id).where(U.user_id == user.id, U.platform == "discord")).first() is not None
    return {
        "familles": [{"famille": cle, "label": f["label"], "aide": f["aide"],
                      **{canal: getattr(lignes[cle], canal) if cle in lignes else DEFAUT[canal] for canal in CANAUX}}
                     for cle, f in FAMILLES.items()],
        "discord_lie": lie,
        "appareils": appareils(db, user),
        "cle_publique": cles(db).publique,
    }

def choisir(db: Session, user, cle: str, canaux: dict) -> dict:
    if cle not in FAMILLES:
        raise HTTPException(status_code=404, detail="Famille de notifications inconnue")
    N = models.NotificationPreferences
    ligne = db.exec(select(N).where(N.user_id == user.id, N.famille == cle)).first() or N(user_id=user.id, famille=cle, **DEFAUT)
    for canal in CANAUX:
        if canaux.get(canal) is not None:
            setattr(ligne, canal, bool(canaux[canal]))
    db.add(ligne)
    db.commit()
    return preferences(db, user)

#endregion
#region Envoi

def _envoyer_discord(uid: str, texte: str):
    if _simulation(f"mp:{uid}", texte):
        return
    jeton = ((utils.PLATFORMS or {}).get("discord") or {}).get("token")
    if not jeton:
        return
    entetes = {"Authorization": f"Bot {jeton}"}
    salon = requests.post("https://discord.com/api/v10/users/@me/channels", json={"recipient_id": uid}, headers=entetes, timeout=10)
    if not salon.ok:
        return
    # Aucune mention : le texte vient des joueurs
    requests.post(f"https://discord.com/api/v10/channels/{salon.json()['id']}/messages",
                  json={"content": texte[:1900], "allowed_mentions": {"parse": []}}, headers=entetes, timeout=10)

def _envoyer_push(appareil: dict, charge: str, privee: str) -> bool:
    """False quand l'appareil n'est plus abonné."""
    if _simulation(f"push:{appareil['id']}", charge):
        return True
    from pywebpush import WebPushException, webpush
    try:
        webpush({"endpoint": appareil["endpoint"], "keys": {"p256dh": appareil["p256dh"], "auth": appareil["auth"]}}, charge,
                vapid_private_key=privee, vapid_claims={"sub": _site()}, ttl=86400, timeout=10)
    except WebPushException as erreur:
        if erreur.response is not None and erreur.response.status_code in (404, 410):
            return False
        print(f"Notification push non envoyée : {erreur}")
    return True

def _tout_envoyer(discord: list, push: list, texte: str, charge: str, privee: str | None):
    for uid in discord:
        try:
            _envoyer_discord(uid, texte)
        except Exception as erreur:
            print(f"Message privé Discord non envoyé : {type(erreur).__name__}")
    perdus = []
    for appareil in push:
        try:
            if not _envoyer_push(appareil, charge, privee):
                perdus.append(appareil["id"])
        except Exception as erreur:
            print(f"Notification push non envoyée : {type(erreur).__name__}")
    if perdus:
        from ..db.database import engine
        with Session(engine) as db:
            db.exec(delete(models.PushAppareils).where(col(models.PushAppareils.id).in_(perdus)))
            db.commit()

def distribuer(db: Session, ids, type_: str, title: str, text: str | None, link: str | None) -> set[int]:
    """Envoie sur Discord et sur les appareils des joueurs qui l'ont choisi ; renvoie ceux qui la veulent sur le site."""
    ids = set(ids)
    N = models.NotificationPreferences
    choix = {p.user_id: p for p in db.exec(select(N).where(N.famille == famille(type_), col(N.user_id).in_(ids))).all()}
    veut = lambda userID, canal: getattr(choix[userID], canal) if userID in choix else DEFAUT[canal]  # noqa: E731
    sur_discord, sur_push = [i for i in ids if veut(i, "discord")], [i for i in ids if veut(i, "telephone")]
    U, P = models.UserPlatforms, models.PushAppareils
    uids = db.exec(select(U.uid).where(U.platform == "discord", col(U.user_id).in_(sur_discord))).all() if sur_discord else []
    push = [{"id": a.id, "endpoint": a.endpoint, "p256dh": a.p256dh, "auth": a.auth}
            for a in db.exec(select(P).where(col(P.user_id).in_(sur_push))).all()] if sur_push else []
    if uids or push:
        adresse = f"{_site()}{link}" if link else None
        texte = "\n".join(ligne for ligne in (f"**{title}**", text, adresse) if ligne)
        charge = json.dumps({"title": title[:200], "body": (text or "")[:500], "link": link or "/"}, ensure_ascii=False)
        arguments = (list(uids), push, texte, charge, cles(db).privee if push else None)
        if os.environ.get("SHARD_FAKE_DISCORD_ANNOUNCEMENTS"):
            _tout_envoyer(*arguments)
        else:
            threading.Thread(target=_tout_envoyer, args=arguments, daemon=True).start()
    return {i for i in ids if veut(i, "site")}

#endregion
