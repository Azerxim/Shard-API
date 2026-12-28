"""
Recueils de la bibliothèque : sélections de livres, de journaux et de messages de journaux, dans l'ordre choisi.

- Tout joueur connecté compose ses recueils, publics ou privés. Un recueil « officiel » est la sélection des modérateurs
  RP : eux seuls en créent, et tous peuvent le tenir. Les autres recueils restent à leur auteur (et aux administrateurs).
- On n'ajoute qu'un écrit qu'on peut lire, et l'ajout n'ouvre rien : chaque visiteur ne voit d'un recueil que les écrits
  qu'il peut lire (acces_ecrits.py). Celui qui tient le recueil voit la place des autres, sans leur titre, pour les retirer.
- Un message est relu par l'API au moment de l'ajout, puis son texte est gardé : on ne peut pas lui faire dire autre chose.
- Suivre un recueil (abonnements.py) : prévenu d'un nouvel écrit, une fois par heure au plus, et seulement si l'écrit est
  lisible de tous.
- Un écrit supprimé quitte les recueils ; un compte supprimé emporte ses recueils privés, les autres restent sans auteur.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, col, func, select

from ..db import models
from . import abonnements, acces_ecrits, crud, crud_conflits, crud_nettoyage

SUPPORTS = ("livre", "journal", "message")
TITRE_MAX, DESCRIPTION_MAX, NOTE_MAX = 120, 3000, 500
RECUEILS_MAX, ECRITS_MAX = 50, 200
PAUSE_ANNONCE = dt.timedelta(hours=1)
NOMS = {"livre": "Ce livre", "journal": "Ce journal", "message": "Ce message"}


#region Droits

def gere(user, recueil) -> bool:
    if not user or user.is_disabled:
        return False
    return bool(user.is_admin or (recueil.user_id is not None and recueil.user_id == user.id)
                or (recueil.officiel and crud_conflits.is_moderateur(user)))

def visible(user, recueil) -> bool:
    return recueil.is_public or gere(user, recueil)

def _lire(db: Session, user, ID: int):
    recueil = db.get(models.Recueils, ID)
    if not recueil or not visible(user, recueil):
        raise HTTPException(status_code=404, detail="Ce recueil n'existe pas")
    return recueil

def _tenir(db: Session, user, ID: int):
    recueil = _lire(db, user, ID)
    if not gere(user, recueil):
        raise HTTPException(status_code=403, detail="Seul celui qui tient le recueil peut le modifier")
    return recueil

#endregion
#region Lecture

def _source(db: Session, element):
    support = "livre" if element.support == "livre" else "journal"
    return support, db.get(models.Livres if support == "livre" else models.Journaux, element.ecrit_id)

def _elements(db: Session, recueilID: int):
    E = models.RecueilsEcrits
    return db.exec(select(E).where(E.recueil_id == recueilID).order_by(E.ordre, E.id)).all()

def _element(db: Session, lecteur, element) -> dict | None:
    support, ecrit = _source(db, element)
    if not ecrit or not lecteur.peut_lire(support, ecrit):
        return None
    infos = {"id": element.id, "support": element.support, "note": element.note, "lien": f"/bibliotheque/{support}/{ecrit.id}",
             "ecrit": {"id": ecrit.id, "title": ecrit.title, "author": ecrit.author, "categorie": ecrit.categorie,
                       "description": ecrit.description, "cover_icon": ecrit.cover_icon, "cover_color": ecrit.cover_color}}
    if element.support == "message":
        P = models.PersonnageMessages
        signature = db.exec(select(P).where(P.journal_id == ecrit.id, P.message_id == element.message_id)).first()
        personnage = db.get(models.Personnages, signature.personnage_id) if signature else None
        infos["lien"] += f"#message-{element.message_id}"
        infos["message"] = {"id": element.message_id, "auteur": element.message_auteur, "texte": element.message_texte, "date": element.message_date,
                            "personnage": {"id": personnage.id, "name": personnage.name} if personnage else None}
    return infos

def _resume(db: Session, user, recueil, lecteur) -> dict:
    lisibles = [e for e in _elements(db, recueil.id) if lecteur.peut_lire(*_source(db, e))]
    auteur = db.get(models.Users, recueil.user_id) if recueil.user_id else None
    return {
        "id": recueil.id, "title": recueil.title, "description": recueil.description, "icon": recueil.icon, "color": recueil.color,
        "is_public": recueil.is_public, "officiel": recueil.officiel, "created_at": recueil.created_at, "updated_at": recueil.updated_at,
        "auteur": {"id": auteur.id, "nom": auteur.full_name or auteur.username} if auteur else None,
        "nombre": {s: sum(e.support == s for e in lisibles) for s in SUPPORTS},
        "gere": gere(user, recueil), "mien": bool(user and recueil.user_id == user.id),
    }

def lister(db: Session, user) -> list[dict]:
    """Recueils visibles : la sélection des modérateurs d'abord, puis les derniers modifiés."""
    lecteur, R = acces_ecrits.Lecteur(db, user), models.Recueils
    recueils = db.exec(select(R).order_by(col(R.officiel).desc(), col(R.updated_at).desc(), col(R.id).desc())).all()
    return [_resume(db, user, r, lecteur) for r in recueils if visible(user, r)]

def lire(db: Session, user, ID: int) -> dict:
    recueil = _lire(db, user, ID)
    lecteur = acces_ecrits.Lecteur(db, user)
    infos, ecrits = _resume(db, user, recueil, lecteur), []
    for element in _elements(db, ID):
        details = _element(db, lecteur, element)
        if details or infos["gere"]:
            ecrits.append(details or {"id": element.id, "support": element.support, "indisponible": True})
    return {**infos, "ecrits": ecrits}

def de_ecrit(db: Session, user, support: str, ecritID: int) -> list[dict]:
    """Recueils visibles où figure un livre, un journal, ou un message de ce journal."""
    supports = {"livre": ("livre",), "journal": ("journal", "message")}.get(support)
    if not supports:
        raise HTTPException(status_code=400, detail="Un recueil réunit des livres et des journaux")
    lecteur = acces_ecrits.Lecteur(db, user)
    if not lecteur.peut_lire(support, db.get(models.Livres if support == "livre" else models.Journaux, ecritID)):
        return []
    R, E = models.Recueils, models.RecueilsEcrits
    ids = select(E.recueil_id).where(col(E.support).in_(supports), E.ecrit_id == ecritID)
    return [{"id": r.id, "title": r.title, "icon": r.icon, "color": r.color, "officiel": r.officiel}
            for r in db.exec(select(R).where(col(R.id).in_(ids)).order_by(R.title)).all() if visible(user, r)]

#endregion
#region Gestion

def _texte(valeur, maximum: int, nom: str) -> str | None:
    texte = str(valeur or "").strip()
    if len(texte) > maximum:
        raise HTTPException(status_code=400, detail=f"{nom} ne dépasse pas {maximum} caractères")
    return texte or None

def _remplir(user, recueil, body: dict):
    if "title" in body:
        recueil.title = _texte(body["title"], TITRE_MAX, "Le titre")
        if not recueil.title:
            raise HTTPException(status_code=400, detail="Donnez un titre au recueil")
    if "description" in body:
        recueil.description = _texte(body["description"], DESCRIPTION_MAX, "La présentation")
    for champ in ("icon", "color"):
        if champ in body:
            setattr(recueil, champ, _texte(body[champ], 60, "Ce choix"))
    if body.get("is_public") is not None:
        recueil.is_public = body["is_public"]
    if body.get("officiel") is not None and body["officiel"] != recueil.officiel:
        if not crud_conflits.is_moderateur(user):
            raise HTTPException(status_code=403, detail="Seuls les modérateurs RP composent la sélection des modérateurs")
        recueil.officiel = body["officiel"]
    recueil.updated_at = dt.datetime.now()

def creer(db: Session, user, body: dict) -> dict:
    R = models.Recueils
    if db.exec(select(func.count()).select_from(R).where(R.user_id == user.id)).one() >= RECUEILS_MAX:
        raise HTTPException(status_code=400, detail=f"Vous tenez déjà {RECUEILS_MAX} recueils")
    recueil = R(user_id=user.id, title="", is_public=True, officiel=False)
    _remplir(user, recueil, {"title": None, **body})
    db.add(recueil)
    db.commit()
    return lire(db, user, recueil.id)

def modifier(db: Session, user, ID: int, body: dict) -> dict:
    recueil = _tenir(db, user, ID)
    _remplir(user, recueil, body)
    db.add(recueil)
    db.commit()
    return lire(db, user, ID)

def supprimer(db: Session, user, ID: int):
    _supprimer(db, _tenir(db, user, ID))
    db.commit()

def _message(journal, messageID: str) -> dict:
    if not messageID.isdigit() or not journal.uid:
        raise HTTPException(status_code=400, detail="Indiquez le message du journal à ajouter")
    try:
        message = crud.get_channel_message(journal.uid, messageID)
    except Exception:
        raise HTTPException(status_code=502, detail="Discord n'a pas pu être lu : réessayez dans un instant")
    if not message:
        raise HTTPException(status_code=404, detail="Ce message n'existe pas dans ce journal")
    return {"message_id": messageID, "message_auteur": (message.get("author") or {}).get("name"),
            "message_texte": message.get("content") or None, "message_date": message.get("timestamp")}

def ajouter(db: Session, user, ID: int, body: dict) -> dict:
    recueil = _tenir(db, user, ID)
    support, note = body.get("support"), _texte(body.get("note"), NOTE_MAX, "La note")
    if support not in SUPPORTS:
        raise HTTPException(status_code=400, detail="Un recueil réunit des livres, des journaux et des messages de journaux")
    lu = "livre" if support == "livre" else "journal"
    ecrit = db.get(models.Livres if lu == "livre" else models.Journaux, body["ecrit_id"])
    acces_ecrits.Lecteur(db, user).exiger(lu, ecrit)
    elements = _elements(db, ID)
    if len(elements) >= ECRITS_MAX:
        raise HTTPException(status_code=400, detail=f"Un recueil réunit {ECRITS_MAX} écrits au plus")
    messageID = str(body.get("message_id") or "").strip() if support == "message" else None
    if any((e.support, e.ecrit_id, e.message_id) == (support, ecrit.id, messageID) for e in elements):
        raise HTTPException(status_code=400, detail=f"{NOMS[support]} figure déjà dans « {recueil.title} »")
    message = _message(ecrit, messageID) if support == "message" else {}
    db.add(models.RecueilsEcrits(recueil_id=ID, support=support, ecrit_id=ecrit.id, note=note,
                                 ordre=max((e.ordre for e in elements), default=0) + 1, **message))
    maintenant = dt.datetime.now()
    recueil.updated_at = maintenant
    annoncer = (recueil.is_public and acces_ecrits.Lecteur(db).peut_lire(lu, ecrit)
                and (recueil.annonce_at is None or maintenant - recueil.annonce_at > PAUSE_ANNONCE))
    if annoncer:
        recueil.annonce_at = maintenant
    db.add(recueil)
    titre, titre_ecrit = recueil.title, ecrit.title
    db.commit()
    if annoncer:
        texte = f"Un message de « {titre_ecrit} »" if support == "message" else titre_ecrit
        abonnements.prevenir(db, [("recueil", ID)], f"Nouvel écrit dans « {titre} »", texte, f"/bibliotheque/recueil/{ID}", sauf=user.id)
    return lire(db, user, ID)

def _element_tenu(db: Session, user, elementID: int):
    element = db.get(models.RecueilsEcrits, elementID)
    if not element:
        raise HTTPException(status_code=404, detail="Cet écrit n'est plus dans le recueil")
    return element, _tenir(db, user, element.recueil_id)

def annoter(db: Session, user, elementID: int, note: str | None) -> dict:
    element, recueil = _element_tenu(db, user, elementID)
    element.note = _texte(note, NOTE_MAX, "La note")
    db.add(element)
    db.commit()
    return lire(db, user, recueil.id)

def retirer(db: Session, user, elementID: int) -> dict:
    element, recueil = _element_tenu(db, user, elementID)
    db.delete(element)
    db.commit()
    return lire(db, user, recueil.id)

def ordonner(db: Session, user, ID: int, ids: list[int]) -> dict:
    _tenir(db, user, ID)
    elements = {e.id: e for e in _elements(db, ID)}
    if sorted(ids) != sorted(elements):
        raise HTTPException(status_code=400, detail="Le recueil a changé entre-temps : rechargez la page")
    for ordre, elementID in enumerate(ids, 1):
        elements[elementID].ordre = ordre
        db.add(elements[elementID])
    db.commit()
    return lire(db, user, ID)

#endregion
#region Nettoyage (sans commit)

def _supprimer(db: Session, recueil):
    for element in _elements(db, recueil.id):
        db.delete(element)
    crud_nettoyage.supprimer_abonnements(db, "recueil", recueil.id)
    db.delete(recueil)

def supprimer_de_ecrit(db: Session, support: str, ecritID: int):
    E = models.RecueilsEcrits
    supports = ("livre",) if support == "livre" else ("journal", "message")
    for element in db.exec(select(E).where(col(E.support).in_(supports), E.ecrit_id == ecritID)).all():
        db.delete(element)

def detacher_utilisateur(db: Session, userID: int):
    R = models.Recueils
    for recueil in db.exec(select(R).where(R.user_id == userID)).all():
        if recueil.is_public or recueil.officiel:
            recueil.user_id = None
            db.add(recueil)
        else:
            _supprimer(db, recueil)

#endregion
