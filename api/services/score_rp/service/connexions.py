"""Connexions entre les villes : routes et liaisons maritimes."""
import datetime as dt
import math

from fastapi import HTTPException
from sqlmodel import Session

from ....db import models
from ... import crud
from ...crud_conflits import is_moderateur
from .. import catalogue as cat
from .chargement import _villes
from .droits import _cotes, _require_modifier, _require_ville
from .commun import _champ, _entier, _noter, _notifier_civilisation, NOM_MAX
from .regles import _appliquer
from .lecture import score_ville


def _require_connexion(db: Session, connexionID: int):
    """(connexion, ville_a, ville_b) ; 404 si l'une manque."""
    connexion = db.get(models.ScoreConnexions, connexionID)
    a = crud.get_ville_by_id(db, connexion.ville_a) if connexion else None
    b = crud.get_ville_by_id(db, connexion.ville_b) if connexion else None
    if not connexion or not a or not b:
        raise HTTPException(status_code=404, detail="La connexion n'existe pas")
    return connexion, a, b


def _nom_connexion(valeur) -> str | None:
    if valeur is None:
        return None
    nom = valeur.strip() if isinstance(valeur, str) else ""
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom de la connexion ne doit pas dépasser {NOM_MAX} caractères")
    return nom or None


def _champs_connexion(type_: str, body: dict) -> dict:
    valeurs = {
        "longueur": _entier(body, "longueur", 1, cat.LONGUEUR_MAX, "Indiquez la longueur de la connexion, en blocs"),
        "relais": 0, "caravanier": False, "bateau_a": False, "bateau_b": False,
    }
    if type_ == "route":
        valeurs["relais"] = _entier({"relais": body.get("relais") or 0}, "relais", 0, 1000, "Nombre de relais invalide")
        valeurs["caravanier"] = bool(body.get("caravanier"))
    else:
        valeurs["bateau_a"], valeurs["bateau_b"] = bool(body.get("bateau_a")), bool(body.get("bateau_b"))
        if not (valeurs["bateau_a"] or valeurs["bateau_b"]):
            raise HTTPException(status_code=400, detail="Une liaison maritime demande un bateau dans au moins l'un des deux ports")
    return valeurs


def distance(a: models.Villes, b: models.Villes) -> int | None:
    """Distance à vol d'oiseau entre deux villes (blocs), si leurs coordonnées sont connues et dans la même dimension."""
    if None in (a.x, a.z, b.x, b.z) or (a.dimension_id and b.dimension_id and a.dimension_id != b.dimension_id):
        return None
    return int(round(math.hypot(a.x - b.x, a.z - b.z)))


def connexion_texte(connexion: models.ScoreConnexions, a: models.Villes, b: models.Villes) -> str:
    """Texte lisible pour l'historique : « Route Lormeraie – Larcos, 640 blocs, 1 relais, caravanier »."""
    label = (cat.CONNEXIONS.get(connexion.type) or {}).get("label", connexion.type)
    morceaux = [f"{label}{f' « {connexion.nom} »' if connexion.nom else ''} {a.title} – {b.title}", f"{connexion.longueur or 0} blocs"]
    if connexion.type == "route":
        if connexion.relais:
            morceaux.append(f"{connexion.relais} relais")
        if connexion.caravanier:
            morceaux.append("caravanier")
    else:
        bateaux = [v.title for v, present in ((a, connexion.bateau_a), (b, connexion.bateau_b)) if present]
        morceaux.append("bateau à " + " et à ".join(bateaux) if bateaux else "sans bateau")
    morceaux.append({"proposee": "proposée", "ouverte": "ouverte", "coupee": "coupée", "occupee": "occupée"}.get(connexion.status, connexion.status))
    return ", ".join(morceaux)


def _noter_connexion(db: Session, user, connexion, a, b, avant: str | None, apres: str | None):
    for ville in (a, b):
        _noter(db, user, ville.id, [_champ(f"connexion-{connexion.id}", "Connexion", avant, apres)])


def destinations(db: Session, user, villeID: int) -> dict:
    """Villes que l'on peut relier à celle-ci : celles de sa civilisation, et les villes publiques des civilisations
    publiques, avec la distance à vol d'oiseau (pour préremplir la longueur)."""
    ville = _require_ville(db, user, villeID)
    _require_modifier(db, user, ville.civilisation_id)
    resultat = []
    for civilisation in crud.get_civilisations(db, limit=100000):
        propre = civilisation.id == ville.civilisation_id
        if not propre and not civilisation.is_public:
            continue
        for autre in _villes(db, civilisation.id):
            if autre.id == ville.id or (not propre and not autre.is_public):
                continue
            resultat.append({"id": autre.id, "title": autre.title, "civilisation": {"id": civilisation.id, "title": civilisation.title},
                             "meme_civilisation": propre, "distance": distance(ville, autre)})
    resultat.sort(key=lambda v: (not v["meme_civilisation"], v["distance"] is None, v["distance"] or 0, v["title"].lower()))
    return {"ville": {"id": ville.id, "title": ville.title}, "villes": resultat}


def creer_connexion(db: Session, user, body: dict) -> dict:
    a = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    b = crud.get_ville_by_id(db, body.get("autre_ville_id") or 0)
    if not a or not b:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _require_modifier(db, user, a.civilisation_id)
    if a.id == b.id:
        raise HTTPException(status_code=400, detail="Une connexion relie deux villes différentes")
    if not b.civilisation_id:
        raise HTTPException(status_code=400, detail="Cette ville n'appartient à aucune civilisation")
    entre = a.civilisation_id != b.civilisation_id
    if entre and not is_moderateur(user):
        civilisation = crud.get_civilisation_by_id(db, b.civilisation_id)
        if not (b.is_public and civilisation and civilisation.is_public):
            raise HTTPException(status_code=404, detail="La ville n'existe pas")
    type_ = body.get("type")
    if type_ not in cat.CONNEXIONS:
        raise HTTPException(status_code=400, detail="Choisissez une route ou une liaison maritime")
    connexion = models.ScoreConnexions(
        type=type_, ville_a=a.id, ville_b=b.id, nom=_nom_connexion(body.get("nom")), **_champs_connexion(type_, body),
        # Entre deux civilisations, l'autre doit accepter (sauf déclaration d'un modérateur RP pour les deux côtés)
        status="proposee" if entre and b.civilisation_id not in _cotes(db, user, a, b) else "ouverte",
        created_by=user.id,
    )

    def ajouter():
        db.add(connexion)
        return connexion

    _appliquer(db, a.civilisation_id, ajouter, avec=(b.civilisation_id,))
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, None, connexion_texte(connexion, a, b))
    if connexion.status == "proposee":
        civilisation = crud.get_civilisation_by_id(db, a.civilisation_id)
        _notifier_civilisation(db, user, b.civilisation_id,
                               f"{civilisation.title if civilisation else a.title} propose une connexion avec {b.title}",
                               f"{connexion_texte(connexion, a, b)}. Une réponse est attendue.", b.id)
    return score_ville(db, user, a.id)


def modifier_connexion(db: Session, user, connexionID: int, body: dict) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    if not _cotes(db, user, a, b):
        _require_modifier(db, user, a.civilisation_id)
    if "type" in body and body["type"] != connexion.type:
        raise HTTPException(status_code=400, detail="Le type d'une connexion ne change pas : supprimez-la et déclarez-en une autre")
    avant = connexion_texte(connexion, a, b)
    actuels = {"longueur": connexion.longueur, "relais": connexion.relais, "caravanier": connexion.caravanier,
               "bateau_a": connexion.bateau_a, "bateau_b": connexion.bateau_b}
    valeurs = _champs_connexion(connexion.type, {**actuels, **{k: v for k, v in body.items() if k in actuels}})
    nom = _nom_connexion(body["nom"]) if "nom" in body else connexion.nom

    def modifier():
        for cle, valeur in valeurs.items():
            setattr(connexion, cle, valeur)
        connexion.nom = nom
        connexion.updated_at = dt.datetime.now()
        db.add(connexion)

    _appliquer(db, a.civilisation_id, modifier, avec=(b.civilisation_id,), cessions=False)
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, avant, connexion_texte(connexion, a, b))
    return score_ville(db, user, body.get("depuis") if body.get("depuis") in (a.id, b.id) else a.id)


def _changer_statut(db: Session, user, connexionID: int, depuis: int | None, action: str) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    cotes = _cotes(db, user, a, b)
    if not cotes:
        raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP gèrent cette connexion")
    avant = connexion_texte(connexion, a, b)
    ville = b if depuis == b.id else a
    if action in ("accepter", "refuser"):
        if connexion.status != "proposee":
            raise HTTPException(status_code=400, detail="Cette connexion n'attend plus de réponse")
        if b.civilisation_id not in cotes:
            raise HTTPException(status_code=403, detail="Seuls les dirigeants de l'autre civilisation répondent à cette proposition")
    elif action == "couper":
        if connexion.status == "occupee":
            raise HTTPException(status_code=400, detail="Une connexion occupée se reprend d'abord en RP")
        if connexion.status != "ouverte":
            raise HTTPException(status_code=400, detail="Seule une connexion ouverte peut être coupée")
    elif action == "rouvrir":
        if connexion.status != "coupee":
            raise HTTPException(status_code=400, detail="Cette connexion n'est pas coupée")
        if connexion.coupe_par not in cotes and not is_moderateur(user):
            raise HTTPException(status_code=403, detail="Seule la civilisation qui a coupé la connexion peut la rouvrir")

    if action == "refuser":
        db.delete(connexion)
        db.commit()
        _noter_connexion(db, user, connexion, a, b, avant, None)
        _notifier_civilisation(db, user, a.civilisation_id, f"Connexion refusée : {a.title} – {b.title}", None, a.id)
        return score_ville(db, user, ville.id)

    def changer():
        if action == "accepter":
            connexion.status = "ouverte"
        elif action == "couper":
            connexion.status = "coupee"
            # Côté de celui qui coupe : celui de la ville d'où il agit, sinon le premier qu'il gère
            connexion.coupe_par = ville.civilisation_id if ville.civilisation_id in cotes else sorted(cotes)[0]
            connexion.coupe_at = dt.datetime.now()
        elif action == "rouvrir":
            connexion.status, connexion.coupe_par, connexion.coupe_at = "ouverte", None, None
        connexion.updated_at = dt.datetime.now()
        db.add(connexion)

    _appliquer(db, a.civilisation_id, changer, avec=(b.civilisation_id,), cessions=False)
    db.refresh(connexion)
    _noter_connexion(db, user, connexion, a, b, avant, connexion_texte(connexion, a, b))
    if a.civilisation_id != b.civilisation_id:
        # Prévenir l'autre côté que celui au nom duquel on agit
        agit = ville.civilisation_id if ville.civilisation_id in cotes else sorted(cotes)[0]
        autre = b.civilisation_id if agit == a.civilisation_id else a.civilisation_id
        titres = {"accepter": "Connexion acceptée", "couper": "Connexion coupée", "rouvrir": "Connexion rouverte"}
        _notifier_civilisation(db, user, autre, f"{titres[action]} : {a.title} – {b.title}", None,
                               a.id if autre == a.civilisation_id else b.id)
    return score_ville(db, user, ville.id)


def accepter_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "accepter")


def refuser_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "refuser")


def couper_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "couper")


def rouvrir_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    return _changer_statut(db, user, connexionID, depuis, "rouvrir")


def supprimer_connexion(db: Session, user, connexionID: int, depuis: int | None = None) -> dict:
    connexion, a, b = _require_connexion(db, connexionID)
    cotes = _cotes(db, user, a, b)
    if not cotes:
        raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP gèrent cette connexion")
    if connexion.status == "occupee":
        raise HTTPException(status_code=400, detail="Une connexion occupée se reprend d'abord en RP")
    avant = connexion_texte(connexion, a, b)
    ville = b if depuis == b.id else a

    def supprimer():
        db.delete(connexion)

    _appliquer(db, a.civilisation_id, supprimer, avec=(b.civilisation_id,), cessions=False)
    _noter_connexion(db, user, connexion, a, b, avant, None)
    if a.civilisation_id != b.civilisation_id:
        autre = b if ville.civilisation_id == a.civilisation_id else a
        _notifier_civilisation(db, user, autre.civilisation_id, f"Connexion supprimée : {a.title} – {b.title}", None, autre.id)
    return score_ville(db, user, ville.id)
