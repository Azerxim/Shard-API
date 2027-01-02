"""
Personnages.

- Un joueur crée autant de personnages qu'il le souhaite, sans validation ; seuls lui et les administrateurs les modifient.
- Fiche RP : espèce et classe (référentiels gérés par les administrateurs et modérateurs RP), grade libre, statut, dates.
- Skin : aucun, celui du compte Minecraft lié du joueur (UUID copié à l'enregistrement), un lien vers un fichier de skin
  ou un fichier envoyé (PNG aux dimensions d'un skin : 64 × 64, ou 64 × 32 pour l'ancien format).
- Portrait : un lien (image_url) ou une image envoyée (image_fichier, prioritaire). Les fichiers sont rangés dans
  ./uploads/personnages (services/fichiers.py) et servis par /api/personnages/fichier/{nom} ; ils sont supprimés quand
  on les remplace, qu'on choisit un lien ou une autre source de skin, ou avec le personnage.
- Résidence cohérente : le quartier appartient à la ville et la ville à la civilisation (niveaux supérieurs complétés).
  Seul un membre de la civilisation (ou un administrateur) y installe un personnage (demande d'adhésion : crud_adhesions).
- Un message d'un journal (salon Discord) est attribué à un personnage par l'auteur Discord du message, reconnu grâce au
  compte Discord lié à son compte Tetrago. Seul ce message est relu ; un extrait est conservé pour la fiche.
"""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, col, func, select

from ..db import models, schemas
from .crud import (
    get_channel_message,
    get_civilisation_by_id,
    get_journal,
    get_member_of_civilisation,
    get_quartier_by_id,
    get_ville_by_id,
)
from .crud_conflits import is_moderateur
from . import crud_historique, crud_nettoyage, fichiers, messages_journaux, salons_lecture

STATUTS = ("vivant", "mort", "disparu")
SKIN_SOURCES = ("aucun", "minecraft", "lien", "fichier")
DOSSIER = "personnages"
SKIN_DIMENSIONS = ((64, 64), (64, 32))
SKIN_MAX_OCTETS = 1024 * 1024
RESIDENCES = ("civilisation", "ville", "quartier")
NAME_MAX = 80
GRADE_MAX = 80
EXCERPT_MAX = 280

REFERENTIELS = {
    "especes": {"model": models.PersonnageEspeces, "column": "espece_id", "label": "espèce"},
    "classes": {"model": models.PersonnageClasses, "column": "classe_id", "label": "classe"},
}

# Valeurs de départ, reprises de s2 (perso_especes, perso_classes)
REFERENTIELS_S2 = {
    "especes": ["Humain", "Homme-Chouette", "Piglin", "Villager", "Pillager", "Géant", "Witch", "Divinité", "Elfe", "Ange",
                "Démon", "Squelette", "Zombie", "Vindicator", "Evoker", "Illusioner", "Iceologer"],
    "classes": ["Alchimiste", "Archerie", "Artillerie", "Assassin", "Mage", "Barbare", "Barde", "Berserk", "Chevalerie",
                "Paladin", "Druide", "Guerrier", "Prêtre", "Sage", "Soldat", "Voleur", "Villageois"],
}


#region Référentiels (espèces et classes)

def seed_referentiels(db: Session):
    # Au démarrage : remplit un référentiel vide avec les valeurs de s2 ; renvoie le nombre de valeurs ajoutées
    added = {}
    for kind, titles in REFERENTIELS_S2.items():
        model = REFERENTIELS[kind]["model"]
        added[kind] = 0
        if db.exec(select(model)).first():
            continue
        for title in titles:
            db.add(model(title=title))
        added[kind] = len(titles)
    db.commit()
    return added

def _referentiel_config(kind: str):
    if kind not in REFERENTIELS:
        raise HTTPException(status_code=404, detail="Référentiel inconnu : especes ou classes")
    return REFERENTIELS[kind]

def _item_infos(item):
    return {"id": item.id, "title": item.title, "description": item.description} if item else None

def list_referentiels(db: Session):
    # { especes: [{ id, title, description }], classes: [...] }, par ordre alphabétique
    return {
        kind: sorted((_item_infos(item) for item in db.exec(select(config["model"])).all()), key=lambda item: item["title"].lower())
        for kind, config in REFERENTIELS.items()
    }

def _require_referentiel_rights(user: schemas.Users):
    if not is_moderateur(user):
        raise HTTPException(status_code=403, detail="Seuls les administrateurs et modérateurs RP gèrent les espèces et les classes")

def _clean_item(db: Session, config: dict, body: schemas.ReferentielItem, current_id: int | None = None):
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail=f"Donnez un nom à cette {config['label']}")
    if len(title) > NAME_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom ne dépasse pas {NAME_MAX} caractères")
    for item in db.exec(select(config["model"])).all():
        if item.id != current_id and item.title.lower() == title.lower():
            raise HTTPException(status_code=400, detail=f"Cette {config['label']} existe déjà")
    return title

def create_referentiel(db: Session, user: schemas.Users, kind: str, body: schemas.ReferentielItem):
    _require_referentiel_rights(user)
    config = _referentiel_config(kind)
    item = config["model"](title=_clean_item(db, config, body), description=(body.description or "").strip() or None)
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"text": f"« {item.title} » a été ajoutée", "item": _item_infos(item)}

def update_referentiel(db: Session, user: schemas.Users, kind: str, ID: int, body: schemas.ReferentielItem):
    _require_referentiel_rights(user)
    config = _referentiel_config(kind)
    item = db.get(config["model"], ID)
    if not item:
        raise HTTPException(status_code=404, detail=f"Cette {config['label']} n'existe pas")
    item.title = _clean_item(db, config, body, current_id=item.id)
    item.description = (body.description or "").strip() or None
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"text": f"« {item.title} » a été modifiée", "item": _item_infos(item)}

def delete_referentiel(db: Session, user: schemas.Users, kind: str, ID: int):
    # Les personnages concernés perdent simplement cette espèce ou classe
    _require_referentiel_rights(user)
    config = _referentiel_config(kind)
    item = db.get(config["model"], ID)
    if not item:
        raise HTTPException(status_code=404, detail=f"Cette {config['label']} n'existe pas")
    column = getattr(models.Personnages, config["column"])
    for personnage in db.exec(select(models.Personnages).where(column == ID)).all():
        setattr(personnage, config["column"], None)
        db.add(personnage)
    db.delete(item)
    db.commit()
    return {"text": f"« {item.title} » a été supprimée"}

#endregion
#region Lecture

def get_personnage(db: Session, ID: int):
    return db.exec(select(models.Personnages).where(models.Personnages.id == ID)).first()

def _require_personnage(db: Session, ID: int):
    personnage = get_personnage(db, ID)
    if not personnage:
        raise HTTPException(status_code=404, detail="Ce personnage n'existe pas")
    return personnage

def can_manage(user: schemas.Users | None, personnage: models.Personnages) -> bool:
    return bool(user and not user.is_disabled and (user.is_admin or personnage.user_id == user.id))

def _require_rights(user: schemas.Users, personnage: models.Personnages):
    if not can_manage(user, personnage):
        raise HTTPException(status_code=403, detail="Seul le joueur de ce personnage peut le modifier")

def _links_of_personnage(db: Session, personnageID: int):
    statement = select(models.PersonnageMessages).where(models.PersonnageMessages.personnage_id == personnageID)
    return db.exec(statement).all()

# Éléments liés affichés avec un personnage : clé → (modèle, colonne du personnage, champs)
LIES = {
    "joueur": (models.Users, "user_id", ("id", "username", "full_name")),
    "civilisation": (models.Civilisations, "civilisation_id", ("id", "title")),
    "ville": (models.Villes, "ville_id", ("id", "title", "civilisation_id")),
    "quartier": (models.Quartiers, "quartier_id", ("id", "title", "ville_id")),
    "espece": (models.PersonnageEspeces, "espece_id", ("id", "title")),
    "classe": (models.PersonnageClasses, "classe_id", ("id", "title")),
    "maison": (models.Maisons, "maison_id", ("id", "title", "couleur", "icon")),
    "religion": (models.Religions, "religion_id", ("id", "title", "color", "icon")),
}
APERCU_DESCRIPTION = 400  # caractères de l'histoire gardés dans l'aperçu (la carte en montre deux lignes)

def _infos(db: Session, personnages) -> list[dict]:
    """Fiches de plusieurs personnages, dans le même ordre. Une requête par type d'élément lié, quel que soit leur nombre."""
    personnages = list(personnages)
    if not personnages:
        return []
    lies = {}
    for cle, (model, colonne, champs) in LIES.items():
        ids = {ID for p in personnages if (ID := getattr(p, colonne))}
        lignes = db.exec(select(*(getattr(model, champ) for champ in champs)).where(col(model.id).in_(ids))).all() if ids else []
        lies[cle] = {ligne[0]: dict(zip(champs, ligne)) for ligne in lignes}
    M = models.PersonnageMessages
    messages = dict(db.exec(select(M.personnage_id, func.count()).where(col(M.personnage_id).in_([p.id for p in personnages]))
                            .group_by(M.personnage_id)).all())
    return [{
        "personnage": p.model_dump(),
        **{cle: lies[cle].get(getattr(p, colonne)) for cle, (_, colonne, _) in LIES.items()},
        "messages_count": messages.get(p.id, 0),
    } for p in personnages]

def personnage_infos(db: Session, personnage: models.Personnages):
    return _infos(db, [personnage])[0]

def _sorted_infos(db: Session, personnages):
    return _infos(db, sorted(personnages, key=lambda p: p.name.lower()))

def list_personnages(db: Session, apercu: bool = False):
    """Tous les personnages. `apercu` : pour les listes, sans description longue et avec le début de l'histoire seulement."""
    fiches = _sorted_infos(db, db.exec(select(models.Personnages)).all())
    if apercu:
        for fiche in fiches:
            personnage = fiche["personnage"]
            del personnage["description_longue"]
            personnage["description"] = (personnage["description"] or "")[:APERCU_DESCRIPTION] or None
    return fiches

def personnages_of_user(db: Session, userID: int):
    return _sorted_infos(db, db.exec(select(models.Personnages).where(models.Personnages.user_id == userID)).all())

def personnages_of_residence(db: Session, residence: str, ID: int):
    # Habitants d'une civilisation, d'une ville ou d'un quartier
    if residence not in RESIDENCES:
        raise HTTPException(status_code=404, detail="Type de lieu inconnu")
    column = getattr(models.Personnages, f"{residence}_id")
    return _sorted_infos(db, db.exec(select(models.Personnages).where(column == ID)).all())

def personnalites(db: Session, residence: str, ID: int):
    # Habitants célèbres d'un lieu : ceux qui tiennent un poste de gouvernement (le représentant d'abord), dirigent une
    # maison noble ou portent un grade. Chacun avec ses distinctions : [{ type: poste|maison|grade, title, lien }]
    from . import crud_elections  # import local : crud_elections importe ce module
    rangs = []
    for infos in personnages_of_residence(db, residence, ID):
        personnage = infos["personnage"]
        distinctions, rang = [], 9
        for poste in crud_elections.postes_du_personnage(db, personnage["id"]):
            distinctions.append({"type": "poste", "title": f"{poste['title']} ({poste['lieu']['title']})", "lien": poste["lieu"]["lien"], "is_representant": poste["is_representant"]})
            rang = min(rang, 0 if poste["is_representant"] else 1)
        for maison in db.exec(select(models.Maisons).where(models.Maisons.chef_id == personnage["id"])).all():
            distinctions.append({"type": "maison", "title": f"Chef de la maison {maison.title}", "lien": f"/maison/{maison.id}"})
            rang = min(rang, 2)
        if personnage.get("grade"):
            distinctions.append({"type": "grade", "title": personnage["grade"], "lien": None})
            rang = min(rang, 3)
        if distinctions:
            rangs.append((rang, personnage["status"] != "vivant", personnage["name"].lower(), {**infos, "distinctions": distinctions}))
    return [infos for *_cle, infos in sorted(rangs, key=lambda item: item[:3])]

def residents_count(db: Session, residence: str):
    # { id du lieu: nombre d'habitants } pour la carte
    if residence not in RESIDENCES:
        raise HTTPException(status_code=404, detail="Type de lieu inconnu")
    counts = {}
    for personnage in db.exec(select(models.Personnages)).all():
        ID = getattr(personnage, f"{residence}_id")
        if ID:
            counts[ID] = counts.get(ID, 0) + 1
    return counts

def _salon_infos(link: models.PersonnageMessages):
    # Salon du serveur d'un message signé : { cle, label, fil_id, fil_title, href } ; None pour un message de journal
    if not link.salon:
        return None
    infos = salons_lecture.SALONS.get(link.salon, {})
    forum = bool(infos.get("forum"))
    return {
        "cle": link.salon,
        "label": infos.get("label", link.salon),
        "fil_id": link.channel_id if forum else None,
        "fil_title": link.channel_title if forum else None,
        "href": f"/bibliotheque/salon/{link.salon}/fil/{link.channel_id}" if forum else f"/bibliotheque/salon/{link.salon}",
    }

def link_infos(db: Session, link: models.PersonnageMessages):
    journal = get_journal(db, link.journal_id) if link.journal_id else None
    return {
        "id": link.id,
        "personnage_id": link.personnage_id,
        "message_id": link.message_id,
        "excerpt": link.excerpt,
        "message_timestamp": link.message_timestamp,
        "linked_at": link.linked_at,
        "journal": {"id": journal.id, "title": journal.title} if journal else None,
        "salon": _salon_infos(link),
    }

def read_personnage(db: Session, ID: int):
    personnage = _require_personnage(db, ID)
    links = sorted(_links_of_personnage(db, personnage.id), key=lambda link: link.message_timestamp or link.linked_at, reverse=True)
    return {**personnage_infos(db, personnage), "messages": [link_infos(db, link) for link in links]}

#endregion
#region Écriture

def _check_values(db: Session, personnage: models.Personnages):
    personnage.name = (personnage.name or "").strip()
    if not personnage.name:
        raise HTTPException(status_code=400, detail="Donnez un nom à votre personnage")
    if len(personnage.name) > NAME_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom d'un personnage ne dépasse pas {NAME_MAX} caractères")
    personnage.grade = (personnage.grade or "").strip() or None
    if personnage.grade and len(personnage.grade) > GRADE_MAX:
        raise HTTPException(status_code=400, detail=f"Le grade ne dépasse pas {GRADE_MAX} caractères")
    if personnage.status not in STATUTS:
        raise HTTPException(status_code=400, detail="Statut inconnu : vivant, mort ou disparu")
    if personnage.image_url and not personnage.image_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Le portrait doit être l'adresse d'une image (https://…)")
    if personnage.status == "vivant":
        personnage.date_deces = None
    if personnage.date_naissance and personnage.date_deces and personnage.date_deces < personnage.date_naissance:
        raise HTTPException(status_code=400, detail="La date de décès précède la date de naissance")
    for kind, config in REFERENTIELS.items():
        ID = getattr(personnage, config["column"])
        if ID and not db.get(config["model"], ID):
            raise HTTPException(status_code=404, detail=f"Cette {config['label']} n'existe pas")
    if personnage.religion_id and not db.get(models.Religions, personnage.religion_id):
        raise HTTPException(status_code=404, detail="Cette religion n'existe pas")

def _apply_skin(db: Session, personnage: models.Personnages, a_supprimer: list):
    personnage.skin_source = personnage.skin_source or "aucun"
    if personnage.skin_source not in SKIN_SOURCES:
        raise HTTPException(status_code=400, detail="Skin inconnu : aucun, minecraft, lien ou fichier")
    if personnage.skin_source == "fichier" and not personnage.skin_fichier:
        raise HTTPException(status_code=400, detail="Envoyez d'abord le fichier de skin")
    if personnage.skin_source != "fichier" and personnage.skin_fichier:
        # Autre source choisie : le fichier envoyé ne sert plus
        a_supprimer.append(personnage.skin_fichier)
        personnage.skin_fichier = None
    if personnage.skin_source == "lien":
        if not personnage.skin_url or not personnage.skin_url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="Indiquez l'adresse du fichier de skin (https://…)")
    else:
        personnage.skin_url = None
    personnage.minecraft_uuid = None
    if personnage.skin_source == "minecraft":
        # Skin du compte Minecraft lié au joueur du personnage (pas à celui qui modifie, s'il est administrateur)
        statement = select(models.UserPlatforms).where(models.UserPlatforms.user_id == personnage.user_id, models.UserPlatforms.platform == "microsoft")
        link = db.exec(statement).first()
        if not link:
            raise HTTPException(status_code=400, detail="Liez d'abord un compte Minecraft depuis le profil pour utiliser son skin")
        personnage.minecraft_uuid = link.uid

def _apply_residence(db: Session, personnage: models.Personnages, user: schemas.Users | None = None, civilisation_avant: int | None = None):
    # Du plus précis au plus large : le quartier donne sa ville, la ville sa civilisation.
    # Seul un membre de la civilisation (ou un administrateur) y installe un personnage ; un personnage qui y résidait
    # déjà (civilisation_avant) y reste même si son joueur l'a quittée.
    if personnage.quartier_id:
        quartier = get_quartier_by_id(db, personnage.quartier_id)
        if not quartier:
            raise HTTPException(status_code=404, detail="Ce quartier n'existe pas")
        if personnage.ville_id and quartier.ville_id != personnage.ville_id:
            raise HTTPException(status_code=400, detail="Ce quartier n'appartient pas à la ville choisie")
        personnage.ville_id = quartier.ville_id
    if personnage.ville_id:
        ville = get_ville_by_id(db, personnage.ville_id)
        if not ville:
            raise HTTPException(status_code=404, detail="Cette ville n'existe pas")
        if personnage.civilisation_id and ville.civilisation_id != personnage.civilisation_id:
            raise HTTPException(status_code=400, detail="Cette ville n'appartient pas à la civilisation choisie")
        personnage.civilisation_id = ville.civilisation_id
    if personnage.civilisation_id and not get_civilisation_by_id(db, personnage.civilisation_id):
        raise HTTPException(status_code=404, detail="Cette civilisation n'existe pas")
    if (user and not user.is_admin and personnage.civilisation_id and personnage.civilisation_id != civilisation_avant
            and not get_member_of_civilisation(db, personnage.civilisation_id, personnage.user_id)):
        raise HTTPException(status_code=403, detail="Votre personnage ne peut résider que dans une civilisation dont vous êtes membre : demandez d'abord à la rejoindre")

def _save(db: Session, personnage: models.Personnages, a_supprimer: list | None = None, user: schemas.Users | None = None, civilisation_avant: int | None = None):
    # a_supprimer : fichiers remplacés, effacés du disque seulement une fois l'enregistrement validé
    a_supprimer = a_supprimer if a_supprimer is not None else []
    try:
        _check_values(db, personnage)
        _apply_skin(db, personnage, a_supprimer)
        _apply_residence(db, personnage, user, civilisation_avant)
    except HTTPException:
        # Les valeurs refusées ne doivent pas rester sur l'objet si la session sert encore
        db.rollback()
        raise
    db.add(personnage)
    db.commit()
    db.refresh(personnage)
    for nom in a_supprimer:
        fichiers.supprimer(DOSSIER, nom)
    return personnage_infos(db, personnage)

def _save_historique(db: Session, auteur: schemas.Users, personnage: models.Personnages, avant: dict, *args, **kwargs):
    # _save puis inscription des champs changés dans l'historique de la fiche (crud_historique)
    infos = _save(db, personnage, *args, **kwargs)
    crud_historique.enregistrer(db, auteur, "personnage", personnage.id, avant, personnage)
    return infos

def create_personnage(db: Session, user: schemas.Users, body: schemas.PersonnageCreate):
    values = body.model_dump()
    values["status"] = values.get("status") or "vivant"
    return _save(db, models.Personnages(**values, user_id=user.id, created_at=dt.datetime.now()), user=user)

def update_personnage(db: Session, user: schemas.Users, ID: int, body: schemas.PersonnageUpdate):
    personnage = _require_personnage(db, ID)
    _require_rights(user, personnage)
    avant = crud_historique.instantane_fiche("personnage", personnage)
    civilisation_avant = personnage.civilisation_id
    values = body.model_dump(exclude_unset=True)
    # Changer de civilisation (ou de ville) sans préciser la suite efface la ville et le quartier devenus incohérents
    if "civilisation_id" in values and values["civilisation_id"] != personnage.civilisation_id and "ville_id" not in values:
        values.update(ville_id=None, quartier_id=None)
    if "ville_id" in values and values["ville_id"] != personnage.ville_id and "quartier_id" not in values:
        values["quartier_id"] = None
    a_supprimer = []
    if values.get("image_url") and personnage.image_fichier:
        # Un lien de portrait remplace l'image envoyée
        a_supprimer.append(personnage.image_fichier)
        personnage.image_fichier = None
    for key, value in values.items():
        if key in ("name", "status", "skin_source") and value is None:
            continue
        setattr(personnage, key, value)
    personnage.updated_at = dt.datetime.now()
    return _save_historique(db, user, personnage, avant, a_supprimer, user=user, civilisation_avant=civilisation_avant)

def delete_personnage(db: Session, user: schemas.Users, ID: int):
    personnage = _require_personnage(db, ID)
    _require_rights(user, personnage)
    for link in _links_of_personnage(db, personnage.id):
        db.delete(link)
    crud_nettoyage.supprimer_liens_livres(db, "personnage", personnage.id)
    crud_nettoyage.detacher_personnage(db, personnage.id)
    db.delete(personnage)
    db.commit()
    fichiers.supprimer(DOSSIER, personnage.image_fichier)
    fichiers.supprimer(DOSSIER, personnage.skin_fichier)
    return {"text": f"{personnage.name} a été supprimé"}

def envoyer_portrait(db: Session, user: schemas.Users, ID: int, contenu: bytes):
    # PNG, JPEG ou WebP de 5 Mo au plus ; remplace le lien et l'image précédente
    personnage = _require_personnage(db, ID)
    _require_rights(user, personnage)
    avant = crud_historique.instantane_fiche("personnage", personnage)
    ancien = personnage.image_fichier
    personnage.image_fichier = fichiers.enregistrer(DOSSIER, contenu, libelle="Le portrait")
    personnage.image_url = None
    personnage.updated_at = dt.datetime.now()
    return _save_historique(db, user, personnage, avant, [ancien] if ancien else [])

def retirer_portrait(db: Session, user: schemas.Users, ID: int):
    personnage = _require_personnage(db, ID)
    _require_rights(user, personnage)
    avant = crud_historique.instantane_fiche("personnage", personnage)
    ancien = personnage.image_fichier
    personnage.image_fichier = None
    return _save_historique(db, user, personnage, avant, [ancien] if ancien else [])

def envoyer_skin(db: Session, user: schemas.Users, ID: int, contenu: bytes):
    # PNG aux dimensions d'un skin Minecraft ; devient la source du skin
    personnage = _require_personnage(db, ID)
    _require_rights(user, personnage)
    avant = crud_historique.instantane_fiche("personnage", personnage)
    if fichiers.format_image(contenu) == "png" and fichiers.dimensions_png(contenu) not in SKIN_DIMENSIONS:
        largeur, hauteur = fichiers.dimensions_png(contenu) or (0, 0)
        raise HTTPException(status_code=400, detail=f"Un skin Minecraft mesure 64 × 64 pixels (ou 64 × 32) : celui-ci fait {largeur} × {hauteur}")
    ancien = personnage.skin_fichier
    personnage.skin_fichier = fichiers.enregistrer(DOSSIER, contenu, formats=("png",), max_octets=SKIN_MAX_OCTETS, libelle="Le skin")
    personnage.skin_source = "fichier"
    personnage.updated_at = dt.datetime.now()
    return _save_historique(db, user, personnage, avant, [ancien] if ancien else [])

def chemin_fichier(nom: str) -> str:
    return fichiers.chemin(DOSSIER, nom)

#endregion
#region Messages de journaux

def _discord_uid(db: Session, user: schemas.Users):
    statement = select(models.UserPlatforms).where(models.UserPlatforms.user_id == user.id, models.UserPlatforms.platform == "discord")
    link = db.exec(statement).first()
    return link.uid if link else None

def _channel_message(channelID: str, messageID: str, lieu: str):
    # Seul le message visé est relu sur Discord ; lieu : « ce journal », « ce salon », « ce fil »
    try:
        message = get_channel_message(channelID, messageID)
    except Exception as error:
        print(f"Lecture du message {messageID} du salon {channelID} impossible : {error}")
        raise HTTPException(status_code=502, detail="Impossible de lire ce message sur Discord : réessayez dans un instant")
    if not message:
        raise HTTPException(status_code=404, detail=f"Ce message n'existe pas (ou plus) dans {lieu}")
    return message

def _cible(db: Session, body: schemas.PersonnageMessageLink) -> dict:
    # Où est le message à signer : { journal_id, salon, channel_id (salon Discord à lire), channel_title, lieu }
    if body.salon:
        try:
            salon, channel_id = salons_lecture.salon(body.salon)
        except salons_lecture.SalonInconnu:
            raise HTTPException(status_code=404, detail="Ce salon n'est pas relié au site")
        if not salon["forum"]:
            return {"journal_id": None, "salon": salon["cle"], "channel_id": channel_id, "channel_title": None, "lieu": "ce salon"}
        if not body.fil_id:
            raise HTTPException(status_code=400, detail="Indiquez le fil du forum où se trouve ce message")
        try:
            fil = salons_lecture.fil(salon["cle"], body.fil_id)
        except salons_lecture.FilInconnu:
            raise HTTPException(status_code=404, detail="Ce fil n'existe pas dans ce forum")
        except messages_journaux.LectureImpossible:
            raise HTTPException(status_code=502, detail="Impossible de lire ce forum sur Discord : réessayez dans un instant")
        return {"journal_id": None, "salon": salon["cle"], "channel_id": str(fil["id"]), "channel_title": fil.get("name"), "lieu": "ce fil"}
    if body.journal_id is None:
        raise HTTPException(status_code=400, detail="Indiquez le journal ou le salon où se trouve ce message")
    journal = get_journal(db, body.journal_id)
    if not journal:
        raise HTTPException(status_code=404, detail="Ce journal n'existe pas")
    if not journal.uid:
        raise HTTPException(status_code=400, detail="Ce journal n'est relié à aucun salon Discord")
    return {"journal_id": journal.id, "salon": None, "channel_id": journal.uid, "channel_title": None, "lieu": "ce journal"}

def _parse_timestamp(value):
    try:
        timestamp = dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(dt.timezone.utc).replace(tzinfo=None) if timestamp.tzinfo else timestamp

def _excerpt(message: dict):
    text = (message.get("content") or "").strip()
    if not text and message.get("attachments"):
        text = f"📎 {message['attachments'][0].get('filename') or 'Pièce jointe'}"
    return text if len(text) <= EXCERPT_MAX else f"{text[:EXCERPT_MAX - 1].rstrip()}…"

def _message_link(db: Session, cible: dict, messageID: str):
    lieu = models.PersonnageMessages.journal_id == cible["journal_id"] if cible["journal_id"] is not None else models.PersonnageMessages.channel_id == cible["channel_id"]
    statement = select(models.PersonnageMessages).where(lieu, models.PersonnageMessages.message_id == str(messageID))
    return db.exec(statement).first()

def link_message(db: Session, user: schemas.Users, body: schemas.PersonnageMessageLink):
    personnage = _require_personnage(db, body.personnage_id)
    # Un administrateur du site choisit parmi tous les personnages
    if not can_manage(user, personnage):
        raise HTTPException(status_code=403, detail="Vous ne pouvez associer vos messages qu'à vos propres personnages")
    cible = _cible(db, body)
    uid = _discord_uid(db, user)
    if not uid:
        raise HTTPException(status_code=400, detail="Liez votre compte Discord depuis votre profil pour associer vos messages à vos personnages")

    message = _channel_message(cible["channel_id"], body.message_id, cible["lieu"])
    if str((message.get("author") or {}).get("id")) != uid:
        raise HTTPException(status_code=403, detail="Seul l'auteur Discord de ce message peut l'associer à un personnage")

    link = _message_link(db, cible, body.message_id) or models.PersonnageMessages(message_id=str(body.message_id), author_uid=uid)
    link.journal_id = cible["journal_id"]
    link.salon = cible["salon"]
    # Un message de journal garde son salon dans le journal (uid) : channel_id ne sert qu'aux salons du serveur
    link.channel_id = cible["channel_id"] if cible["salon"] else None
    link.channel_title = cible["channel_title"]
    link.personnage_id = personnage.id
    link.author_uid = uid
    link.excerpt = _excerpt(message)
    link.message_timestamp = _parse_timestamp(message.get("timestamp"))
    link.linked_by = user.id
    link.linked_at = dt.datetime.now()
    db.add(link)
    db.commit()
    db.refresh(link)
    return {"text": f"Le message est désormais signé par {personnage.name}", "lien": link_infos(db, link)}

def unlink_message(db: Session, user: schemas.Users, linkID: int):
    link = db.exec(select(models.PersonnageMessages).where(models.PersonnageMessages.id == linkID)).first()
    if not link:
        raise HTTPException(status_code=404, detail="Ce message n'est associé à aucun personnage")
    personnage = get_personnage(db, link.personnage_id) if link.personnage_id else None
    allowed = user.is_admin or (personnage and personnage.user_id == user.id) or _discord_uid(db, user) == link.author_uid
    if not allowed:
        raise HTTPException(status_code=403, detail="Seuls l'auteur du message et le joueur du personnage peuvent retirer cette association")
    db.delete(link)
    db.commit()
    return {"text": "Le message n'est plus associé à ce personnage"}

def links_of_journal(db: Session, journalID: int):
    # Associations d'un journal, pour afficher les personnages dans le fil des messages
    return _links_result(db, select(models.PersonnageMessages).where(models.PersonnageMessages.journal_id == journalID))

def links_of_salon(db: Session, cle: str, filID: str | None = None):
    # Associations d'un salon du serveur, ou d'un fil de son forum, même format que links_of_journal
    try:
        salon, channel_id = salons_lecture.salon(cle)
    except salons_lecture.SalonInconnu:
        raise HTTPException(status_code=404, detail="Ce salon n'est pas relié au site")
    if salon["forum"] and not filID:
        raise HTTPException(status_code=400, detail="Indiquez le fil du forum")
    channel = str(filID) if salon["forum"] else channel_id
    statement = select(models.PersonnageMessages).where(models.PersonnageMessages.salon == cle, models.PersonnageMessages.channel_id == channel)
    return _links_result(db, statement)

def _links_result(db: Session, statement):
    result = []
    for link in db.exec(statement).all():
        personnage = get_personnage(db, link.personnage_id) if link.personnage_id else None
        if not personnage:
            continue
        result.append({
            "id": link.id,
            "message_id": link.message_id,
            "author_uid": link.author_uid,
            "user_id": personnage.user_id,
            "personnage": {
                "id": personnage.id, "name": personnage.name, "image_url": personnage.image_url,
                "minecraft_uuid": personnage.minecraft_uuid, "status": personnage.status,
            },
        })
    return result

#endregion
