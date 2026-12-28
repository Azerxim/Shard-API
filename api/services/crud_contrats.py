"""
Quêtes et contrats entre joueurs : escorte, construction, livraison… contre des tetras.

ouvert -> en_cours (un joueur l'accepte) -> a_confirmer (il l'annonce fait) -> rempli (l'auteur confirme).
- L'auteur modifie un contrat tant qu'il est ouvert, et l'annule tant qu'il n'est pas rempli (motif obligatoire une fois
  accepté). Il renvoie au travail un contrat annoncé fait, avec un motif.
- Le preneur peut abandonner : le contrat redevient ouvert.
- Le paiement se fait en jeu : le site ne tient aucun compte, il garde la trace de l'accord. Un modérateur RP peut
  annuler un contrat.
- Un contrat peut répondre à une petite annonce (annonce_id) : tout joueur en propose un, sauf ses dirigeants, à qui il
  s'adresse. Eux seuls l'acceptent ou le refusent ; avant cela, il n'est vu que d'eux, de l'auteur et des modérateurs
  RP. L'annonce « offre » : l'auteur paie, comme d'habitude. L'annonce « cherche » : l'auteur livre et se fait payer
  (auteur_execute). Accepter conclut l'annonce et clôt ses autres propositions ; abandonné, il ne redevient pas ouvert.
- Hors annonce, l'auteur paie, sauf s'il propose de livrer lui-même (auteur_execute, ex. le surplus d'une ville).
- Une date limite RP passée empêche d'accepter le contrat, pas de le finir.
- Proposé, accepté, abandonné, rempli ou annulé, un contrat paraît dans le salon Discord « marches », sans les motifs. Une
  réponse à une annonce n'y paraît qu'une fois acceptée ; les étapes entre les deux joueurs (terminer, renvoyer) jamais.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..db import models
from . import annonces, crud, crud_historique, crud_notifications, temporalite
from .crud_conflits import _user_summary, is_moderateur

TYPES = {"escorte": "Escorte", "construction": "Construction", "livraison": "Livraison", "recherche": "Recherche", "autre": "Autre"}
ACTIFS = ("ouvert", "en_cours", "a_confirmer")
OUVERTS_MAX = 10        # par auteur
RECOMPENSE_MAX = 1_000_000
CLOS_AFFICHES = 50


def _personnage(db: Session, user, ID) -> int | None:
    if not ID:
        return None
    personnage = db.get(models.Personnages, ID)
    if not personnage or personnage.user_id != user.id:
        raise HTTPException(status_code=400, detail="Choisissez l'un de vos personnages")
    return personnage.id

def _partie(db: Session, userID: int | None, personnageID: int | None) -> dict | None:
    if not userID:
        return None
    personnage = db.get(models.Personnages, personnageID) if personnageID else None
    return {"joueur": _user_summary(db, userID), "personnage": {"id": personnage.id, "name": personnage.name} if personnage else None}

def lien(contrat: models.Contrats) -> str:
    return f"/annonces-et-contrats#contrat-{contrat.id}"

def _expire(contrat: models.Contrats) -> bool:
    return bool(contrat.fin_rp and contrat.fin_rp < temporalite.date_rp_du_jour())

def _dirigeants_annonce(db: Session, contrat: models.Contrats) -> set[int]:
    annonce = db.get(models.AnnoncesCommerce, contrat.annonce_id) if contrat.annonce_id else None
    return crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id) if annonce else set()

def _visible(db: Session, user, contrat: models.Contrats) -> bool:
    """Une réponse à une annonce reste entre les deux côtés tant qu'elle n'a pas été acceptée."""
    if not contrat.annonce_id or contrat.pris_at:
        return True
    return bool(user and not user.is_disabled and (contrat.auteur_id == user.id or is_moderateur(user) or user.id in _dirigeants_annonce(db, contrat)))

def _annonce(db: Session, contrat: models.Contrats) -> dict | None:
    from . import annonces_commerce  # import local : les annonces importent ce module
    annonce = db.get(models.AnnoncesCommerce, contrat.annonce_id) if contrat.annonce_id else None
    return annonces_commerce.resume(db, annonce) if annonce else None

def _annoncer_discord(db: Session, contrat: models.Contrats, titre: str, phrase: str, gris: bool = False, details: bool = False):
    """Salon Discord « marches » ; seulement ce que tout visiteur lit sur le site."""
    from .score_rp.service import prix_texte  # import local : le score RP importe d'autres domaines
    if not _visible(db, None, contrat):
        return
    annonce = _annonce(db, contrat)
    ville = db.get(models.Villes, contrat.ville_id) if contrat.ville_id else None
    champs = [
        annonces.champ("Paiement", prix_texte(contrat.recompense_petits)),
        annonces.champ("En réponse à", f"{annonce['civilisation']['title']} {annonce['sens']} {annonce['nombre']} × {annonce['label']}" if annonce and annonce["civilisation"] else None),
    ]
    if details:
        champs += [
            annonces.champ("Type", TYPES.get(contrat.type, contrat.type)),
            annonces.champ("Ville", ville.title if ville and crud_historique.peut_voir(db, None, "ville", ville) else None),
            annonces.champ("Date limite", temporalite.date_rp_texte(contrat.fin_rp) if contrat.fin_rp else None),
            annonces.champ("Description", contrat.description, en_ligne=False),
        ]
    annonces.annoncer("marches", titre, phrase, lien(contrat), champs, annonces.GRIS if gris else None)

def _nom_partie(db: Session, userID: int | None, personnageID: int | None) -> str:
    personnage = db.get(models.Personnages, personnageID) if personnageID else None
    joueur = db.get(models.Users, userID) if userID else None
    return personnage.name if personnage else (joueur.full_name or joueur.username) if joueur else "Un joueur"

def _infos(db: Session, user, contrat: models.Contrats) -> dict:
    ville = db.get(models.Villes, contrat.ville_id) if contrat.ville_id else None
    connecte = bool(user and not user.is_disabled)
    auteur = connecte and contrat.auteur_id == user.id
    preneur = connecte and contrat.preneur_id == user.id
    executant, payeur = (auteur, preneur) if contrat.auteur_execute else (preneur, auteur)
    # Réponse à une annonce : seuls ses dirigeants y répondent
    destinataire = connecte and not auteur and (not contrat.annonce_id or user.id in _dirigeants_annonce(db, contrat))
    return {
        "id": contrat.id, "title": contrat.title, "description": contrat.description, "type": contrat.type,
        "type_label": TYPES.get(contrat.type, contrat.type), "recompense_petits": contrat.recompense_petits,
        "ville": {"id": ville.id, "title": ville.title} if ville and crud_historique.peut_voir(db, user, "ville", ville) else None,
        "fin_rp": contrat.fin_rp.isoformat() if contrat.fin_rp else None, "fin_rp_texte": temporalite.date_rp_texte(contrat.fin_rp),
        "expire": contrat.status == "ouvert" and _expire(contrat), "status": contrat.status, "note": contrat.note,
        "auteur": _partie(db, contrat.auteur_id, contrat.auteur_personnage_id),
        "preneur": _partie(db, contrat.preneur_id, contrat.preneur_personnage_id),
        "created_at": contrat.created_at, "clos_at": contrat.clos_at,
        "annonce": _annonce(db, contrat), "auteur_execute": contrat.auteur_execute,
        "est_auteur": auteur, "est_preneur": preneur,
        "actions": [action for action, possible in {
            "accepter": destinataire and contrat.status == "ouvert" and not _expire(contrat),
            "refuser": destinataire and bool(contrat.annonce_id) and contrat.status == "ouvert",
            "terminer": executant and contrat.status == "en_cours",
            "abandonner": preneur and contrat.status in ("en_cours", "a_confirmer"),
            "confirmer": payeur and contrat.status == "a_confirmer",
            "renvoyer": payeur and contrat.status == "a_confirmer",
            "modifier": auteur and contrat.status == "ouvert",
            "annuler": contrat.status in ACTIFS and (auteur or is_moderateur(user)),
        }.items() if possible],
    }

def lister(db: Session, user) -> list:
    """Contrats en cours de vie, puis les derniers clos."""
    C = models.Contrats
    actifs = db.exec(select(C).where(col(C.status).in_(ACTIFS)).order_by(col(C.created_at).desc())).all()
    clos = db.exec(select(C).where(col(C.status).not_in(ACTIFS)).order_by(col(C.clos_at).desc()).limit(CLOS_AFFICHES)).all()
    return [_infos(db, user, c) for c in [*actifs, *clos] if _visible(db, user, c)]

def _proposition_de(db: Session, userID: int, annonceID: int):
    C = models.Contrats
    return db.exec(select(C).where(C.annonce_id == annonceID, C.auteur_id == userID, C.status == "ouvert")).first()

def propositions(db: Session, user, annonceID: int) -> dict:
    """Contrats proposés en réponse à une annonce, que voit ce joueur ; et s'il peut en proposer un (True pour un
    visiteur : le site lui demande de se connecter)."""
    C = models.Contrats
    lignes = db.exec(select(C).where(C.annonce_id == annonceID, C.status == "ouvert").order_by(C.id)).all()
    annonce = db.get(models.AnnoncesCommerce, annonceID)
    peut = not user or (user.id not in crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id) and not _proposition_de(db, user.id, annonceID))
    return {
        "contrats": [{"id": c.id, "title": c.title, "recompense_petits": c.recompense_petits, "auteur": _partie(db, c.auteur_id, c.auteur_personnage_id),
                      "sien": bool(user and c.auteur_id == user.id)} for c in lignes if _visible(db, user, c)],
        "peut_proposer_contrat": peut,
    }

def clore_propositions(db: Session, annonceID: int, motif: str, sauf: int | None = None):
    """L'annonce n'est plus ouverte : les contrats proposés en réponse sont clos et leurs auteurs prévenus."""
    C = models.Contrats
    closes = [c for c in db.exec(select(C).where(C.annonce_id == annonceID, C.status == "ouvert")).all() if c.id != sauf]
    for contrat in closes:
        contrat.status, contrat.note, contrat.clos_at = "annule", motif, dt.datetime.now()
        db.add(contrat)
    db.commit()
    for contrat in closes:
        crud_notifications.notifier(db, {contrat.auteur_id}, "contrat", "Contrat clos sans suite", f"« {contrat.title} » : {motif}", lien(contrat))

def _require(db: Session, ID: int) -> models.Contrats:
    contrat = db.get(models.Contrats, ID)
    if not contrat:
        raise HTTPException(status_code=404, detail="Le contrat n'existe pas")
    return contrat

def _remplir(db: Session, user, contrat: models.Contrats, body: dict):
    title, description = (body.get("title") or "").strip(), (body.get("description") or "").strip()
    if not title or len(title) > 120:
        raise HTTPException(status_code=400, detail="Donnez un titre au contrat, de 120 caractères au plus")
    if not description or len(description) > 2000:
        raise HTTPException(status_code=400, detail="Décrivez ce qui est demandé, en 2 000 caractères au plus")
    if body.get("type") not in TYPES:
        raise HTTPException(status_code=400, detail="Choisissez le type de contrat")
    recompense = body.get("recompense_petits")
    if not isinstance(recompense, int) or not 1 <= recompense <= RECOMPENSE_MAX:
        raise HTTPException(status_code=400, detail="Indiquez une récompense en tetras")
    fin = None
    if body.get("fin_rp"):
        try:
            fin = dt.date.fromisoformat(body["fin_rp"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Date RP invalide")
        if fin < temporalite.date_rp_du_jour():
            raise HTTPException(status_code=400, detail="La date limite est déjà passée dans le RP")
    ville = crud.get_ville_by_id(db, body["ville_id"]) if body.get("ville_id") else None
    if body.get("ville_id") and (not ville or not crud_historique.peut_voir(db, user, "ville", ville)):
        raise HTTPException(status_code=400, detail="La ville n'existe pas")
    contrat.title, contrat.description, contrat.type = title, description, body["type"]
    contrat.recompense_petits, contrat.fin_rp, contrat.ville_id = recompense, fin, ville.id if ville else None
    contrat.auteur_personnage_id = _personnage(db, user, body.get("personnage_id"))

def proposer(db: Session, user, body: dict) -> dict:
    C = models.Contrats
    if len(db.exec(select(C.id).where(C.auteur_id == user.id, C.status == "ouvert")).all()) >= OUVERTS_MAX:
        raise HTTPException(status_code=400, detail=f"Vous avez déjà {OUVERTS_MAX} contrats ouverts")
    contrat = C(title="", description="", recompense_petits=0, auteur_id=user.id, auteur_execute=bool(body.get("auteur_execute")))
    dirigeants = set()
    if body.get("annonce_id"):
        from . import annonces_commerce
        annonce = annonces_commerce.annonce_ouverte(db, body["annonce_id"])
        dirigeants = crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id)
        if user.id in dirigeants:
            raise HTTPException(status_code=400, detail="C'est l'annonce de votre civilisation")
        if _proposition_de(db, user.id, annonce.id):
            raise HTTPException(status_code=400, detail="Vous avez déjà proposé un contrat pour cette annonce : modifiez-le")
        contrat.annonce_id, contrat.auteur_execute = annonce.id, annonce.sens == "cherche"
    _remplir(db, user, contrat, body)
    db.add(contrat)
    db.commit()
    db.refresh(contrat)
    _annoncer_discord(db, contrat, "📜 Nouveau contrat", f"**{_nom_partie(db, contrat.auteur_id, contrat.auteur_personnage_id)}** "
                      f"{'propose ses services' if contrat.auteur_execute else 'propose un contrat'} : **{contrat.title}**.", details=True)
    if dirigeants:
        crud_notifications.notifier(db, dirigeants, "contrat", f"{user.full_name or user.username} répond à votre annonce par un contrat",
                                    f"« {contrat.title} » : à accepter ou à refuser.", lien(contrat), sauf=user.id)
    return _infos(db, user, contrat)

def modifier(db: Session, user, ID: int, body: dict) -> dict:
    contrat = _require(db, ID)
    if contrat.auteur_id != user.id:
        raise HTTPException(status_code=403, detail="Seul l'auteur modifie son contrat")
    if contrat.status != "ouvert":
        raise HTTPException(status_code=400, detail="Un contrat accepté ne se modifie plus")
    _remplir(db, user, contrat, body)
    db.add(contrat)
    db.commit()
    return _infos(db, user, contrat)

def agir(db: Session, user, ID: int, action: str, body: dict) -> dict:
    contrat = _require(db, ID)
    if action not in ("accepter", "refuser", "terminer", "abandonner", "confirmer", "renvoyer", "annuler"):
        raise HTTPException(status_code=404, detail="Action inconnue")
    if action not in _infos(db, user, contrat)["actions"]:
        raise HTTPException(status_code=400, detail="Cette action n'est pas possible sur ce contrat : il a peut-être changé entre-temps")
    motif = (body.get("motif") or "").strip()[:300] or None
    if not motif and (action == "renvoyer" or (action == "annuler" and contrat.status != "ouvert")):
        raise HTTPException(status_code=400, detail="Expliquez pourquoi")
    nom = user.full_name or user.username
    preneurID, destinataires, titre = contrat.preneur_id, {contrat.auteur_id}, ""
    preneur = _nom_partie(db, preneurID, contrat.preneur_personnage_id)
    executantID, payeurID = (contrat.auteur_id, preneurID) if contrat.auteur_execute else (preneurID, contrat.auteur_id)
    if action == "accepter":
        personnageID = _personnage(db, user, body.get("personnage_id"))
        # Le premier arrivé : la condition sur l'état évite deux preneurs
        from sqlalchemy import update
        pris = db.exec(update(models.Contrats).where(models.Contrats.id == ID, models.Contrats.status == "ouvert").values(
            status="en_cours", preneur_id=user.id, preneur_personnage_id=personnageID, pris_at=dt.datetime.now(), note=None))
        db.commit()
        if not pris.rowcount:
            raise HTTPException(status_code=400, detail="Un autre joueur vient d'accepter ce contrat")
        db.refresh(contrat)
        titre = f"{nom} accepte votre contrat"
        if contrat.annonce_id:
            from . import annonces_commerce
            annonces_commerce.pourvoir(db, contrat.annonce_id)
            clore_propositions(db, contrat.annonce_id, "Un autre contrat a été accepté pour cette annonce", sauf=contrat.id)
    elif action == "refuser":
        contrat.status, contrat.note, contrat.clos_at, titre = "annule", motif, dt.datetime.now(), f"{nom} refuse votre contrat"
    elif action == "terminer":
        contrat.status, contrat.note, titre = "a_confirmer", None, f"{nom} annonce avoir rempli votre contrat"
        destinataires = {payeurID}
    elif action == "abandonner" and contrat.annonce_id:
        # L'annonce est conclue : personne d'autre ne peut le reprendre
        contrat.status, contrat.note, contrat.clos_at, titre = "annule", motif, dt.datetime.now(), f"{nom} abandonne votre contrat"
    elif action == "abandonner":
        contrat.status, contrat.note, titre = "ouvert", motif, f"{nom} abandonne votre contrat"
        contrat.preneur_id = contrat.preneur_personnage_id = contrat.pris_at = None
    elif action == "confirmer":
        contrat.status, contrat.note, contrat.clos_at = "rempli", None, dt.datetime.now()
        titre, destinataires = "Contrat rempli : réclamez votre récompense en jeu", {executantID}
    elif action == "renvoyer":
        contrat.status, contrat.note, titre, destinataires = "en_cours", motif, "Votre contrat n'est pas encore rempli", {executantID}
    else:
        contrat.status, contrat.note, contrat.clos_at = "annule", motif, dt.datetime.now()
        titre, destinataires = "Contrat annulé", {preneurID, contrat.auteur_id}
    db.add(contrat)
    db.commit()
    if action == "accepter":
        _annoncer_discord(db, contrat, "📜 Contrat accepté", f"**{_nom_partie(db, contrat.preneur_id, contrat.preneur_personnage_id)}** accepte le contrat **{contrat.title}**.")
    elif action == "abandonner":
        suite = "il est de nouveau ouvert" if contrat.status == "ouvert" else "il est clos"
        _annoncer_discord(db, contrat, "📜 Contrat abandonné", f"**{preneur}** abandonne le contrat **{contrat.title}** : {suite}.", gris=True)
    elif action == "confirmer":
        _annoncer_discord(db, contrat, "📜 Contrat rempli", f"Le contrat **{contrat.title}** est rempli.")
    elif action == "annuler":
        _annoncer_discord(db, contrat, "📜 Contrat annulé", f"Le contrat **{contrat.title}** est annulé.", gris=True)
    crud_notifications.notifier(db, destinataires, "contrat", titre, f"« {contrat.title} »{f' : {motif}' if motif else ''}",
                                lien(contrat), sauf=user.id)
    return _infos(db, user, contrat)
