"""
Score RP côté base de données : lecture des scores et déclaration des bâtiments (lot 4 de PLAN_SCORE_RP.md).

- Lecture : le score d'une ville (ses bâtiments, ses chaînes, ses totaux) et celui d'une civilisation (villes et groupes
  de villes reliées). La liste des bâtiments et les totaux suivent la visibilité de la ville ; les chaînes (sources,
  items donnés), l'inventaire et les anomalies sont réservés aux membres de la civilisation, à ses dirigeants, aux
  modérateurs RP et aux administrateurs.
- Déclaration : les dirigeants de la civilisation (Fondateur, Admin), les modérateurs RP et les administrateurs
  ajoutent, modifient et suppriment les bâtiments, choisissent les sources d'un bâtiment à bonus et répartissent les
  items finis d'un producteur. Aucune validation : tout compte aussitôt.
- Chaque modification est faite dans la session, recalculée, puis refusée si elle crée une anomalie (règle enfreinte,
  voir calcul.nouvelles_anomalies) ; sinon validée et inscrite dans l'historique de la ville (action « batiments »).
- Ce qu'une modification rend impossible est retiré au passage plutôt que refusé, comme le prévoit SCORE_RP.md
  (« il peut à tout moment retirer une source ») : une source retirée ou supprimée fait perdre au bâtiment à bonus ses
  derniers items donnés ; un pâturage qui perd des animaux perd ses dernières alimentations.

Le type d'un bâtiment ne change pas (le supprimer et en déclarer un autre), ni sa ville.

Connexions (lot 6) : route ou liaison maritime entre deux villes, déclarée par les dirigeants de l'une d'elles.
- Entre deux villes d'une même civilisation : ouverte aussitôt, elle réunit leurs points (groupes de calcul.py).
- Entre deux civilisations : proposée, puis acceptée ou refusée par les dirigeants de l'autre (notification) ; elle
  ne réunit pas de points et servira au commerce (lot 7). Un modérateur RP qui agit pour les deux côtés l'ouvre aussitôt.
- Coupée par l'un des deux côtés (`coupe_par`), seul ce côté la rouvre. Une connexion occupée (lot 8) ne se coupe ni ne
  se supprime.
- Les règles (cartographe, ports, phares, bateaux) sont vérifiées aux deux bouts : `_appliquer` charge aussi les
  civilisations voisines, pour qu'un port ou un cartographe dont dépend une connexion ne puisse pas être supprimé.

Commerce (lot 7) : une civilisation cède à une autre, reliée par une liaison commerciale (route avec caravanier, ou
liaison maritime avec un bateau dans son port), des places libres de ses sources ou des bonus inutilisés de ses
producteurs, jusqu'à une date RP qu'elle fixe (`temporalite.fin_de_jour_rp` en donne l'instant réel).
- La cession réserve aussitôt ces places ou ces bonus chez le cédant, jusqu'à son terme ; il ne peut ni les reprendre,
  ni supprimer le bâtiment cédé, ni lui retirer de quoi produire ce qu'il a cédé.
- L'acheteur branche ce qu'il a reçu sur ses propres bâtiments (`utiliser_cession`) : une place de source alimente un
  bâtiment à bonus, un bonus renforce un bâtiment du type voulu. Il peut renoncer à la cession à tout moment.
- À son terme, la cession est close au passage suivant (`cloturer_echues`, appelée à la lecture des scores : pas de
  tâche planifiée) ; d'ici là, le calcul l'ignore déjà (`charger` ne lit que les cessions en cours). Les deux
  civilisations sont prévenues.
- Le calcul charge ensemble toutes les civilisations liées par des cessions en cours (de proche en proche), pour que
  le score de chacune tienne compte de ce qu'elle a cédé ou acheté.

Effets sur le reste du site (lot 5) — le score remplace l'ancien comptage des lits :
- population d'une ville = ses UC (arrondies à l'unité inférieure), écrite dans `villes.population` à chaque
  modification de ses bâtiments et au démarrage (`synchroniser`) : toutes les pages qui lisent la population lisent donc
  les UC ; elle ne se saisit plus nulle part ;
- religions d'une ville = celles de ses bâtiments religieux, influence = part de leurs UR (en %), écrite dans
  `villesreligions` de la même façon (les quartiers gardent leur saisie manuelle : ils n'ont pas de bâtiments) ;
- armée autorisée d'une ville = ses UM retenues (`armee_ville`, pour crud_troupes) ;
- capitale : seule une ville qui a un hôtel de ville ou une maison du conseil peut le devenir (`peut_etre_capitale`).
"""
import datetime as dt
import json
import math

from fastapi import HTTPException
from sqlmodel import Session, select, col

from ...db import models
from .. import crud, crud_historique, crud_nettoyage, crud_notifications, temporalite
from ..crud_conflits import can_manage_entity, is_moderateur
from . import catalogue as cat
from .ancien_calcul import Alimentation, Batiment, Cession, Connexion, Etat, ItemDonne, calculer, nouvelles_anomalies

NOM_MAX = 100
ANIMAUX_MAX = 10000
CONNEXIONS_ACTIVES = ("proposee", "ouverte", "coupee", "occupee")


#region Chargement

def lire_animaux(texte: str | None) -> dict:
    try:
        animaux = json.loads(texte) if texte else {}
    except (TypeError, ValueError):
        return {}
    return {espece: int(nombre) for espece, nombre in animaux.items() if isinstance(nombre, (int, float))} if isinstance(animaux, dict) else {}

def _villes(db: Session, civilisationID: int) -> list[models.Villes]:
    return crud.get_villes_by_civilisation_id(db, civilisationID, limit=100000)

def _batiments_db(db: Session, villeIDs: list[int]) -> list[models.ScoreBatiments]:
    if not villeIDs:
        return []
    return db.exec(select(models.ScoreBatiments).where(col(models.ScoreBatiments.ville_id).in_(villeIDs))
                   .order_by(models.ScoreBatiments.id)).all()

def cessions_en_cours(db: Session, civilisationID: int | None = None) -> list[models.ScoreCessions]:
    """Cessions actives et pas encore échues (de la civilisation, comme cédante ou acheteuse, si elle est donnée)."""
    C = models.ScoreCessions
    conditions = [C.status == "active", col(C.fin_at).is_(None) | (col(C.fin_at) > dt.datetime.now())]
    if civilisationID:
        conditions.append((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID))
    return db.exec(select(C).where(*conditions).order_by(C.id)).all()

def fin_garde(c: models.ScoreConnexions) -> dt.datetime | None:
    """Jusqu'à quand un entrepôt garde les items d'une connexion coupée (None si elle n'est pas coupée)."""
    if c.status != "coupee" or not c.coupe_at:
        return None
    return c.coupe_at + temporalite.duree_jours_rp(cat.ALERTE_ENTREPOT_JOURS_RP)

def connexion_gardee(c: models.ScoreConnexions) -> bool:
    fin = fin_garde(c)
    return fin is not None and dt.datetime.now() < fin

def rafraichir_catalogue(db: Session) -> None:
    """Relit dans le catalogue, avant un calcul ou une lecture, les réglages des administrateurs (bâtiments et taux,
    score_rp/admin.py) puis les monuments retenus (score_rp/monuments.py)."""
    cat.appliquer_reglages(db.exec(select(models.ScoreCatalogueBatiments)).all(), db.exec(select(models.ScoreReglages)).all())
    M = models.ScoreMonuments
    cat.enregistrer_monuments(db.exec(select(M).where(M.status == "retenu").order_by(M.id)).all())

def charger(db: Session, civilisationID: int, avec=()):
    """(etat, villes, batiments) d'une civilisation (et des civilisations `avec`, pour vérifier une connexion entre
    elles, et de celles qui lui sont liées par des cessions en cours, de proche en proche) : l'état pour le calcul, et
    les lignes de la base par identifiant. `villes` contient donc aussi celles des autres civilisations chargées."""
    rafraichir_catalogue(db)
    civilisations = list(dict.fromkeys([civilisationID, *[c for c in avec if c]]))
    cessions = {}
    a_voir = list(civilisations)
    while a_voir:
        for cession in cessions_en_cours(db, a_voir.pop()):
            cessions[cession.id] = cession
            for autre in (cession.cedant_id, cession.acheteur_id):
                if autre not in civilisations:
                    civilisations.append(autre)
                    a_voir.append(autre)
    villes = {}
    for civID in civilisations:
        villes.update({ville.id: ville for ville in _villes(db, civID)})
    batiments = {b.id: b for b in _batiments_db(db, list(villes))}
    ids = list(batiments)
    alimentations = db.exec(select(models.ScoreAlimentations).where(col(models.ScoreAlimentations.bonus_id).in_(ids))).all() if ids else []
    items = db.exec(select(models.ScoreItems).where(col(models.ScoreItems.producteur_id).in_(ids))).all() if ids else []
    connexions = db.exec(select(models.ScoreConnexions).where(
        (col(models.ScoreConnexions.ville_a).in_(list(villes))) | (col(models.ScoreConnexions.ville_b).in_(list(villes))),
        col(models.ScoreConnexions.status).in_(CONNEXIONS_ACTIVES),
    )).all() if villes else []
    etat = Etat(
        villes={villeID: ville.civilisation_id for villeID, ville in villes.items()},
        batiments=[Batiment(id=b.id, ville_id=b.ville_id, type=b.type, religion_id=b.religion_id,
                            animaux=lire_animaux(b.animaux), occupe=b.occupe_par is not None) for b in batiments.values()],
        # Ce qu'une cession close ou échue avait branché n'est plus lu (cloturer_echues le supprimera)
        alimentations=[Alimentation(id=a.id, source_id=a.source_id, bonus_id=a.bonus_id, item=a.item, cession_id=a.cession_id)
                       for a in alimentations if a.source_id in batiments and (a.cession_id is None or a.cession_id in cessions)],
        items=[ItemDonne(id=i.id, producteur_id=i.producteur_id, receveur_id=i.receveur_id, cession_id=i.cession_id)
               for i in items if i.receveur_id in batiments and (i.cession_id is None or i.cession_id in cessions)],
        connexions=[Connexion(id=c.id, ville_a=c.ville_a, ville_b=c.ville_b, etat=c.status, type=c.type, longueur=c.longueur,
                              relais=c.relais or 0, bateau_a=bool(c.bateau_a), bateau_b=bool(c.bateau_b),
                              caravanier=bool(c.caravanier), gardee=connexion_gardee(c)) for c in connexions],
        cessions=[Cession(id=c.id, cedant_id=c.cedant_id, acheteur_id=c.acheteur_id, batiment_id=c.batiment_id, nombre=c.nombre)
                  for c in cessions.values()],
    )
    return etat, villes, batiments

#endregion
#region Droits

def peut_modifier(db: Session, user, civilisationID: int | None) -> bool:
    if not user or user.is_disabled or not civilisationID:
        return False
    return is_moderateur(user) or can_manage_entity(db, user, "civilisation", civilisationID)

def peut_voir_details(db: Session, user, civilisationID: int | None) -> bool:
    if not user or user.is_disabled or not civilisationID:
        return False
    if peut_modifier(db, user, civilisationID):
        return True
    return crud.get_member_of_civilisation(db, civilisationID, user.id) is not None

def _ville_visible(db: Session, user, ville: models.Villes) -> bool:
    return crud_historique.peut_voir(db, user, "ville", ville)

def _require_ville(db: Session, user, villeID: int) -> models.Villes:
    ville = crud.get_ville_by_id(db, villeID)
    if not ville or not _ville_visible(db, user, ville):
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    return ville

def _require_modifier(db: Session, user, civilisationID: int | None):
    if not peut_modifier(db, user, civilisationID):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation et les modérateurs RP peuvent déclarer ses bâtiments")

def _require_batiment(db: Session, user, batimentID: int) -> tuple[models.ScoreBatiments, models.Villes]:
    batiment = db.get(models.ScoreBatiments, batimentID)
    ville = crud.get_ville_by_id(db, batiment.ville_id) if batiment else None
    if not batiment or not ville:
        raise HTTPException(status_code=404, detail="Le bâtiment n'existe pas")
    _require_modifier(db, user, ville.civilisation_id)
    return batiment, ville

#endregion
#region Lecture

def label_batiment(b) -> str:
    return (cat.batiment(b.type) or {}).get("label", b.type)

def _religions(db: Session, ids) -> dict:
    religions = {}
    for religionID in {i for i in ids if i}:
        religion = crud.get_religion_by_id(db, religionID)
        if religion:
            religions[religionID] = {"id": religion.id, "title": religion.title, "color": religion.color, "icon": religion.icon}
    return religions

def _anomalies_par_batiment(resultat: dict, etat: Etat) -> dict:
    # Une anomalie d'alimentation est rattachée au bâtiment à bonus, celle d'un item à son producteur
    bonus = {a.id: a.bonus_id for a in etat.alimentations}
    producteurs = {i.id: i.producteur_id for i in etat.items}
    par_batiment = {}
    for anomalie in resultat["anomalies"]:
        batimentID = anomalie.get("batiment_id") or bonus.get(anomalie.get("alimentation_id")) or producteurs.get(anomalie.get("item_id"))
        if batimentID:
            par_batiment.setdefault(batimentID, []).append(anomalie["message"])
    return par_batiment

def _batiment_infos(b: models.ScoreBatiments, resultat: dict, etat: Etat, religions: dict, villes: dict, details: bool, anomalies: dict, db: Session | None = None) -> dict:
    info = cat.batiment(b.type) or {}
    calcul = resultat["batiments"].get(b.id, {})
    infos = {
        "id": b.id,
        "nom": b.nom,
        "type": b.type,
        "label": label_batiment(b),
        "categorie": info.get("categorie"),
        "ville_id": b.ville_id,
        "ville": villes[b.ville_id].title if b.ville_id in villes else None,
        "religion": religions.get(b.religion_id),
        "animaux": lire_animaux(b.animaux) or None,
        "interieur_remparts": b.interieur_remparts,
        "occupe": b.occupe_par is not None,
        "occupe_par": _civilisation_courte(db, b.occupe_par) if b.occupe_par and db else None,
        "actif": calcul.get("actif", False),
        "points": calcul.get("points") or {},
    }
    if details:
        for cle in ("places", "places_libres", "places_cedees", "items_produits", "bonus_inutilises", "bonus_cedes", "items_recus"):
            if cle in calcul:
                infos[cle] = calcul[cle]
        if info.get("categorie") == "bonus":
            # Sources propres ; les places achetées se gèrent dans le commerce de la civilisation
            infos["sources"] = [a.source_id for a in sorted(etat.alimentations, key=lambda a: a.id) if a.bonus_id == b.id and a.cession_id is None]
            infos["sources_achetees"] = sum(1 for a in etat.alimentations if a.bonus_id == b.id and a.cession_id is not None)
        if b.type in cat.receveurs():
            infos["items_achetes"] = sum(1 for i in etat.items if i.receveur_id == b.id and i.cession_id is not None)
            # Items qui ne passent plus (connexion coupée depuis peu) mais que l'entrepôt de la ville garde encore
            infos["items_gardes"] = sum(1 for i in etat.items if i.receveur_id == b.id and resultat["items"].get(i.id, {}).get("garde"))
        if cat.est_producteur(b.type):
            repartition = {}
            for item in sorted(etat.items, key=lambda i: i.id):
                if item.producteur_id == b.id and item.cession_id is None:
                    detail = resultat["items"].get(item.id, {})
                    entree = repartition.setdefault(item.receveur_id, {"receveur_id": item.receveur_id, "nombre": 0, "points": 0})
                    entree["nombre"] += 1
                    entree["points"] += detail.get("points", 0)
            infos["items"] = list(repartition.values())
            infos["item"] = cat.item_fini(b.type)
        if b.id in anomalies:
            infos["anomalies"] = anomalies[b.id]
    return infos

def _religions_score(score: dict, religions: dict) -> list:
    return sorted(
        [{"religion": religions.get(religionID) or {"id": religionID, "title": "Sans religion"}, "UR": valeur}
         for religionID, valeur in score["UR"].items()],
        key=lambda r: -r["UR"],
    )

def score_ville(db: Session, user, villeID: int) -> dict:
    cloturer_echues(db)
    ville = _require_ville(db, user, villeID)
    civilisationID = ville.civilisation_id
    etat, villes, batiments = charger(db, civilisationID)
    resultat = calculer(etat)
    details = peut_voir_details(db, user, civilisationID)
    religions = _religions(db, [b.religion_id for b in batiments.values()])
    anomalies = _anomalies_par_batiment(resultat, etat) if details else {}

    groupeID = resultat["villes"][villeID]["groupe"]
    groupe = next(g for g in resultat["groupes"] if g["id"] == groupeID)
    visibles = {v.id for v in villes.values() if details or _ville_visible(db, user, v)}
    score = resultat["villes"][villeID]

    donnees = {
        "ville": {"id": ville.id, "title": ville.title, "civilisation_id": civilisationID},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "details": details,
        "score": {**score, "religions": _religions_score(score, religions)},
        "groupe": {
            "villes": [{"id": v, "title": villes[v].title} for v in groupe["villes"] if v in visibles],
            "total": groupe["total"],
            "partages": groupe["partages"],
            "plafond_UM": groupe["plafond_UM"],
            "UM_retenues": groupe["UM_retenues"],
        },
        "batiments": [_batiment_infos(b, resultat, etat, religions, villes, details, anomalies, db)
                      for b in batiments.values() if b.ville_id == villeID],
        "connexions": connexions_ville(db, user, ville, resultat, details),
    }
    if details:
        # Bâtiments des autres villes du groupe : sources et receveurs possibles pour les chaînes de cette ville
        donnees["autres_batiments"] = [_batiment_infos(b, resultat, etat, religions, villes, details, anomalies, db)
                                       for b in batiments.values() if b.ville_id != villeID and b.ville_id in groupe["villes"]]
        ici = {b.id for b in batiments.values() if b.ville_id == villeID}
        donnees["inventaire"] = {
            "places_libres": [p for p in resultat["inventaire"]["places_libres"] if p["source_id"] in ici],
            "bonus_inutilises": [p for p in resultat["inventaire"]["bonus_inutilises"] if p["producteur_id"] in ici],
        }
    return donnees

def score_civilisation(db: Session, user, civilisationID: int) -> dict:
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    cloturer_echues(db)
    etat, villes, batiments = charger(db, civilisationID)
    resultat = calculer(etat)
    details = peut_voir_details(db, user, civilisationID)
    # Les villes des civilisations liées par des cessions sont chargées aussi : seules les siennes s'affichent
    visibles = {v.id for v in villes.values() if v.civilisation_id == civilisationID and (details or _ville_visible(db, user, v))}
    religions = _religions(db, [b.religion_id for b in batiments.values()])
    total = resultat["civilisations"].get(civilisationID) or {"UC": 0, "UM": 0, "UR": {}, "UR_total": 0}
    nombre = {}
    for b in batiments.values():
        nombre[b.ville_id] = nombre.get(b.ville_id, 0) + 1
    return {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "details": details,
        # Total de toute la civilisation, villes privées comprises (comme la population officielle)
        "total": {**total, "religions": _religions_score(total, religions)},
        "villes": [
            {"id": villeID, "title": villes[villeID].title, "is_capital": villes[villeID].is_capital,
             "batiments": nombre.get(villeID, 0), "groupe": score["groupe"],
             **{cle: score[cle] for cle in ("UC", "UM", "UM_retenues", "UR_total")}}
            for villeID, score in sorted(resultat["villes"].items(), key=lambda e: villes[e[0]].title.lower())
            if villeID in visibles
        ],
        "groupes": [
            {"villes": [v for v in g["villes"] if v in visibles], "total": g["total"], "plafond_UM": g["plafond_UM"], "UM_retenues": g["UM_retenues"]}
            for g in resultat["groupes"] if g["civilisation_id"] == civilisationID and len([v for v in g["villes"] if v in visibles]) > 1
        ],
    }

#endregion
#region Déclaration

def _nom(valeur, type_: str) -> str:
    """Nom facultatif : laissé vide, le bâtiment prend le libellé de son type (« Forge », « Immeuble »…)."""
    nom = (valeur or "").strip() if isinstance(valeur, str) else ""
    if not nom:
        return (cat.batiment(type_) or {}).get("label", type_)
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom du bâtiment ne doit pas dépasser {NOM_MAX} caractères")
    return nom

def _champs(db: Session, type_: str, body: dict) -> dict:
    """Champs propres au type (religion, animaux) ; ceux qui ne le concernent pas sont vidés."""
    champs = (cat.batiment(type_) or {}).get("champs") or ()
    valeurs = {"religion_id": None, "animaux": None}
    if "religion" in champs:
        religionID = body.get("religion_id")
        if not religionID or not crud.get_religion_by_id(db, religionID):
            raise HTTPException(status_code=400, detail="Choisissez la religion du bâtiment")
        valeurs["religion_id"] = religionID
    if "animaux" in champs:
        animaux = body.get("animaux")
        if not isinstance(animaux, dict):
            raise HTTPException(status_code=400, detail="Indiquez les animaux du pâturage")
        propres = {}
        for espece, nombre in animaux.items():
            if espece not in cat.ESPECES:
                raise HTTPException(status_code=400, detail=f"Espèce inconnue : {espece}")
            if not isinstance(nombre, int) or isinstance(nombre, bool) or nombre < 0 or nombre > ANIMAUX_MAX:
                raise HTTPException(status_code=400, detail=f"Nombre de {cat.ESPECES[espece]['label'].lower()} invalide")
            if nombre:
                propres[espece] = nombre
        if not cat.especes_valides(propres):
            raise HTTPException(status_code=400, detail=f"Un pâturage abrite au moins {cat.ANIMAUX_MIN} animaux d'une même espèce")
        valeurs["animaux"] = json.dumps(propres, ensure_ascii=False)
    return valeurs

def description(db: Session, b: models.ScoreBatiments) -> str:
    """Texte lisible d'un bâtiment pour l'historique : « Immeuble », « Temple (Église de l'Aube) »."""
    texte = label_batiment(b)
    if b.religion_id:
        religion = crud.get_religion_by_id(db, b.religion_id)
        texte += f" ({religion.title if religion else 'religion supprimée'})"
    animaux = lire_animaux(b.animaux)
    if animaux:
        texte += " : " + ", ".join(f"{n} {cat.ESPECES[e]['label'].lower()}" for e, n in animaux.items() if e in cat.ESPECES)
    if b.interieur_remparts:
        texte += ", dans les remparts"
    return texte

def _noms(db: Session, ids) -> str | None:
    noms = []
    for batimentID in ids:
        b = db.get(models.ScoreBatiments, batimentID)
        noms.append(b.nom if b else f"n° {batimentID}")
    return ", ".join(noms) or None

def _repartition_texte(db: Session, items) -> str | None:
    compte = {}
    for item in items:
        compte[item.receveur_id] = compte.get(item.receveur_id, 0) + 1
    morceaux = []
    for receveurID, nombre in compte.items():
        b = db.get(models.ScoreBatiments, receveurID)
        nom = b.nom if b else f"n° {receveurID}"
        morceaux.append(f"{nombre} × {nom}" if nombre > 1 else nom)
    return ", ".join(morceaux) or None

def _noter(db: Session, user, villeID: int, champs: list):
    # L'historique ne doit jamais faire échouer la déclaration elle-même
    try:
        crud_historique.noter(db, user, "ville", villeID, [c for c in champs if c["avant"] != c["apres"]], action="batiments")
    except Exception as e:
        db.rollback()
        print(f"Historique des bâtiments non enregistré (ville {villeID}) : {e}")

def _champ(cle: str, label: str, avant, apres) -> dict:
    return {"champ": cle, "label": label, "format": "valeur", "avant": avant, "apres": apres}

def _appliquer(db: Session, civilisationID: int, modification, avec=()):
    """Applique `modification()` dans la session, refuse si elle crée une anomalie, sinon valide. `avec` : autres
    civilisations concernées (connexion entre deux civilisations, ou bâtiment d'une ville reliée à une autre)."""
    avec = tuple(c for c in avec if c and c != civilisationID) or _voisines(db, civilisationID)
    avant = calculer(charger(db, civilisationID, avec)[0])
    try:
        resultat = modification()
        db.flush()
        nouvelles = nouvelles_anomalies(avant, calculer(charger(db, civilisationID, avec)[0]))
        if nouvelles:
            messages = list(dict.fromkeys(a["message"] for a in nouvelles))
            raise HTTPException(status_code=400, detail=" ".join(messages))
        db.commit()
    except Exception:
        db.rollback()
        raise
    for civID in (civilisationID, *avec):
        synchroniser(db, civID)
    return resultat

def _voisines(db: Session, civilisationID: int) -> tuple:
    """Civilisations reliées à celle-ci par une connexion : un port ou un cartographe retiré peut rendre leur connexion
    invalide, il faut donc vérifier les deux bouts."""
    villes = [v.id for v in _villes(db, civilisationID)]
    if not villes:
        return ()
    C = models.ScoreConnexions
    autres = set()
    for c in db.exec(select(C).where(col(C.ville_a).in_(villes) | col(C.ville_b).in_(villes), col(C.status).in_(CONNEXIONS_ACTIVES))).all():
        for villeID in (c.ville_a, c.ville_b):
            ville = crud.get_ville_by_id(db, villeID)
            if ville and ville.civilisation_id and ville.civilisation_id != civilisationID:
                autres.add(ville.civilisation_id)
    return tuple(sorted(autres))

def _items_de(db: Session, producteurID: int, cessions: bool = False):
    I = models.ScoreItems
    conditions = [I.producteur_id == producteurID]
    if not cessions:
        conditions.append(I.cession_id.is_(None))
    return db.exec(select(I).where(*conditions).order_by(I.id)).all()

def _alimentations_de(db: Session, colonne, batimentID: int):
    A = models.ScoreAlimentations
    return db.exec(select(A).where(getattr(A, colonne) == batimentID).order_by(A.id)).all()

def _cede(db: Session, batimentID: int) -> int:
    """Places ou bonus de ce bâtiment réservés par des cessions en cours."""
    return sum(c.nombre for c in cessions_en_cours(db) if c.batiment_id == batimentID)

def _elaguer_items(db: Session, producteur: models.ScoreBatiments):
    # Un producteur ne donne pas plus d'items qu'il n'en produit, moins ce qu'il a cédé : ses derniers items donnés
    # partent (s'il ne produit même plus ce qu'il a cédé, le calcul refusera la modification)
    if cat.produit_sans_source(producteur.type):
        capacite = cat.ITEMS_PAR_PRODUCTEUR_SANS_SOURCE
    elif cat.est_producteur(producteur.type):
        capacite = len(_alimentations_de(db, "bonus_id", producteur.id))
    else:
        return
    for item in _items_de(db, producteur.id)[max(0, capacite - _cede(db, producteur.id)):]:
        db.delete(item)

def _elaguer_source(db: Session, source: models.ScoreBatiments):
    # Pâturage qui a changé d'animaux : les alimentations dont l'item n'est plus produit, puis celles au-delà de ses
    # places (moins les places cédées). Les places achetées par d'autres ne sont pas touchées : si le pâturage ne les
    # fournit plus, le calcul refuse la modification.
    produits = cat.items_bruts_produits(source.type, lire_animaux(source.animaux))
    places = cat.places_source(source.type, lire_animaux(source.animaux)) - _cede(db, source.id)
    gardees, touches = [], set()
    for alimentation in _alimentations_de(db, "source_id", source.id):
        if alimentation.cession_id is not None:
            continue
        if alimentation.item in produits and len(gardees) < places:
            gardees.append(alimentation)
        else:
            touches.add(alimentation.bonus_id)
            db.delete(alimentation)
    db.flush()
    for bonusID in touches:
        bonus = db.get(models.ScoreBatiments, bonusID)
        if bonus:
            _elaguer_items(db, bonus)

def creer_batiment(db: Session, user, body: dict) -> dict:
    ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    if not ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _require_modifier(db, user, ville.civilisation_id)
    type_ = body.get("type")
    if not cat.batiment(type_):
        raise HTTPException(status_code=400, detail="Choisissez un type de bâtiment de la liste")
    batiment = models.ScoreBatiments(
        ville_id=ville.id, type=type_, nom=_nom(body.get("nom"), type_), **_champs(db, type_, body),
        interieur_remparts=bool(body.get("interieur_remparts")) if body.get("interieur_remparts") is not None else None,
        created_by=user.id,
    )

    def ajouter():
        db.add(batiment)
        return batiment

    _appliquer(db, ville.civilisation_id, ajouter)
    db.refresh(batiment)
    _noter(db, user, ville.id, [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", None, description(db, batiment))])
    return score_ville(db, user, ville.id)

def modifier_batiment(db: Session, user, batimentID: int, body: dict) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if "type" in body and body["type"] != batiment.type:
        raise HTTPException(status_code=400, detail="Le type d'un bâtiment ne change pas : supprimez-le et déclarez-en un autre")
    if "ville_id" in body and body["ville_id"] != batiment.ville_id:
        raise HTTPException(status_code=400, detail="Un bâtiment ne change pas de ville : supprimez-le et déclarez-le dans l'autre")
    avant_texte, avant_nom = description(db, batiment), batiment.nom
    actuels = {"religion_id": batiment.religion_id, "animaux": lire_animaux(batiment.animaux)}
    valeurs = _champs(db, batiment.type, {**actuels, **{k: v for k, v in body.items() if k in actuels}})
    nom = _nom(body["nom"], batiment.type) if "nom" in body else batiment.nom

    def modifier():
        batiment.nom = nom
        batiment.religion_id, batiment.animaux = valeurs["religion_id"], valeurs["animaux"]
        if "interieur_remparts" in body:
            batiment.interieur_remparts = bool(body["interieur_remparts"]) if body["interieur_remparts"] is not None else None
        batiment.updated_at = dt.datetime.now()
        db.add(batiment)
        db.flush()
        if batiment.type == "paturage":
            _elaguer_source(db, batiment)

    _appliquer(db, ville.civilisation_id, modifier)
    db.refresh(batiment)
    apres_texte = description(db, batiment)
    champs = [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", avant_texte, apres_texte)]
    if nom != avant_nom:
        champs.append(_champ(f"nom-{batiment.id}", f"Nom du bâtiment « {batiment.nom} »", avant_nom, nom))
    _noter(db, user, ville.id, champs)
    return score_ville(db, user, ville.id)

def supprimer_batiment(db: Session, user, batimentID: int) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if batiment.occupe_par is not None or db.exec(select(models.ScoreOccupations).where(
            models.ScoreOccupations.batiment_id == batiment.id, models.ScoreOccupations.status == "contestee")).first():
        raise HTTPException(status_code=400, detail="Ce bâtiment est occupé (ou sa reprise est contestée) : reprenez-le d'abord en RP")
    cedes = [c for c in cessions_en_cours(db) if c.batiment_id == batiment.id]
    if cedes:
        acheteur = crud.get_civilisation_by_id(db, cedes[0].acheteur_id)
        raise HTTPException(status_code=400, detail=f"Ce bâtiment est cédé à {acheteur.title if acheteur else 'une autre civilisation'} "
                                                    f"jusqu'au {temporalite.date_rp_texte(cedes[0].fin_rp)} : il ne peut pas être supprimé avant.")
    texte, nom = description(db, batiment), batiment.nom
    nourris = [a.bonus_id for a in _alimentations_de(db, "source_id", batiment.id)]

    def supprimer():
        crud_nettoyage.supprimer_batiment_score(db, batiment.id)
        db.flush()
        for bonusID in nourris:
            bonus = db.get(models.ScoreBatiments, bonusID)
            if bonus:
                _elaguer_items(db, bonus)

    _appliquer(db, ville.civilisation_id, supprimer)
    _noter(db, user, ville.id, [_champ(f"batiment-{batimentID}", f"Bâtiment « {nom} »", texte, None)])
    return score_ville(db, user, ville.id)

def _batiments_de_la_civilisation(db: Session, ids, civilisationID: int, quoi: str) -> list[models.ScoreBatiments]:
    batiments = []
    for batimentID in ids:
        b = db.get(models.ScoreBatiments, batimentID)
        ville = crud.get_ville_by_id(db, b.ville_id) if b else None
        if not b or not ville or ville.civilisation_id != civilisationID:
            raise HTTPException(status_code=400, detail=f"{quoi} doit être un bâtiment de la même civilisation")
        batiments.append(b)
    return batiments

def definir_sources(db: Session, user, bonusID: int, sources: list[int]) -> dict:
    bonus, ville = _require_batiment(db, user, bonusID)
    if (cat.batiment(bonus.type) or {}).get("categorie") != "bonus":
        raise HTTPException(status_code=400, detail="Seul un bâtiment à bonus est alimenté par des sources")
    if not isinstance(sources, list) or any(not isinstance(s, int) for s in sources):
        raise HTTPException(status_code=400, detail="Liste de sources invalide")
    if len(sources) > cat.sources_max(bonus.type):
        raise HTTPException(status_code=400, detail=f"{cat.batiment(bonus.type)['label']} reçoit au plus {cat.sources_max(bonus.type)} sources")
    _batiments_de_la_civilisation(db, set(sources), ville.civilisation_id, "Une source")
    item = cat.batiment(bonus.type)["accepte"][0]
    anciennes = [a for a in _alimentations_de(db, "bonus_id", bonus.id) if a.cession_id is None]
    avant = _noms(db, [a.source_id for a in anciennes])

    def remplacer():
        # Une même source peut revenir plusieurs fois (une place chacune). Les places déjà branchées gardent leur
        # ancienneté ; celles en trop sont retirées, les nouvelles ajoutées à la suite.
        restantes = list(sources)
        for alimentation in anciennes:
            if alimentation.source_id in restantes:
                restantes.remove(alimentation.source_id)
            else:
                db.delete(alimentation)
        for sourceID in restantes:
            db.add(models.ScoreAlimentations(source_id=sourceID, bonus_id=bonus.id, item=item))
        db.flush()
        _elaguer_items(db, bonus)

    _appliquer(db, ville.civilisation_id, remplacer)
    _noter(db, user, ville.id, [_champ(f"sources-{bonus.id}", f"Sources de « {bonus.nom} »", avant, _noms(db, sources))])
    return score_ville(db, user, ville.id)

def definir_items(db: Session, user, producteurID: int, repartition: list[dict]) -> dict:
    producteur, ville = _require_batiment(db, user, producteurID)
    if not cat.est_producteur(producteur.type):
        raise HTTPException(status_code=400, detail="Ce bâtiment ne produit pas d'item fini")
    if not isinstance(repartition, list):
        raise HTTPException(status_code=400, detail="Répartition invalide")
    voulus = []
    for entree in repartition:
        receveurID, nombre = (entree or {}).get("receveur_id"), (entree or {}).get("nombre")
        if not isinstance(receveurID, int) or not isinstance(nombre, int) or isinstance(nombre, bool) or nombre < 0 or nombre > cat.EMPLACEMENTS_PAR_BATIMENT:
            raise HTTPException(status_code=400, detail="Répartition invalide")
        voulus += [receveurID] * nombre
    _batiments_de_la_civilisation(db, set(voulus), ville.civilisation_id, "Un bâtiment renforcé")
    anciens = _items_de(db, producteur.id)
    avant = _repartition_texte(db, anciens)

    def remplacer():
        # Les items déjà donnés au même bâtiment sont gardés (et leur ancienneté avec eux)
        restants = list(voulus)
        for item in anciens:
            if item.receveur_id in restants:
                restants.remove(item.receveur_id)
            else:
                db.delete(item)
        for receveurID in restants:
            db.add(models.ScoreItems(producteur_id=producteur.id, receveur_id=receveurID))

    _appliquer(db, ville.civilisation_id, remplacer)
    _noter(db, user, ville.id, [_champ(f"items-{producteur.id}", f"Items de « {producteur.nom} »", avant,
                                       _repartition_texte(db, _items_de(db, producteur.id)))])
    return score_ville(db, user, ville.id)

#endregion
#region Connexions

def _require_connexion(db: Session, connexionID: int):
    """(connexion, ville_a, ville_b) ; 404 si l'une manque."""
    connexion = db.get(models.ScoreConnexions, connexionID)
    a = crud.get_ville_by_id(db, connexion.ville_a) if connexion else None
    b = crud.get_ville_by_id(db, connexion.ville_b) if connexion else None
    if not connexion or not a or not b:
        raise HTTPException(status_code=404, detail="La connexion n'existe pas")
    return connexion, a, b

def _cotes(db: Session, user, a: models.Villes, b: models.Villes) -> set[int]:
    """Civilisations des deux bouts au nom desquelles l'utilisateur agit (les deux pour un modérateur RP)."""
    return {v.civilisation_id for v in (a, b) if peut_modifier(db, user, v.civilisation_id)}

def _nom_connexion(valeur) -> str | None:
    if valeur is None:
        return None
    nom = valeur.strip() if isinstance(valeur, str) else ""
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom de la connexion ne doit pas dépasser {NOM_MAX} caractères")
    return nom or None

def _entier(body: dict, cle: str, minimum: int, maximum: int, message: str) -> int:
    valeur = body.get(cle)
    if not isinstance(valeur, int) or isinstance(valeur, bool) or valeur < minimum or valeur > maximum:
        raise HTTPException(status_code=400, detail=message)
    return valeur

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

def _notifier_civilisation(db: Session, user, civilisationID: int | None, titre: str, texte: str | None, villeID: int):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "connexion",
                                    titre, texte, f"/ville/{villeID}#score-rp", sauf=user.id)
    except Exception as e:
        db.rollback()
        print(f"Notification de connexion non envoyée : {e}")

def connexions_ville(db: Session, user, ville: models.Villes, resultat: dict | None, details: bool) -> list[dict]:
    """Connexions d'une ville pour sa fiche. Une proposition en attente n'est vue que des membres des deux côtés."""
    C = models.ScoreConnexions
    lignes = db.exec(select(C).where((C.ville_a == ville.id) | (C.ville_b == ville.id), col(C.status).in_(CONNEXIONS_ACTIVES))
                     .order_by(C.id)).all()
    etats = (resultat or {}).get("connexions", {})
    anomalies = {}
    for anomalie in (resultat or {}).get("anomalies", []):
        if anomalie.get("connexion_id"):
            anomalies.setdefault(anomalie["connexion_id"], anomalie["message"])
    connexions = []
    for c in lignes:
        ici_a = c.ville_a == ville.id
        autre = crud.get_ville_by_id(db, c.ville_b if ici_a else c.ville_a)
        if not autre:
            continue
        cotes = _cotes(db, user, ville, autre)
        if c.status == "proposee" and not (details or cotes or peut_voir_details(db, user, autre.civilisation_id)):
            continue
        visible = _ville_visible(db, user, autre)
        civilisation = crud.get_civilisation_by_id(db, autre.civilisation_id) if autre.civilisation_id else None
        entre_civilisations = autre.civilisation_id != ville.civilisation_id
        etat = etats.get(c.id, {})
        info = {
            "id": c.id,
            "type": c.type,
            "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type),
            "nom": c.nom,
            "autre": {
                "id": autre.id if visible else None,
                "title": autre.title if visible else "Ville privée",
                "civilisation": {"id": civilisation.id, "title": civilisation.title}
                if civilisation and visible and crud_historique.peut_voir(db, user, "civilisation", civilisation) else None,
            },
            "entre_civilisations": entre_civilisations,
            "longueur": c.longueur,
            "relais": c.relais or 0,
            "caravanier": bool(c.caravanier),
            "ici_a": ici_a,  # cette ville est ville_a : bateau_ici est bateau_a (pour modifier la connexion)
            "bateau_ici": bool(c.bateau_a if ici_a else c.bateau_b),
            "bateau_la": bool(c.bateau_b if ici_a else c.bateau_a),
            "status": c.status,
            # L'autre bout d'une connexion entre civilisations n'est pas vérifié ici (son état n'est pas chargé) :
            # « relie » ne vaut que pour une connexion interne
            "valide": etat.get("valide", True),
            "relie": etat.get("relie", False) if not entre_civilisations else c.status in ("ouverte", "occupee"),
            "propose_par_nous": c.status == "proposee" and ici_a,
            "coupe_par_nous": c.status == "coupee" and c.coupe_par == ville.civilisation_id,
            "peut_modifier": bool(cotes),
            "peut_accepter": c.status == "proposee" and autre.civilisation_id != ville.civilisation_id and ville.civilisation_id in cotes and not ici_a,
            "peut_rouvrir": c.status == "coupee" and (c.coupe_par in cotes or bool(user and is_moderateur(user))),
            # Coupée depuis peu : un entrepôt (dans la ville qui reçoit) garde les items jusqu'à cette heure
            "garde_jusqu_a": fin_garde(c) if connexion_gardee(c) else None,
        }
        if details and c.id in anomalies:
            info["anomalie"] = anomalies[c.id]
        connexions.append(info)
    return connexions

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

    _appliquer(db, a.civilisation_id, modifier, avec=(b.civilisation_id,))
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

    _appliquer(db, a.civilisation_id, changer, avec=(b.civilisation_id,))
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

    _appliquer(db, a.civilisation_id, supprimer, avec=(b.civilisation_id,))
    _noter_connexion(db, user, connexion, a, b, avant, None)
    if a.civilisation_id != b.civilisation_id:
        autre = b if ville.civilisation_id == a.civilisation_id else a
        _notifier_civilisation(db, user, autre.civilisation_id, f"Connexion supprimée : {a.title} – {b.title}", None, autre.id)
    return score_ville(db, user, ville.id)

#endregion
#region Commerce

STATUTS_CESSION = {"active": "en cours", "terminee": "terminée", "annulee": "annulée"}

def _civilisation_courte(db: Session, civilisationID: int | None) -> dict | None:
    civilisation = crud.get_civilisation_by_id(db, civilisationID) if civilisationID else None
    return {"id": civilisation.id, "title": civilisation.title} if civilisation else None

def _nature(b: models.ScoreBatiments) -> str:
    return "place" if (cat.batiment(b.type) or {}).get("categorie") == "source" else "bonus"

def _items_cedes(b: models.ScoreBatiments) -> list[str]:
    if _nature(b) == "place":
        return list(cat.items_bruts_produits(b.type, lire_animaux(b.animaux)))
    return [cat.item_fini(b.type)] if cat.item_fini(b.type) else []

def cession_texte(db: Session, cession: models.ScoreCessions, b: models.ScoreBatiments | None = None) -> str:
    """« 2 places de la source « Mine du Val » cédées à Crépuscule jusqu'au 3 mars de l'an 12 »."""
    b = b or db.get(models.ScoreBatiments, cession.batiment_id)
    acheteur = _civilisation_courte(db, cession.acheteur_id)
    n, pluriel = cession.nombre, "s" if cession.nombre > 1 else ""
    nom = f"« {b.nom} »" if b else "d'un bâtiment supprimé"
    if b and _nature(b) == "place":
        quoi = f"{n} place{pluriel} de la source {nom} cédée{pluriel}"
    else:
        quoi = f"{n} bonus de {nom} cédé{pluriel}"
    texte = f"{quoi} à {acheteur['title'] if acheteur else 'une civilisation disparue'}"
    if cession.fin_rp:
        texte += f" jusqu'au {temporalite.date_rp_texte(cession.fin_rp)}"
    if cession.status != "active":
        texte += f" ({STATUTS_CESSION.get(cession.status, cession.status)})"
    return texte

def _notifier_commerce(db: Session, user, civilisationID: int | None, titre: str, texte: str | None = None):
    try:
        crud_notifications.notifier(db, crud_notifications.gestionnaires(db, "civilisation", civilisationID), "commerce",
                                    titre, texte, f"/civilisation/{civilisationID}#commerce", sauf=user.id if user else None)
    except Exception as e:
        db.rollback()
        print(f"Notification de commerce non envoyée : {e}")

def _usage(db: Session, cession: models.ScoreCessions) -> list:
    """Alimentations (place cédée) ou items (bonus cédé) que l'acheteur a branchés grâce à la cession."""
    model = models.ScoreAlimentations if _nature(db.get(models.ScoreBatiments, cession.batiment_id)) == "place" else models.ScoreItems
    return db.exec(select(model).where(model.cession_id == cession.id).order_by(model.id)).all()

def _usage_cible(ligne) -> int:
    return ligne.bonus_id if isinstance(ligne, models.ScoreAlimentations) else ligne.receveur_id

def _retirer_usage(db: Session, cession: models.ScoreCessions):
    """Supprime ce que l'acheteur avait branché ; un bâtiment à bonus qui perd une place achetée perd ses derniers items."""
    touches = set()
    for ligne in _usage(db, cession):
        if isinstance(ligne, models.ScoreAlimentations):
            touches.add(ligne.bonus_id)
        db.delete(ligne)
    db.flush()
    for bonusID in touches:
        bonus = db.get(models.ScoreBatiments, bonusID)
        if bonus:
            _elaguer_items(db, bonus)

def _batiment_court(db: Session, user, b: models.ScoreBatiments, villes: dict) -> dict:
    ville = villes.get(b.ville_id) or crud.get_ville_by_id(db, b.ville_id)
    visible = ville is not None and _ville_visible(db, user, ville)
    return {"id": b.id, "nom": b.nom, "type": b.type, "label": label_batiment(b), "categorie": (cat.batiment(b.type) or {}).get("categorie"),
            "ville_id": ville.id if visible else None, "ville": ville.title if visible else "Ville privée"}

def _cession_infos(db: Session, user, cession: models.ScoreCessions, civilisationID: int, resultat: dict, batiments: dict, villes: dict) -> dict:
    b = batiments.get(cession.batiment_id) or db.get(models.ScoreBatiments, cession.batiment_id)
    calcul = resultat["cessions"].get(cession.id, {})
    usage = []
    if cession.status == "active":
        compte = {}
        for ligne in _usage(db, cession):
            compte[_usage_cible(ligne)] = compte.get(_usage_cible(ligne), 0) + 1
        for cibleID, nombre in compte.items():
            cible = batiments.get(cibleID) or db.get(models.ScoreBatiments, cibleID)
            if cible:
                usage.append({**_batiment_court(db, user, cible, villes), "nombre": nombre})
    return {
        "id": cession.id,
        "sens": "donnee" if cession.cedant_id == civilisationID else "recue",
        "nature": _nature(b) if b else None,
        "items": _items_cedes(b) if b else [],
        "batiment": _batiment_court(db, user, b, villes) if b else None,
        "cedant": _civilisation_courte(db, cession.cedant_id),
        "acheteur": _civilisation_courte(db, cession.acheteur_id),
        "nombre": cession.nombre,
        "servies": calcul.get("servies", sum(u["nombre"] for u in usage)),
        "usage": usage,
        "fin_rp": cession.fin_rp.isoformat() if cession.fin_rp else None,
        "fin_rp_texte": temporalite.date_rp_texte(cession.fin_rp),
        "fin_at": cession.fin_at,
        "status": cession.status,
        "lien": calcul.get("lien"),
        "valide": calcul.get("valide", cession.status == "active"),
    }

def commerce_civilisation(db: Session, user, civilisationID: int) -> dict:
    """Section « Commerce » de la fiche d'une civilisation (membres, dirigeants, modérateurs RP) : civilisations
    reliées par une liaison commerciale, ce qu'elle peut céder, cessions données, reçues et récemment closes, et pour
    chaque cession reçue les bâtiments qui peuvent s'en servir."""
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    if not peut_voir_details(db, user, civilisationID):
        raise HTTPException(status_code=403, detail="Le commerce d'une civilisation n'est visible que de ses membres")
    cloturer_echues(db)
    etat, villes, batiments = charger(db, civilisationID, _voisines(db, civilisationID))
    resultat = calculer(etat)
    propres = {i: b for i, b in batiments.items() if villes.get(b.ville_id) and villes[b.ville_id].civilisation_id == civilisationID}

    partenaires = {}
    for (cedant, acheteur), lien in resultat["commerce"].items():
        if civilisationID not in (cedant, acheteur):
            continue
        autre = acheteur if cedant == civilisationID else cedant
        entree = partenaires.setdefault(autre, {**(_civilisation_courte(db, autre) or {"id": autre, "title": "?"}), "vers": None, "depuis": None})
        entree["vers" if cedant == civilisationID else "depuis"] = lien

    offres = []
    for p in resultat["inventaire"]["places_libres"]:
        if p["source_id"] in propres:
            offres.append({**_batiment_court(db, user, propres[p["source_id"]], villes), "nature": "place", "items": p["items"], "nombre": p["nombre"]})
    for p in resultat["inventaire"]["bonus_inutilises"]:
        if p["producteur_id"] in propres:
            offres.append({**_batiment_court(db, user, propres[p["producteur_id"]], villes), "nature": "bonus", "items": [p["item"]], "nombre": p["nombre"]})

    en_cours = [_cession_infos(db, user, c, civilisationID, resultat, batiments, villes) for c in cessions_en_cours(db, civilisationID)]
    C = models.ScoreCessions
    closes = db.exec(select(C).where((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID), C.status != "active")
                     .order_by(col(C.id).desc()).limit(10)).all()

    # Bâtiments de la civilisation qui peuvent se servir d'une cession reçue (le site filtre selon l'item)
    candidats = []
    for b in propres.values():
        sortie = resultat["batiments"].get(b.id, {})
        info = cat.batiment(b.type) or {}
        if not sortie.get("actif") or not (info.get("categorie") == "bonus" or b.type in cat.receveurs()):
            continue
        candidats.append({**_batiment_court(db, user, b, villes), "accepte": list(info.get("accepte") or ()),
                          "sources": sum(1 for a in etat.alimentations if a.bonus_id == b.id),
                          "items_recus": sortie.get("items_recus", 0)})

    return {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "date_rp_du_jour": temporalite.date_rp_du_jour().isoformat(),
        "partenaires": sorted(partenaires.values(), key=lambda p: p["title"].lower()),
        "offres": offres,
        "donnees": [c for c in en_cours if c["sens"] == "donnee"],
        "recues": [c for c in en_cours if c["sens"] == "recue"],
        "closes": [_cession_infos(db, user, c, civilisationID, resultat, batiments, villes) for c in closes],
        "candidats": candidats,
    }

def _date_fin(valeur) -> tuple[dt.date, dt.datetime]:
    try:
        fin_rp = dt.date.fromisoformat(valeur) if isinstance(valeur, str) else None
    except ValueError:
        fin_rp = None
    if fin_rp is None:
        raise HTTPException(status_code=400, detail="Indiquez la date RP de fin de la cession")
    fin_at = temporalite.fin_de_jour_rp(fin_rp)
    if fin_rp < temporalite.date_rp_du_jour() or fin_at <= dt.datetime.now():
        raise HTTPException(status_code=400, detail=f"La cession doit finir au plus tôt aujourd'hui dans le RP ({temporalite.date_rp_texte(temporalite.date_rp_du_jour())})")
    return fin_rp, fin_at

def creer_cession(db: Session, user, body: dict) -> dict:
    cloturer_echues(db)
    batiment, ville = _require_batiment(db, user, body.get("batiment_id") or 0)
    cedantID = ville.civilisation_id
    acheteur = crud.get_civilisation_by_id(db, body.get("acheteur_id") or 0)
    if not acheteur or acheteur.id == cedantID:
        raise HTTPException(status_code=400, detail="Choisissez une autre civilisation, reliée à la vôtre")
    nombre = _entier(body, "nombre", 1, cat.TAUX_MAX, "Nombre de places ou de bonus invalide")  # puis comparé à ce qui est libre
    fin_rp, fin_at = _date_fin(body.get("fin_rp"))
    resultat = calculer(charger(db, cedantID, (acheteur.id,))[0])
    if (cedantID, acheteur.id) not in resultat["commerce"]:
        raise HTTPException(status_code=400, detail=f"Aucune liaison commerciale vers {acheteur.title} : il faut une route avec caravanier, "
                                                    "ou une liaison maritime avec un bateau dans votre port")
    sortie = resultat["batiments"].get(batiment.id, {})
    if not sortie.get("actif"):
        raise HTTPException(status_code=400, detail="Ce bâtiment ne compte pas pour l'instant : il n'a rien à céder")
    if _nature(batiment) == "place":
        libres = sortie.get("places_libres", 0)
        quoi = "places libres" if libres > 1 else "place libre"
    elif cat.est_producteur(batiment.type):
        libres = sortie.get("bonus_inutilises", 0)
        quoi = "bonus inutilisés" if libres > 1 else "bonus inutilisé"
    else:
        raise HTTPException(status_code=400, detail="Seules les sources et les bâtiments qui produisent un item se cèdent")
    if nombre > libres:
        raise HTTPException(status_code=400, detail=f"« {batiment.nom} » n'a que {libres} {quoi} : "
                                                    "cessez d'abord d'alimenter ou de renforcer un bâtiment pour en libérer")
    cession = models.ScoreCessions(cedant_id=cedantID, acheteur_id=acheteur.id, batiment_id=batiment.id, nombre=nombre,
                                   fin_rp=fin_rp, fin_at=fin_at, status="active", created_by=user.id)

    def ajouter():
        db.add(cession)
        return cession

    _appliquer(db, cedantID, ajouter, avec=(acheteur.id,))
    db.refresh(cession)
    texte = cession_texte(db, cession, batiment)
    _noter(db, user, ville.id, [_champ(f"cession-{cession.id}", "Cession", None, texte)])
    cedant = crud.get_civilisation_by_id(db, cedantID)
    _notifier_commerce(db, user, acheteur.id, f"{cedant.title if cedant else 'Une civilisation'} vous cède "
                       + (f"{nombre} place{'s' if nombre > 1 else ''} de source" if _nature(batiment) == "place" else f"{nombre} bonus"),
                       f"{texte}. Branchez-la sur vos bâtiments depuis le commerce de votre civilisation.")
    return commerce_civilisation(db, user, cedantID)

def _require_cession(db: Session, cessionID: int) -> tuple[models.ScoreCessions, models.ScoreBatiments]:
    cession = db.get(models.ScoreCessions, cessionID)
    batiment = db.get(models.ScoreBatiments, cession.batiment_id) if cession else None
    if not cession or not batiment:
        raise HTTPException(status_code=404, detail="La cession n'existe pas")
    return cession, batiment

def utiliser_cession(db: Session, user, cessionID: int, cibles: list[dict]) -> dict:
    """L'acheteur répartit ce qu'il a reçu : [{ batiment_id, nombre }] (une place de source par bâtiment à bonus, des
    bonus jusqu'à 3 par bâtiment renforcé) ; remplace la répartition précédente."""
    cloturer_echues(db)
    cession, source = _require_cession(db, cessionID)
    if not peut_modifier(db, user, cession.acheteur_id):
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation acheteuse et les modérateurs RP utilisent cette cession")
    if cession.id not in {c.id for c in cessions_en_cours(db, cession.acheteur_id)}:
        raise HTTPException(status_code=400, detail="Cette cession est terminée")
    if not isinstance(cibles, list):
        raise HTTPException(status_code=400, detail="Répartition invalide")
    voulus = []
    for entree in cibles:
        cibleID, nombre = (entree or {}).get("batiment_id"), (entree or {}).get("nombre")
        if not isinstance(cibleID, int) or not isinstance(nombre, int) or isinstance(nombre, bool) or nombre < 0 or nombre > cat.EMPLACEMENTS_PAR_BATIMENT:
            raise HTTPException(status_code=400, detail="Répartition invalide")
        voulus += [cibleID] * nombre
    if len(voulus) > cession.nombre:
        raise HTTPException(status_code=400, detail=f"La cession ne porte que sur {cession.nombre} place{'s' if cession.nombre > 1 else ''} ou bonus")
    nature = _nature(source)
    cibles_db = {b.id: b for b in _batiments_de_la_civilisation(db, set(voulus), cession.acheteur_id, "Un bâtiment qui s'en sert")}
    items = {}
    if nature == "place":
        produits = cat.items_bruts_produits(source.type, lire_animaux(source.animaux))
        for cibleID, cible in cibles_db.items():
            communs = [i for i in produits if i in ((cat.batiment(cible.type) or {}).get("accepte") or ())]
            if not communs:
                raise HTTPException(status_code=400, detail=f"« {cible.nom} » ne transforme pas ce que fournit « {source.nom} »")
            items[cibleID] = communs[0]
    anciens = _usage(db, cession)
    avant = _repartition_cession(db, anciens)

    def remplacer():
        restants = list(voulus)
        retires = set()
        for ligne in anciens:
            if _usage_cible(ligne) in restants:
                restants.remove(_usage_cible(ligne))
            else:
                if nature == "place":
                    retires.add(ligne.bonus_id)
                db.delete(ligne)
        for cibleID in restants:
            if nature == "place":
                db.add(models.ScoreAlimentations(source_id=source.id, bonus_id=cibleID, item=items[cibleID], cession_id=cession.id))
            else:
                db.add(models.ScoreItems(producteur_id=source.id, receveur_id=cibleID, cession_id=cession.id))
        db.flush()
        for bonusID in retires:
            bonus = db.get(models.ScoreBatiments, bonusID)
            if bonus:
                _elaguer_items(db, bonus)

    _appliquer(db, cession.acheteur_id, remplacer, avec=(cession.cedant_id,))
    apres = _repartition_cession(db, _usage(db, cession))
    villes = {cible.ville_id for cible in cibles_db.values()} | {
        b.ville_id for b in (db.get(models.ScoreBatiments, _usage_cible(l)) for l in anciens) if b}
    for villeID in villes:
        _noter(db, user, villeID, [_champ(f"cession-{cession.id}", f"Achat « {source.nom} »", avant, apres)])
    return commerce_civilisation(db, user, cession.acheteur_id)

def _repartition_cession(db: Session, lignes) -> str | None:
    compte = {}
    for ligne in lignes:
        compte[_usage_cible(ligne)] = compte.get(_usage_cible(ligne), 0) + 1
    morceaux = []
    for cibleID, nombre in compte.items():
        b = db.get(models.ScoreBatiments, cibleID)
        nom = b.nom if b else f"n° {cibleID}"
        morceaux.append(f"{nombre} × {nom}" if nombre > 1 else nom)
    return ", ".join(morceaux) or None

def annuler_cession(db: Session, user, cessionID: int, depuis: int | None = None) -> dict:
    """L'acheteur renonce à une cession (ou un modérateur RP l'annule) : ce qu'il avait branché disparaît, les places
    ou les bonus reviennent au cédant. Le cédant, lui, attend la fin qu'il a fixée."""
    cession, batiment = _require_cession(db, cessionID)
    if cession.status != "active":
        raise HTTPException(status_code=400, detail="Cette cession est déjà terminée")
    if not (is_moderateur(user) or peut_modifier(db, user, cession.acheteur_id)):
        if peut_modifier(db, user, cession.cedant_id):
            raise HTTPException(status_code=403, detail="Une cession court jusqu'à la date fixée : seule la civilisation qui la reçoit peut y renoncer")
        raise HTTPException(status_code=403, detail="Seuls les dirigeants de la civilisation acheteuse et les modérateurs RP annulent cette cession")
    texte = cession_texte(db, cession, batiment)

    def annuler():
        _retirer_usage(db, cession)
        cession.status = "annulee"
        db.add(cession)

    _appliquer(db, cession.acheteur_id, annuler, avec=(cession.cedant_id,))
    _noter(db, user, batiment.ville_id, [_champ(f"cession-{cession.id}", "Cession", texte, cession_texte(db, cession, batiment))])
    acheteur = crud.get_civilisation_by_id(db, cession.acheteur_id)
    _notifier_commerce(db, user, cession.cedant_id, f"{acheteur.title if acheteur else 'Une civilisation'} renonce à une cession", texte)
    if is_moderateur(user) and not peut_modifier(db, user, cession.acheteur_id):
        _notifier_commerce(db, user, cession.acheteur_id, "Cession annulée par la modération", texte)
    retour = depuis if depuis in (cession.cedant_id, cession.acheteur_id) else cession.acheteur_id
    return commerce_civilisation(db, user, retour)

def cloturer_echues(db: Session, notifier: bool = True) -> int:
    """Clôt les cessions arrivées à leur terme : ce que l'acheteur avait branché disparaît, les deux civilisations sont
    prévenues et leur population recalculée. Appelée à la lecture des scores ; ne lève jamais d'erreur."""
    C = models.ScoreCessions
    try:
        echues = db.exec(select(C).where(C.status == "active", col(C.fin_at).is_not(None), col(C.fin_at) <= dt.datetime.now())).all()
        if not echues:
            return 0
        civilisations = set()
        textes = []
        for cession in echues:
            textes.append((cession, cession_texte(db, cession)))
            cession.status = "terminee"
            db.add(cession)
            db.flush()
            _retirer_usage(db, cession)
            civilisations |= {cession.cedant_id, cession.acheteur_id}
        db.commit()
        for civilisationID in civilisations:
            synchroniser(db, civilisationID)
        if notifier:
            for cession, texte in textes:
                for civilisationID in (cession.cedant_id, cession.acheteur_id):
                    _notifier_commerce(db, None, civilisationID, "Cession terminée", texte)
        return len(echues)
    except Exception as e:
        db.rollback()
        print(f"Clôture des cessions échues impossible : {e}")
        return 0

def detacher_ville_du_commerce(db: Session, villeID: int):
    """Une ville qui change de civilisation : les cessions de ses bâtiments sont annulées, et ce qu'elle avait branché
    grâce aux cessions de sa civilisation d'avant est retiré."""
    ids = [b.id for b in _batiments_db(db, [villeID])]
    if not ids:
        return
    for cession in cessions_en_cours(db):
        if cession.batiment_id in ids:
            _retirer_usage(db, cession)
            cession.status = "annulee"
            db.add(cession)
    A, I = models.ScoreAlimentations, models.ScoreItems
    for ligne in db.exec(select(A).where(col(A.bonus_id).in_(ids), col(A.cession_id).is_not(None))).all():
        db.delete(ligne)
    for ligne in db.exec(select(I).where(col(I.receveur_id).in_(ids), col(I.cession_id).is_not(None))).all():
        db.delete(ligne)
    db.flush()
    for batimentID in ids:
        b = db.get(models.ScoreBatiments, batimentID)
        if b:
            _elaguer_items(db, b)
    db.commit()

#endregion
#region Effets sur le reste du site

CAPITALES = ("hotel_de_ville", "maison_conseil")

def habitants(score: dict) -> int:
    return int(math.floor(score.get("UC") or 0))

def soldats(score: dict) -> int:
    return int(math.floor(score.get("UM_retenues") or 0))

def scores_villes(db: Session, civilisationID: int | None) -> dict:
    """{ ville_id: { UC, UM, UM_retenues, UR, UR_total, groupe } } des villes d'une civilisation."""
    if not civilisationID:
        return {}
    return calculer(charger(db, civilisationID)[0])["villes"]

def armee_ville(db: Session, ville: models.Villes) -> tuple[int, int]:
    """(habitants, soldats autorisés) d'une ville : ses UC et ses UM retenues sous le plafond de 75 %."""
    score = scores_villes(db, ville.civilisation_id).get(ville.id) or {}
    return habitants(score), soldats(score)

def peut_etre_capitale(db: Session, villeID: int | None) -> bool:
    if not villeID:
        return False
    return db.exec(select(models.ScoreBatiments).where(
        models.ScoreBatiments.ville_id == villeID, col(models.ScoreBatiments.type).in_(CAPITALES),
    )).first() is not None

MESSAGE_CAPITALE = ("Seule une ville qui a un hôtel de ville ou une maison du conseil peut être capitale : "
                    "déclarez-en un dans les bâtiments de la ville, puis faites-en la capitale.")

def synchroniser(db: Session, civilisationID: int | None, commit: bool = True):
    """Population (UC) et influence des religions (part des UR) de chaque ville de la civilisation."""
    if not civilisationID:
        return
    etat, villes, _ = charger(db, civilisationID)
    resultat = calculer(etat)
    for villeID, ville in villes.items():
        score = resultat["villes"][villeID]
        population = habitants(score)
        if ville.population != population:
            ville.population = population
            db.add(ville)
        ur = {religionID: valeur for religionID, valeur in score["UR"].items() if religionID and valeur > 0}
        total = sum(ur.values())
        liens = db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == villeID)).all()
        existants = {}
        for lien in liens:
            if lien.religion_id not in ur or lien.religion_id in existants:
                db.delete(lien)
            else:
                existants[lien.religion_id] = lien
        for religionID, valeur in ur.items():
            influence = round(valeur / total * 100, 1)
            lien = existants.get(religionID) or models.VillesReligions(ville_id=villeID, religion_id=religionID)
            if lien.influence != influence or lien.id is None:
                lien.influence = influence
                db.add(lien)
    if commit:
        db.commit()

def armees_publiques(db: Session) -> dict:
    """{ id de ville: soldats } des villes publiques des civilisations publiques (popups de la carte Shard-Maps).
    Les habitants y sont déjà : villes.population."""
    cloturer_echues(db)
    armees = {}
    publiques = db.exec(select(models.Civilisations.id).where(models.Civilisations.is_public == True)).all()  # noqa: E712
    for civilisationID in publiques:
        villes = scores_villes(db, civilisationID)
        if not villes:
            continue
        for ville in _villes(db, civilisationID):
            if ville.is_public and ville.id in villes:
                armees[ville.id] = soldats(villes[ville.id])
    return armees

def synchroniser_tout(db: Session) -> int:
    """Au démarrage : toutes les civilisations (remplace les populations mesurées et influences saisies d'avant)."""
    cloturer_echues(db, notifier=False)
    civilisations = db.exec(select(models.Civilisations.id)).all()
    for civilisationID in civilisations:
        synchroniser(db, civilisationID, commit=False)
    db.commit()
    return len(civilisations)

#endregion
