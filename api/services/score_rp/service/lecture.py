"""Score d'une ville et d'une civilisation, tel que le site l'affiche."""
from fastapi import HTTPException
from sqlmodel import Session, select, col

from ....db import models
from ... import crud, crud_historique
from ...crud_conflits import is_moderateur
from .. import catalogue as cat, conseils
from ..calcul import Etat, calculer, etage, items_manquants
from .chargement import charger, CONNEXIONS_ACTIVES, fins_alerte, lire_animaux
from .droits import _cotes, _require_ville, _ville_visible, peut_modifier, peut_voir_details
from .commun import _civilisation_courte, label_batiment, label_item
from .echeances import cloturer_echues


def _religions(db: Session, ids) -> dict:
    religions = {}
    for religionID in {i for i in ids if i}:
        religion = crud.get_religion_by_id(db, religionID)
        if religion:
            religions[religionID] = {"id": religion.id, "title": religion.title, "color": religion.color, "icon": religion.icon}
    return religions


def _commerces(db: Session, user, ids) -> dict:
    """Commerces exploitants que l'utilisateur peut voir (un commerce privé reste caché aux autres)."""
    commerces = {}
    for commerceID in {i for i in ids if i}:
        commerce = crud.get_commerce_by_id(db, commerceID)
        if commerce and crud_historique.peut_voir(db, user, "commerce", commerce):
            commerces[commerceID] = {"id": commerce.id, "title": commerce.title}
    return commerces


def _anomalies_par_batiment(resultat: dict, etat: Etat) -> dict:
    # Une anomalie de production est rattachée à son bâtiment, celle d'une réception au bâtiment qui reçoit
    productions = {p.id: p.batiment_id for p in etat.productions}
    receptions = {r.id: r.receveur_id for r in etat.receptions}
    par_batiment = {}
    for anomalie in resultat["anomalies"]:
        batimentID = anomalie.get("batiment_id") or productions.get(anomalie.get("production_id")) or receptions.get(anomalie.get("reception_id"))
        if batimentID:
            par_batiment.setdefault(batimentID, []).append(anomalie["message"])
    return par_batiment


def _batiment_infos(b: models.ScoreBatiments, resultat: dict, etat: Etat, religions: dict, villes: dict, details: bool, anomalies: dict, db: Session | None = None, commerces: dict | None = None) -> dict:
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
        "commerce": (commerces or {}).get(b.commerce_id),
        "animaux": lire_animaux(b.animaux) or None,
        "nombre": b.nombre,
        "interieur_remparts": b.interieur_remparts,
        "occupe": b.occupe_par is not None,
        "occupe_par": _civilisation_courte(db, b.occupe_par) if b.occupe_par and db else None,
        "actif": calcul.get("actif", False),
        "points": calcul.get("points") or {},
    }
    if info.get("categorie") in ("source", "bonus"):
        infos["cout_civil"] = cat.cout_civil(b.type)
    if details:
        if "production" in calcul:
            # Source : ce qu'elle produit dans l'inventaire (le type choisi) et ce qu'elle pourrait produire
            infos["production"] = calcul["production"]
        if info.get("categorie") == "source":
            infos["produits_possibles"] = [{"item": i, "label": label_item(i)}
                                           for i in cat.items_bruts_produits(b.type, lire_animaux(b.animaux))]
        if info.get("categorie") == "bonus":
            declarees = {p.item: p for p in etat.productions if p.batiment_id == b.id}
            recettes = []
            for produit, besoins in cat.recettes(b.type).items():
                ligne = declarees.get(produit)
                detail = resultat["productions"].get(ligne.id, {}) if ligne else {}
                recettes.append({"item": produit, "label": label_item(produit), "complexe": cat.est_complexe(produit),
                                 "points": cat.valeur_item(produit), "unite": (cat.item(produit) or {}).get("unite"),
                                 "entrees": [{"ingredient": ing, "label": cat.label_ingredient(ing), "nombre": n}
                                             for ing, n in besoins.items()],
                                 "quantite": ligne.quantite if ligne else 0, "produits": detail.get("produits", 0),
                                 "statut": detail.get("statut")})
            statuts = [r["statut"] for r in recettes if r["statut"]]
            pire = next((st for st in ("manque", "suspendue", "partielle", "alerte") if st in statuts), "servie" if statuts else None)
            infos.update({"recettes": recettes, "quantite": calcul.get("quantite", 0), "produits": calcul.get("produits", 0),
                          "production_max": calcul.get("production_max", cat.production_max(b.type)), "statut": pire})
        if cat.produit_sans_source(b.type):
            infos["item"] = cat.item_fini(b.type)
        if b.type in cat.receveurs():
            infos["emplacements"] = cat.emplacements(b.type)
            infos["items_recus"] = calcul.get("items_recus", 0)
            infos["receptions"] = [{"id": r.id, "item": r.item, "label": label_item(r.item),
                                    **{cle: resultat["receptions"].get(r.id, {}).get(cle) for cle in ("statut", "points", "unite", "degrade")}}
                                   for r in etat.receptions if r.receveur_id == b.id]
        if b.id in anomalies:
            infos["anomalies"] = anomalies[b.id]
    return infos


def _religions_score(score: dict, religions: dict) -> list:
    return sorted(
        [{"religion": religions.get(religionID) or {"id": religionID, "title": "Sans religion"}, "UR": valeur}
         for religionID, valeur in score["UR"].items()],
        key=lambda r: -r["UR"],
    )


def _inventaire_infos(reseau: dict, villes: dict) -> dict:
    """Un réseau de l'inventaire pour le site : ses villes et chaque item (produit, acheté, pris, cédé, libre)."""
    return {
        "reseau": reseau["reseau"],
        "villes": [{"id": v, "title": villes[v].title} for v in reseau["villes"] if v in villes],
        "items": [{"item": item, "label": label_item(item), "etage": etage(item), **compte}
                  for item, compte in reseau["items"].items()],
    }


def _manque_infos(besoins: dict[str, int]) -> list[dict]:
    return [{"ingredient": i, "label": cat.label_ingredient(i), "nombre": n} for i, n in besoins.items()]


def _inventaire_detaille(db: Session, resultat: dict, reseau: dict, villes: dict, batiments: dict, manquants: dict) -> dict:
    """L'inventaire d'un réseau avec, pour chaque item, ce qui le fournit (`de`), ce qui le prend (`vers`) et ce qui en
    manque ; un item demandé que rien ne produit y figure aussi."""
    infos = _inventaire_infos(reseau, villes)
    manque = {}
    for batimentID, besoins in manquants.items():
        if batiments[batimentID].ville_id in reseau["villes"]:
            for ingredient, n in besoins.items():
                item = cat.alternatives(ingredient)[0]
                manque[item] = manque.get(item, 0) + n
    presents = {i["item"] for i in infos["items"]}
    infos["items"] += [{"item": item, "label": label_item(item), "etage": etage(item), "produit": 0, "achete": 0, "pris": 0, "cede": 0, "libre": 0}
                       for item in manque if item not in presents]

    def bout(cle: tuple, nombre: int, achat: bool) -> dict:
        genre, ident = cle
        if genre == "batiment":
            b = batiments[ident]
            return {"genre": genre, "id": ident, "nom": b.nom, "type": b.type, "label": label_batiment(b),
                    "ville": villes[b.ville_id].title, "nombre": nombre}
        cession = db.get(models.ScoreCessions, ident)
        autre = crud.get_civilisation_by_id(db, cession.cedant_id if achat else cession.acheteur_id) if cession else None
        return {"genre": genre, "id": ident, "nom": autre.title if autre else "Une civilisation", "nombre": nombre}

    trajets = resultat["mouvements"].get(reseau["reseau"], {})
    for infos_item in infos["items"]:
        trajet = trajets.get(infos_item["item"], {"de": {}, "vers": {}})
        infos_item["manque"] = manque.get(infos_item["item"], 0)
        infos_item["sans_source"] = bool((cat.ITEMS_FINIS.get(infos_item["item"]) or {}).get("sans_source"))
        infos_item["de"] = [bout(cle, n, True) for cle, n in trajet["de"].items()]
        infos_item["vers"] = [bout(cle, n, False) for cle, n in trajet["vers"].items()]
    return infos


def _alertes(resultat: dict, etat: Etat, batiments: dict, ids: set[int]) -> list[dict]:
    """Productions, réceptions et cessions des bâtiments `ids` qui ne sont pas servies normalement."""
    alertes = []
    for p in etat.productions:
        statut = resultat["productions"].get(p.id, {}).get("statut")
        if p.batiment_id in ids and statut not in (None, "servie"):
            alertes.append({"genre": "production", "batiment_id": p.batiment_id, "nom": batiments[p.batiment_id].nom,
                            "item": p.item, "label": label_item(p.item), "statut": statut})
    for r in etat.receptions:
        statut = resultat["receptions"].get(r.id, {}).get("statut")
        if r.receveur_id in ids and statut not in (None, "servie"):
            alertes.append({"genre": "reception", "batiment_id": r.receveur_id, "nom": batiments[r.receveur_id].nom,
                            "item": r.item, "label": label_item(r.item), "statut": statut})
    return alertes


def score_ville(db: Session, user, villeID: int) -> dict:
    cloturer_echues(db)
    ville = _require_ville(db, user, villeID)
    civilisationID = ville.civilisation_id
    etat, villes, batiments = charger(db, civilisationID)
    resultat = calculer(etat)
    details = peut_voir_details(db, user, civilisationID)
    religions = _religions(db, [b.religion_id for b in batiments.values()])
    commerces = _commerces(db, user, [b.commerce_id for b in batiments.values() if b.ville_id == villeID])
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
        "batiments": [_batiment_infos(b, resultat, etat, religions, villes, details, anomalies, db, commerces)
                      for b in batiments.values() if b.ville_id == villeID],
        "connexions": connexions_ville(db, user, ville, resultat, details),
    }
    if details:
        # Inventaire du réseau de la ville (toutes les villes reliées partagent le même)
        reseau = next(r for r in resultat["inventaire"] if villeID in r["villes"])
        manquants = items_manquants(etat, resultat)
        donnees["inventaire"] = _inventaire_detaille(db, resultat, reseau, villes, batiments, manquants)
        for infos in donnees["batiments"]:
            infos["manque"] = _manque_infos(manquants.get(infos["id"], {}))
        donnees["alertes"] = _alertes(resultat, etat, batiments, {b.id for b in batiments.values() if b.ville_id == villeID})
        donnees["conseils"] = conseils.conseils(villeID, resultat, etat, batiments)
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
    total = resultat["civilisations"].get(civilisationID) or {"UC": 0, "UC_total": 0, "UM": 0, "UR": {}, "UR_total": 0}
    nombre = {}
    for b in batiments.values():
        nombre[b.ville_id] = nombre.get(b.ville_id, 0) + 1
    donnees = {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "details": details,
        # Total de toute la civilisation, villes privées comprises (comme la population officielle)
        "total": {**total, "religions": _religions_score(total, religions)},
        "villes": [
            {"id": villeID, "title": villes[villeID].title, "is_capital": villes[villeID].is_capital,
             "batiments": nombre.get(villeID, 0), "groupe": score["groupe"],
             **{cle: score[cle] for cle in ("UC", "UC_total", "UM", "UM_retenues", "UR_total")}}
            for villeID, score in sorted(resultat["villes"].items(), key=lambda e: villes[e[0]].title.lower())
            if villeID in visibles
        ],
        "groupes": [
            {"villes": [v for v in g["villes"] if v in visibles], "total": g["total"], "plafond_UM": g["plafond_UM"], "UM_retenues": g["UM_retenues"]}
            for g in resultat["groupes"] if g["civilisation_id"] == civilisationID and len([v for v in g["villes"] if v in visibles]) > 1
        ],
    }
    if details:
        # Un inventaire par réseau de villes reliées ; la plupart des civilisations n'en ont qu'un
        donnees["inventaire"] = [_inventaire_infos(r, villes) for r in resultat["inventaire"] if r["civilisation_id"] == civilisationID]
        donnees["alertes"] = _alertes(resultat, etat, batiments, {b.id for b in batiments.values()
                                                                   if villes[b.ville_id].civilisation_id == civilisationID})
    return donnees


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
            # Coupée ou occupée : ce qui passait par elle reste en alerte jusqu'à ces heures (sans, avec entrepôt)
            **(fins_alerte(db, c) or {"alerte_jusqu_a": None, "alerte_entrepot_jusqu_a": None}),
        }
        if details and c.id in anomalies:
            info["anomalie"] = anomalies[c.id]
        connexions.append(info)
    return connexions
