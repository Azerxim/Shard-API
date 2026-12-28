"""
Petites annonces entre civilisations : « cherche 4 pains », « offre 6 fers » (items de l'inventaire du score RP).

- Publiées par les dirigeants d'une civilisation publique, lisibles par tous, ouvertes DUREE jours réels.
- Tout joueur y répond par un message, et ses dirigeants sont prévenus : en son nom (sauf eux), ou au nom d'une autre
  civilisation qu'il dirige, même s'il dirige aussi celle de l'annonce (message facultatif, la cession devient alors possible). Répondre à nouveau remplace le message.
- Ses dirigeants la modifient tant qu'elle est ouverte ; une fois qu'on y a répondu, son sens et son item ne changent plus.
- Tout joueur, sauf ses dirigeants, peut aussi y répondre en proposant un contrat payé en tetras (crud_contrats.py),
  sans liaison commerciale. Le contrat accepté conclut l'annonce ; l'annonce retirée ou conclue clôt les autres.
- La cession elle-même garde ses règles (liaison commerciale, items libres, date de fin). C'est toujours celle qui cède
  qui la fait : l'annonceur pour une offre, l'intéressé pour une demande. Une cession faite depuis l'annonce la conclut.
- Publiée, modifiée ou retirée, l'annonce paraît dans le salon Discord « marches ». Les réponses, privées, n'y sont pas ;
  conclue, c'est la cession ou le contrat qui y paraît.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..db import models
from . import annonces, crud, crud_contrats, crud_notifications
from .crud_conflits import _user_summary, is_moderateur
from .score_rp import catalogue as cat, service

DUREE = dt.timedelta(days=14)
OUVERTES_MAX = 10       # par civilisation
MESSAGE_MAX = 300
NOMBRE_MAX = service.CESSION_MAX
SENS = {"cherche": "cherche", "offre": "offre"}


def _reponses(db: Session, annonceID: int):
    R = models.AnnoncesReponses
    return db.exec(select(R).where(R.annonce_id == annonceID).order_by(R.id)).all()

def _texte(annonce: models.AnnoncesCommerce) -> str:
    prix = f", prix de départ : {service.prix_texte(annonce.prix_petits)}" if annonce.prix_petits else ""
    return f"{SENS[annonce.sens]} {annonce.nombre} × {service.label_item(annonce.item)}{prix}"

def _annoncer_discord(db: Session, annonce: models.AnnoncesCommerce, titre: str, retiree: bool = False):
    """Salon Discord « marches » ; rien pour une civilisation privée, dont les annonces ne se lisent pas sur le site."""
    civilisation = crud.get_civilisation_by_id(db, annonce.civilisation_id)
    if not civilisation or civilisation.is_public is False:
        return
    champs = [] if retiree else [
        annonces.champ("Prix de départ", service.prix_texte(annonce.prix_petits) if annonce.prix_petits else None),
        annonces.champ("Ouverte jusqu'au", annonce.expire_at.strftime("%d/%m/%Y")),
        annonces.champ("Message", annonce.message, en_ligne=False),
    ]
    annonces.annoncer("marches", titre, f"**{civilisation.title}** {SENS[annonce.sens]} **{annonce.nombre} × {service.label_item(annonce.item)}**.",
                      "/annonces-et-contrats" if retiree else f"/annonces-et-contrats#annonce-{annonce.id}", champs, annonces.GRIS if retiree else None)

def _dirige(db: Session, user, annonce: models.AnnoncesCommerce) -> bool:
    return user.id in crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id)

def _infos(db: Session, user, annonce: models.AnnoncesCommerce) -> dict:
    gere = service.peut_modifier(db, user, annonce.civilisation_id)
    reponses = []
    for r in _reponses(db, annonce.id):
        # Les réponses ne sont montrées qu'aux deux côtés
        if r.civilisation_id is None:
            sienne = bool(user and r.created_by == user.id)
            if gere or sienne:
                reponses.append({"id": r.id, "message": r.message, "civilisation": None, "joueur": _user_summary(db, r.created_by), "sienne": sienne, "peut_ceder": False})
            continue
        sienne = service.peut_modifier(db, user, r.civilisation_id)
        civilisation = service._civilisation_courte(db, r.civilisation_id)
        if civilisation and (gere or sienne):
            cedant, acheteur = (annonce.civilisation_id, r.civilisation_id) if annonce.sens == "offre" else (r.civilisation_id, annonce.civilisation_id)
            reponses.append({"id": r.id, "message": r.message, "joueur": None, "civilisation": civilisation, "cedant_id": cedant, "acheteur_id": acheteur, "sienne": sienne,
                             "peut_ceder": gere if annonce.sens == "offre" else sienne})
    return {
        "id": annonce.id, "sens": annonce.sens, "item": annonce.item, "label": service.label_item(annonce.item),
        "genre": cat.genre_item(annonce.item), "nombre": annonce.nombre, "prix_petits": annonce.prix_petits, "message": annonce.message, "status": annonce.status,
        "civilisation": service._civilisation_courte(db, annonce.civilisation_id),
        "created_at": annonce.created_at, "expire_at": annonce.expire_at, "peut_gerer": gere, "reponses": reponses, "peut_repondre_soi": not user or not _dirige(db, user, annonce),
        **crud_contrats.propositions(db, user, annonce.id),
    }

def resume(db: Session, annonce: models.AnnoncesCommerce) -> dict:
    """L'annonce à laquelle répond un contrat."""
    return {"id": annonce.id, "sens": annonce.sens, "item": annonce.item, "label": service.label_item(annonce.item), "nombre": annonce.nombre, "prix_petits": annonce.prix_petits,
            "status": annonce.status, "civilisation": service._civilisation_courte(db, annonce.civilisation_id)}

def lister(db: Session, user) -> list:
    A, C = models.AnnoncesCommerce, models.Civilisations
    lignes = db.exec(select(A).where(A.status == "ouverte", A.expire_at > dt.datetime.now(), A.civilisation_id == C.id, C.is_public != False)  # noqa: E712
                     .order_by(col(A.created_at).desc())).all()
    return [_infos(db, user, a) for a in lignes]

def _require(db: Session, ID: int, ouverte: bool = True) -> models.AnnoncesCommerce:
    annonce = db.get(models.AnnoncesCommerce, ID)
    if not annonce:
        raise HTTPException(status_code=404, detail="L'annonce n'existe pas")
    if ouverte and (annonce.status != "ouverte" or annonce.expire_at <= dt.datetime.now()):
        raise HTTPException(status_code=400, detail="Cette annonce n'est plus ouverte")
    return annonce

def annonce_ouverte(db: Session, ID: int) -> models.AnnoncesCommerce:
    """Annonce lisible par tous, à laquelle on peut répondre."""
    annonce = _require(db, ID)
    civilisation = crud.get_civilisation_by_id(db, annonce.civilisation_id)
    if not civilisation or civilisation.is_public is False:
        raise HTTPException(status_code=404, detail="L'annonce n'existe pas")
    return annonce

def pourvoir(db: Session, ID: int):
    """Un contrat proposé en réponse vient d'être accepté."""
    annonce = db.get(models.AnnoncesCommerce, ID)
    if annonce and annonce.status == "ouverte":
        annonce.status = "conclue"
        db.add(annonce)
        db.commit()

def _civilisation(db: Session, user, ID):
    civilisation = crud.get_civilisation_by_id(db, ID) if ID else None
    if not civilisation:
        raise HTTPException(status_code=400, detail="Choisissez votre civilisation")
    if not service.peut_modifier(db, user, civilisation.id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants d'une civilisation parlent en son nom")
    if civilisation.is_public is False:
        raise HTTPException(status_code=400, detail="Une civilisation privée ne peut pas publier d'annonce ni y répondre")
    return civilisation

def _valeurs(body: dict, actuel: str | None = None) -> dict:
    """Champs vérifiés d'une annonce ; actuel : son item, gardé même s'il a été désactivé depuis."""
    if body.get("sens") not in SENS:
        raise HTTPException(status_code=400, detail="L'annonce cherche ou offre un item")
    if cat.genre_item(body.get("item")) is None:
        raise HTTPException(status_code=400, detail="Choisissez un item de l'inventaire")
    if body["item"] != actuel and not cat.item_actif(body["item"]):
        raise HTTPException(status_code=400, detail=f"{service.label_item(body['item'])} n'est pas disponible pour le moment")
    nombre = body.get("nombre")
    if not isinstance(nombre, int) or not 1 <= nombre <= NOMBRE_MAX:
        raise HTTPException(status_code=400, detail=f"Le nombre va de 1 à {NOMBRE_MAX}")
    message = (body.get("message") or "").strip() or None
    if message and len(message) > MESSAGE_MAX:
        raise HTTPException(status_code=400, detail=f"Le message ne dépasse pas {MESSAGE_MAX} caractères")
    return {"sens": body["sens"], "item": body["item"], "nombre": nombre, "prix_petits": service.lire_prix(body), "message": message}

def publier(db: Session, user, body: dict) -> dict:
    civilisation = _civilisation(db, user, body.get("civilisation_id"))
    valeurs = _valeurs(body)
    A = models.AnnoncesCommerce
    if len(db.exec(select(A.id).where(A.civilisation_id == civilisation.id, A.status == "ouverte", A.expire_at > dt.datetime.now())).all()) >= OUVERTES_MAX:
        raise HTTPException(status_code=400, detail=f"{civilisation.title} a déjà {OUVERTES_MAX} annonces ouvertes")
    annonce = A(civilisation_id=civilisation.id, **valeurs, created_by=user.id, expire_at=dt.datetime.now() + DUREE)
    db.add(annonce)
    db.commit()
    db.refresh(annonce)
    _annoncer_discord(db, annonce, "📢 Nouvelle annonce")
    return _infos(db, user, annonce)

def modifier(db: Session, user, ID: int, body: dict) -> dict:
    """{ sens, item, nombre, prix_petits, message } ; la date de fin ne change pas. Ceux qui y ont répondu sont prévenus."""
    annonce = _require(db, ID)
    if not service.peut_modifier(db, user, annonce.civilisation_id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de cette civilisation et les modérateurs RP modifient son annonce")
    valeurs = _valeurs(body, annonce.item)
    reponses, C = _reponses(db, annonce.id), models.Contrats
    auteurs = set(db.exec(select(C.auteur_id).where(C.annonce_id == annonce.id, C.status == "ouvert")).all())
    if (reponses or auteurs) and (valeurs["sens"], valeurs["item"]) != (annonce.sens, annonce.item):
        raise HTTPException(status_code=400, detail="On a déjà répondu à cette annonce : son item ne change plus. Retirez-la et publiez-en une autre")
    if all(getattr(annonce, cle) == valeur for cle, valeur in valeurs.items()):
        return _infos(db, user, annonce)
    for cle, valeur in valeurs.items():
        setattr(annonce, cle, valeur)
    db.add(annonce)
    db.commit()
    _annoncer_discord(db, annonce, "📢 Annonce modifiée")
    for r in reponses:
        auteurs |= crud_notifications.gestionnaires(db, "civilisation", r.civilisation_id) if r.civilisation_id else {r.created_by}
    civilisation = service._civilisation_courte(db, annonce.civilisation_id)
    crud_notifications.notifier(db, auteurs - {None}, "annonce", f"{civilisation['title']} a modifié son annonce",
                                f"Vous y avez répondu. Désormais : {_texte(annonce)}.{f' « {annonce.message} »' if annonce.message else ''}",
                                f"/annonces-et-contrats#annonce-{annonce.id}", sauf=user.id)
    return _infos(db, user, annonce)

def repondre(db: Session, user, ID: int, civilisationID=None, message: str | None = None) -> dict:
    """Répondre en son nom, ou au nom d'une civilisation : { annonce, liaison } (liaison : la cession est possible dès
    maintenant entre les deux civilisations)."""
    annonce = annonce_ouverte(db, ID)
    message = (message or "").strip() or None
    if message and len(message) > MESSAGE_MAX:
        raise HTTPException(status_code=400, detail=f"Le message ne dépasse pas {MESSAGE_MAX} caractères")
    civilisation = _civilisation(db, user, civilisationID) if civilisationID else None
    # Qui dirige les deux civilisations répond au nom de l'autre, pas en son nom
    if civilisation.id == annonce.civilisation_id if civilisation else _dirige(db, user, annonce):
        raise HTTPException(status_code=400, detail="C'est l'annonce de votre civilisation")
    if not civilisation and not message:
        raise HTTPException(status_code=400, detail="Écrivez votre réponse")
    reponse = next((r for r in _reponses(db, annonce.id) if (r.civilisation_id == civilisation.id if civilisation else r.civilisation_id is None and r.created_by == user.id)), None)
    if not reponse or reponse.message != message:
        reponse = reponse or models.AnnoncesReponses(annonce_id=annonce.id, civilisation_id=civilisation.id if civilisation else None)
        reponse.message, reponse.created_by = message, user.id
        db.add(reponse)
        db.commit()
        nom = civilisation.title if civilisation else user.full_name or user.username
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", annonce.civilisation_id), "annonce",
                                    f"{nom} répond à votre annonce", f"Votre annonce : {_texte(annonce)}.{f' « {message} »' if message else ''}",
                                    f"/annonces-et-contrats#annonce-{annonce.id}", sauf=user.id)
    liaison = False
    if civilisation:
        cedant, acheteur = (annonce.civilisation_id, civilisation.id) if annonce.sens == "offre" else (civilisation.id, annonce.civilisation_id)
        liaison = service.liaison_commerciale(db, cedant, acheteur)
    return {"annonce": _infos(db, user, annonce), "liaison": liaison}

def retirer_reponse(db: Session, user, ID: int, reponseID: int) -> dict:
    annonce = _require(db, ID, ouverte=False)
    reponse = db.get(models.AnnoncesReponses, reponseID)
    if not reponse or reponse.annonce_id != annonce.id:
        raise HTTPException(status_code=404, detail="La réponse n'existe pas")
    sienne = service.peut_modifier(db, user, reponse.civilisation_id) if reponse.civilisation_id else reponse.created_by == user.id
    if not sienne:
        raise HTTPException(status_code=403, detail="Seul celui qui a répondu retire sa réponse")
    db.delete(reponse)
    db.commit()
    return _infos(db, user, annonce)

def fermer(db: Session, user, ID: int) -> dict:
    annonce = _require(db, ID, ouverte=False)
    if not (is_moderateur(user) or service.peut_modifier(db, user, annonce.civilisation_id)):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de cette civilisation et les modérateurs RP retirent son annonce")
    if annonce.status == "ouverte":
        annonce.status = "close"
        db.add(annonce)
        db.commit()
        crud_contrats.clore_propositions(db, annonce.id, "L'annonce a été retirée")
        _annoncer_discord(db, annonce, "📢 Annonce retirée", retiree=True)
    return {"resultat": "Annonce retirée"}

def conclure(db: Session, ID: int, cedantID: int, acheteurID: int, item: str):
    """Une cession vient d'être faite depuis l'annonce : elle est conclue si la cession lui correspond."""
    annonce = db.get(models.AnnoncesCommerce, ID)
    auteur = cedantID if annonce and annonce.sens == "offre" else acheteurID
    if annonce and annonce.status == "ouverte" and annonce.civilisation_id == auteur and annonce.item == item:
        pourvoir(db, ID)
        crud_contrats.clore_propositions(db, ID, "L'annonce a été conclue par une cession")
