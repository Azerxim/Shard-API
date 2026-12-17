"""
Historique des modifications des fiches : civilisation, ville, quartier, religion, commerce, alliance, personnage.

Chaque modification enregistre son auteur, sa date et, pour chaque champ changé, la valeur avant et après, en texte
lisible (les identifiants deviennent des noms au moment de la modification, pour rester lisibles si l'élément lié
disparaît). Sont suivis : les champs des fiches, la description longue (crud_descriptions), le gouvernement d'une
civilisation (nom, régime, devise, hymne) et les tracés de la carte (frontières, zones destructibles et commerciales).

Les modifications successives d'un même auteur sur une même fiche, à moins de FUSION d'intervalle, forment une seule
entrée (valeur avant la première, après la dernière) : l'éditeur de carte enregistre chaque déplacement de point.

Lecture : la fiche publique a un historique public ; une fiche privée le réserve à ceux qui la voient (membres,
gestionnaires), aux modérateurs RP et aux administrateurs.

Ce module ne dépend que des modèles pour enregistrer (crud peut l'importer) ; la lecture importe crud localement.
"""
import datetime as dt
import json

from fastapi import HTTPException
from sqlmodel import Session, select, col

from ..db import models

ENTITES = ("civilisation", "ville", "quartier", "religion", "commerce", "alliance", "personnage")

# Champs suivis et leur libellé, par type de fiche
CHAMPS = {
    "civilisation": {
        "title": "Nom", "description": "Introduction", "description_longue": "Description", "date_founded": "Date de fondation",
        "is_public": "Visibilité", "gouvernement_id": "Gouvernement", "color": "Couleur", "icon": "Blason",
        "is_civilisation_dirigeante": "Civilisation dirigeante", "dirigeante_civilisation_id": "Dirigée par",
    },
    "ville": {
        "title": "Nom", "introduction": "Introduction", "description": "Description", "population": "Population",
        "founded_date": "Date de fondation", "civilisation_id": "Civilisation", "dimension_id": "Dimension", "x": "X", "z": "Z",
        "is_capital": "Capitale", "is_public": "Visibilité",
    },
    "quartier": {
        "title": "Nom", "description": "Description", "population": "Population", "founded_date": "Date de fondation",
        "ville_id": "Ville", "x": "X", "z": "Z", "is_public": "Visibilité",
    },
    "religion": {
        "title": "Nom", "description": "Introduction", "description_longue": "Description", "date_founded": "Date de fondation",
        "color": "Couleur", "icon": "Symbole", "is_public": "Visibilité",
    },
    "commerce": {
        "title": "Nom", "description": "Introduction", "description_longue": "Description", "date_founded": "Date de fondation",
        "is_public": "Visibilité", "is_commerce_dirigeant": "Commerce dirigeant", "dirigeant_commerce_id": "Dirigé par",
    },
    "alliance": {
        "title": "Nom", "description": "Introduction", "description_longue": "Description", "type": "Type",
        "color": "Couleur", "icon": "Emblème", "flag_url": "Drapeau", "date_founded": "Date de fondation", "is_public": "Visibilité",
    },
    "personnage": {
        "name": "Nom", "description": "Présentation", "description_longue": "Description", "status": "Statut",
        "grade": "Grade", "espece_id": "Espèce", "classe_id": "Classe", "date_naissance": "Date de naissance",
        "date_deces": "Date de décès", "civilisation_id": "Civilisation", "ville_id": "Ville", "quartier_id": "Quartier",
        "maison_id": "Maison", "religion_id": "Religion", "image_url": "Portrait", "image_fichier": "Portrait",
        "skin_source": "Skin",
    },
}

# Gouvernement d'une civilisation : inscrit dans l'historique de la civilisation
CHAMPS_GOUVERNEMENT = {
    "title": "Gouvernement", "type": "Régime", "description": "Description du gouvernement", "devise": "Devise", "hymne": "Hymne",
}

# Textes longs (Markdown) : affichés repliés par le site
TEXTES = {"description", "description_longue", "introduction", "hymne"}
DATES = {"date_founded", "founded_date", "date_naissance", "date_deces"}
COULEURS = {"color"}

# Identifiants remplacés par le nom de l'élément lié
LIENS = {
    "civilisation_id": (models.Civilisations, "title"),
    "dirigeante_civilisation_id": (models.Civilisations, "title"),
    "gouvernement_id": (models.Gouvernements, "title"),
    "dimension_id": (models.Dimensions, "title"),
    "ville_id": (models.Villes, "title"),
    "quartier_id": (models.Quartiers, "title"),
    "dirigeant_commerce_id": (models.Commerces, "title"),
    "espece_id": (models.PersonnageEspeces, "title"),
    "classe_id": (models.PersonnageClasses, "title"),
    "maison_id": (models.Maisons, "title"),
    "religion_id": (models.Religions, "title"),
}

STATUTS = {"vivant": "Vivant", "mort": "Mort", "disparu": "Disparu"}

# Tracés de la carte : type de cartographie → (fiche, libellé du champ)
TRACES = {
    "civilisation": ("civilisation", "Frontières"),
    "ville": ("ville", "Frontières"),
    "quartier": ("quartier", "Frontières"),
    "destructible": ("ville", "Zone destructible"),
    "commerciale": ("ville", "Zone commerciale"),
}

FUSION = dt.timedelta(minutes=10)
PAGE = 20


#region Enregistrement

def instantane(entite, champs: dict | None = None) -> dict:
    # Valeurs brutes des champs suivis, prises avant la modification
    if entite is None:
        return {}
    return {champ: getattr(entite, champ, None) for champ in champs}

def instantane_fiche(entity_type: str, entite) -> dict:
    return instantane(entite, CHAMPS[entity_type])

def _brut(valeur):
    # Valeur comparable : dates ramenées au jour, chaînes vides à None
    if isinstance(valeur, dt.datetime):
        return valeur.date().isoformat()
    if isinstance(valeur, dt.date):
        return valeur.isoformat()
    if isinstance(valeur, str):
        return valeur.strip() or None
    return valeur

def _format(champ: str) -> str:
    if champ in TEXTES:
        return "texte"
    if champ in DATES:
        return "date"
    if champ in COULEURS:
        return "couleur"
    return "valeur"

def _lisible(db: Session, champ: str, valeur):
    valeur = _brut(valeur)
    if valeur is None:
        return None
    if champ in LIENS:
        if not valeur:  # 0 : aucun (civilisation ou commerce dirigeant)
            return None
        model, attribut = LIENS[champ]
        element = db.get(model, valeur)
        return getattr(element, attribut, None) if element else f"n° {valeur} (supprimé)"
    if champ == "is_public":
        return "Publique" if valeur else "Privée"
    if champ == "status":
        return STATUTS.get(valeur, valeur)
    if champ == "image_fichier":
        return "Image envoyée"
    if isinstance(valeur, bool):
        return "Oui" if valeur else "Non"
    return str(valeur) if not isinstance(valeur, str) else valeur

def differences(db: Session, avant: dict, apres: dict, libelles: dict) -> list:
    champs = []
    for champ, label in libelles.items():
        if champ not in avant and champ not in apres:
            continue
        if _brut(avant.get(champ)) == _brut(apres.get(champ)):
            continue
        lisible_avant, lisible_apres = _lisible(db, champ, avant.get(champ)), _lisible(db, champ, apres.get(champ))
        if lisible_avant == lisible_apres:
            # Même texte lisible pour deux valeurs (une image envoyée remplacée par une autre)
            lisible_apres = f"{lisible_apres} (remplacée)"
        champs.append({"champ": champ, "label": label, "format": _format(champ), "avant": lisible_avant, "apres": lisible_apres})
    return champs

def _fusionner(anciens: list, nouveaux: list) -> list:
    # Même champ modifié deux fois : on garde la valeur d'avant la première modification et celle d'après la dernière
    par_champ = {item["champ"]: dict(item) for item in anciens}
    for item in nouveaux:
        if item["champ"] in par_champ:
            par_champ[item["champ"]]["apres"] = item["apres"]
        else:
            par_champ[item["champ"]] = dict(item)
    return [item for item in par_champ.values() if item["avant"] != item["apres"]]

def noter(db: Session, user, entity_type: str, entity_id: int, champs: list, action: str = "modification"):
    # Ajoute (ou complète) une entrée et valide aussitôt ; à appeler après le commit de la modification elle-même
    if not champs or not entity_id:
        return None
    maintenant = dt.datetime.now()
    user_id = getattr(user, "id", None)
    derniere = db.exec(
        select(models.HistoriqueModifications)
        .where(models.HistoriqueModifications.entity_type == entity_type, models.HistoriqueModifications.entity_id == entity_id)
        .order_by(col(models.HistoriqueModifications.created_at).desc(), col(models.HistoriqueModifications.id).desc())
    ).first()
    if derniere and derniere.user_id == user_id and derniere.action == action and maintenant - derniere.created_at <= FUSION:
        fusion = _fusionner(json.loads(derniere.champs or "[]"), champs)
        if fusion:
            derniere.champs = json.dumps(fusion, ensure_ascii=False)
            derniere.created_at = maintenant
            db.add(derniere)
        else:
            # Retour à l'état d'avant : l'entrée n'a plus lieu d'être
            db.delete(derniere)
        db.commit()
        return derniere
    entree = models.HistoriqueModifications(
        entity_type=entity_type, entity_id=entity_id, user_id=user_id,
        user_name=(getattr(user, "full_name", None) or getattr(user, "username", None)) if user else None,
        action=action, champs=json.dumps(champs, ensure_ascii=False), created_at=maintenant,
    )
    db.add(entree)
    db.commit()
    return entree

def _recharger(db: Session, element):
    # Le commit de l'historique expire les objets de la session : celui que l'appelant renvoie serait sérialisé vide
    if element is not None and element in db:
        db.refresh(element)

def enregistrer(db: Session, user, entity_type: str, entity_id: int, avant: dict, entite, libelles: dict | None = None, action: str = "modification"):
    # avant : instantane() pris avant la modification ; entite : la fiche après le commit (rechargée ensuite)
    libelles = libelles or CHAMPS[entity_type]
    try:
        return noter(db, user, entity_type, entity_id, differences(db, avant, instantane(entite, libelles), libelles), action)
    except Exception as e:  # l'historique ne doit jamais faire échouer la modification elle-même
        db.rollback()
        print(f"Historique non enregistré ({entity_type} {entity_id}) : {e}")
        return None
    finally:
        _recharger(db, entite)

def _resume_trace(cartographie) -> str | None:
    if cartographie is None:
        return None
    forme = {"Polygon": "Polygone", "Rectangle": "Rectangle", "Circle": "Cercle", "Marker": "Marqueur", "Polyline": "Tracé",
             "LineString": "Tracé", "Point": "Marqueur"}.get(cartographie.shape_type, cartographie.shape_type or "Tracé")
    try:
        points = json.loads(cartographie.coordinates or "[]")
        nombre = len(points[0]) if points and isinstance(points[0], list) and points[0] and isinstance(points[0][0], list) else len(points)
    except (TypeError, ValueError):
        nombre = 0
    titre = f" « {cartographie.title} »" if cartographie.title else ""
    return f"{forme}{titre} de {nombre} points" if forme in ("Polygone", "Tracé") and nombre > 1 else f"{forme}{titre}"

def noter_trace(db: Session, user, cartographie_type: str, type_id: int, cartographie_id: int, avant, apres):
    # avant / apres : la zone (ou None pour une création / suppression) ; une ligne par tracé de la fiche
    if cartographie_type not in TRACES:
        return None
    entity_type, label = TRACES[cartographie_type]
    resume_avant, resume_apres = _resume_trace(avant), _resume_trace(apres)
    if avant is not None and apres is not None and (avant.coordinates, avant.title, avant.color, avant.dimension_id) == (apres.coordinates, apres.title, apres.color, apres.dimension_id):
        return None
    if resume_avant == resume_apres:
        resume_apres = f"{resume_apres} (modifié)"
    champ = {"champ": f"trace-{cartographie_id}", "label": label, "format": "valeur", "avant": resume_avant, "apres": resume_apres}
    try:
        return noter(db, user, entity_type, type_id, [champ], action="frontieres")
    except Exception as e:
        db.rollback()
        print(f"Historique des tracés non enregistré ({cartographie_type} {type_id}) : {e}")
        return None
    finally:
        _recharger(db, apres)

def copie_trace(cartographie):
    # Copie détachée de la session (l'objet est modifié sur place par update_cartographie)
    if cartographie is None:
        return None
    return models.Cartographie(**{k: getattr(cartographie, k) for k in ("id", "title", "color", "dimension_id", "shape_type", "coordinates", "type", "type_id")})

#endregion
#region Lecture

def _fiche(db: Session, entity_type: str, entity_id: int):
    from . import crud, crud_personnages  # import local : crud importe ce module
    if entity_type == "ville":
        return crud.get_ville_by_id(db, entity_id)
    if entity_type == "quartier":
        return crud.get_quartier_by_id(db, entity_id)
    if entity_type == "personnage":
        return crud_personnages.get_personnage(db, entity_id)
    if entity_type == "civilisation":
        return crud.get_civilisation_by_id(db, entity_id)
    if entity_type == "religion":
        return crud.get_religion_by_id(db, entity_id)
    if entity_type == "commerce":
        return crud.get_commerce_by_id(db, entity_id)
    if entity_type == "alliance":
        return db.get(models.Alliances, entity_id)
    return None

def _civilisation_de(db: Session, entity_type: str, fiche):
    from . import crud
    if entity_type == "civilisation":
        return fiche.id
    if entity_type == "ville":
        return fiche.civilisation_id
    if entity_type == "quartier":
        ville = crud.get_ville_by_id(db, fiche.ville_id) if fiche.ville_id else None
        return ville.civilisation_id if ville else None
    return None

def _est_membre(db: Session, user, entity_type: str, fiche) -> bool:
    from . import crud, crud_livres
    if entity_type in ("civilisation", "ville", "quartier"):
        civilisationID = _civilisation_de(db, entity_type, fiche)
        if civilisationID and crud.get_member_of_civilisation(db, civilisationID, user.id):
            return True
        civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
        return bool(civilisation and crud_livres.peut_gerer_entite(db, user, "civilisation", civilisation))
    if entity_type == "religion" and any(m.user_id == user.id for m in crud.get_members_of_religion(db, fiche.id, limit=10000)):
        return True
    if entity_type == "commerce" and db.exec(select(models.CommerceMembers).where(models.CommerceMembers.commerce_id == fiche.id, models.CommerceMembers.user_id == user.id)).first():
        return True
    return crud_livres.peut_gerer_entite(db, user, entity_type, fiche)

def _est_publique(db: Session, entity_type: str, fiche) -> bool:
    if entity_type == "personnage":
        return True
    return fiche.is_public is not False

def peut_voir(db: Session, user, entity_type: str, fiche) -> bool:
    if _est_publique(db, entity_type, fiche):
        return True
    if not user or user.is_disabled:
        return False
    if user.is_admin or user.is_moderateur:
        return True
    return _est_membre(db, user, entity_type, fiche)

def _infos(entree: models.HistoriqueModifications):
    return {
        "id": entree.id,
        "action": entree.action,
        "date": entree.created_at,
        "auteur": {"id": entree.user_id, "nom": entree.user_name} if (entree.user_id or entree.user_name) else None,
        "champs": json.loads(entree.champs or "[]"),
    }

def lire(db: Session, user, entity_type: str, entity_id: int, skip: int = 0, limit: int = PAGE):
    if entity_type not in ENTITES:
        raise HTTPException(status_code=400, detail="L'historique concerne une civilisation, une ville, un quartier, une religion, un commerce, une alliance ou un personnage")
    fiche = _fiche(db, entity_type, entity_id)
    if not fiche:
        raise HTTPException(status_code=404, detail="Cette fiche n'existe pas")
    if not peut_voir(db, user, entity_type, fiche):
        raise HTTPException(status_code=403, detail="L'historique d'une fiche privée est réservé à ses membres et à la modération")
    skip, limit = max(0, skip), min(max(1, limit), 100)
    condition = (models.HistoriqueModifications.entity_type == entity_type, models.HistoriqueModifications.entity_id == entity_id)
    entrees = db.exec(
        select(models.HistoriqueModifications).where(*condition)
        .order_by(col(models.HistoriqueModifications.created_at).desc(), col(models.HistoriqueModifications.id).desc())
        .offset(skip).limit(limit + 1)
    ).all()
    return {
        "type": entity_type, "id": entity_id,
        "entrees": [_infos(entree) for entree in entrees[:limit]],
        "suite": len(entrees) > limit,
    }

#endregion
