"""Déclaration, modification, suppression et simulation des bâtiments."""
import datetime as dt
import json
from dataclasses import replace
from types import SimpleNamespace

from fastapi import HTTPException
from sqlmodel import Session, select

from ....db import models
from ... import crud, crud_nettoyage
from .. import catalogue as cat
from ..calcul import Batiment, Production, Reception, calculer, items_manquants
from .chargement import charger, lire_animaux
from .droits import _require_batiment, _require_modifier
from .commun import _champ, _noter, description, label_item, NOM_MAX
from .regles import _appliquer, _refus, _voisines
from .lecture import score_ville
from .demandes import _actuels, _champs_demandes, _declarees, _demandes, _elaguer_choix, _remplacer, _textes_demandes
from .exploitants import _changement_exploitant, _commerce_exploitant

ANIMAUX_MAX = 10000


def _nom(valeur, type_: str) -> str:
    """Nom facultatif : laissé vide, le bâtiment prend le libellé de son type (« Forge », « Immeuble »…)."""
    nom = (valeur or "").strip() if isinstance(valeur, str) else ""
    if not nom:
        return (cat.batiment(type_) or {}).get("label", type_)
    if len(nom) > NOM_MAX:
        raise HTTPException(status_code=400, detail=f"Le nom du bâtiment ne doit pas dépasser {NOM_MAX} caractères")
    return nom


def _champs(db: Session, type_: str, body: dict) -> dict:
    """Champs propres au type (religion, animaux, nombre) ; ceux qui ne le concernent pas sont vidés."""
    champs = (cat.batiment(type_) or {}).get("champs") or ()
    valeurs = {"religion_id": None, "animaux": None, "nombre": None}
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
    if type_ in cat.COMPTES and body.get("nombre") is not None:
        nombre = body["nombre"]
        if not isinstance(nombre, int) or isinstance(nombre, bool) or not 0 <= nombre <= cat.COMPTE_MAX:
            raise HTTPException(status_code=400, detail=f"Le nombre de {cat.COMPTES[type_]['plusieurs']} va de 0 à {cat.COMPTE_MAX}")
        valeurs["nombre"] = nombre
    return valeurs


def _exiger_disponible(type_: str):
    if not cat.disponible(type_):
        raise HTTPException(status_code=400, detail="Ce bâtiment n'est pas disponible pour le moment")


def creer_batiment(db: Session, user, body: dict) -> dict:
    ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    if not ville:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    _require_modifier(db, user, ville.civilisation_id)
    type_ = body.get("type")
    if not cat.batiment(type_):
        raise HTTPException(status_code=400, detail="Choisissez un type de bâtiment de la liste")
    _exiger_disponible(type_)
    batiment = models.ScoreBatiments(
        ville_id=ville.id, type=type_, nom=_nom(body.get("nom"), type_), **_champs(db, type_, body),
        interieur_remparts=bool(body.get("interieur_remparts")) if body.get("interieur_remparts") is not None else None,
        commerce_id=_commerce_exploitant(db, user, type_, body.get("commerce_id")),
        created_by=user.id,
    )

    # Ce qu'il produit ou reçoit, facultatif, s'enregistre avec lui : tout ou rien
    productions, receptions = _demandes(type_, lire_animaux(batiment.animaux), body)

    def ajouter():
        db.add(batiment)
        db.flush()
        _remplacer(db, batiment.id, productions, receptions)
        return batiment

    _appliquer(db, ville.civilisation_id, ajouter, declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    db.refresh(batiment)
    _noter(db, user, ville.id, [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", None, description(db, batiment)),
                                *_champs_demandes(batiment, (None, None), _textes_demandes(db, batiment.id))])
    _changement_exploitant(db, user, batiment, ville, None)
    return score_ville(db, user, ville.id)


def modifier_batiment(db: Session, user, batimentID: int, body: dict) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if "type" in body and body["type"] != batiment.type:
        raise HTTPException(status_code=400, detail="Le type d'un bâtiment ne change pas : supprimez-le et déclarez-en un autre")
    if "ville_id" in body and body["ville_id"] != batiment.ville_id:
        raise HTTPException(status_code=400, detail="Un bâtiment ne change pas de ville : supprimez-le et déclarez-le dans l'autre")
    avant_texte, avant_nom = description(db, batiment), batiment.nom
    actuels = {"religion_id": batiment.religion_id, "animaux": lire_animaux(batiment.animaux), "nombre": batiment.nombre}
    valeurs = _champs(db, batiment.type, {**actuels, **{k: v for k, v in body.items() if k in actuels}})
    nom = _nom(body["nom"], batiment.type) if "nom" in body else batiment.nom
    avant_commerce = batiment.commerce_id
    commerceID = _commerce_exploitant(db, user, batiment.type, body["commerce_id"], avant_commerce) if "commerce_id" in body else avant_commerce

    productions, receptions = _demandes(batiment.type, lire_animaux(valeurs["animaux"]), body, _actuels(db, batiment))
    avant_demandes = _textes_demandes(db, batiment.id)

    def modifier():
        batiment.nom, batiment.commerce_id = nom, commerceID
        batiment.religion_id, batiment.animaux, batiment.nombre = valeurs["religion_id"], valeurs["animaux"], valeurs["nombre"]
        if "interieur_remparts" in body:
            batiment.interieur_remparts = bool(body["interieur_remparts"]) if body["interieur_remparts"] is not None else None
        batiment.updated_at = dt.datetime.now()
        db.add(batiment)
        db.flush()
        if batiment.type == "paturage":
            _elaguer_choix(db, batiment)
        _remplacer(db, batiment.id, productions, receptions)

    _appliquer(db, ville.civilisation_id, modifier, declarees=lambda: _declarees(db, batiment.id, productions, receptions))
    db.refresh(batiment)
    apres_texte = description(db, batiment)
    champs = [_champ(f"batiment-{batiment.id}", f"Bâtiment « {batiment.nom} »", avant_texte, apres_texte)]
    if nom != avant_nom:
        champs.append(_champ(f"nom-{batiment.id}", f"Nom du bâtiment « {batiment.nom} »", avant_nom, nom))
    champs += _champs_demandes(batiment, avant_demandes, _textes_demandes(db, batiment.id))
    _noter(db, user, ville.id, champs)
    _changement_exploitant(db, user, batiment, ville, avant_commerce)
    return score_ville(db, user, ville.id)


def marche_manquant(db: Session, villeID: int, sauf: int | None = None) -> bool:
    """Une zone commerciale demande un marché dans sa ville (sauf : celui que l'on retire). Marché désactivé par les
    administrateurs : rien n'est exigé."""
    B = models.ScoreBatiments
    return cat.disponible("marche") and not db.exec(select(B.id).where(B.ville_id == villeID, B.type == "marche", B.id != (sauf or 0))).first()


def supprimer_batiment(db: Session, user, batimentID: int) -> dict:
    batiment, ville = _require_batiment(db, user, batimentID)
    if batiment.occupe_par is not None or db.exec(select(models.ScoreOccupations).where(
            models.ScoreOccupations.batiment_id == batiment.id, models.ScoreOccupations.status == "contestee")).first():
        raise HTTPException(status_code=400, detail="Ce bâtiment est occupé (ou sa reprise est contestée) : reprenez-le d'abord en RP")
    if batiment.type == "marche" and crud.get_cartographies_by_types(db, "commerciale", ville.id, limit=1) and marche_manquant(db, ville.id, sauf=batiment.id):
        raise HTTPException(status_code=400, detail="C'est le seul marché de la ville, et ses zones commerciales en ont besoin : effacez-les d'abord de la carte")
    texte, nom = description(db, batiment), batiment.nom

    def supprimer():
        crud_nettoyage.supprimer_batiment_score(db, batiment.id)

    # Ce qui puisait dans sa production passe en manque ; une cession qu'il fournissait empêche de le supprimer
    _appliquer(db, ville.civilisation_id, supprimer)
    _noter(db, user, ville.id, [_champ(f"batiment-{batimentID}", f"Bâtiment « {nom} »", texte, None)])
    return score_ville(db, user, ville.id)


def simuler_batiment(db: Session, user, body: dict) -> dict:
    """Ce que donnerait une déclaration (`type`) ou une modification (`batiment_id`), sans rien écrire : { refus (le
    message que donnerait l'enregistrement, ou None), score: { UC, UM, UR: { avant, apres } }, UM_declarees, plafonne,
    inventaire: [{ item, label, avant, apres }] (items libres du réseau qui changent), disponibles: { item: nombre }
    (libres, plus ce que ce bâtiment prend), retablis et en_manque: [{ id, nom }] (les autres bâtiments) }."""
    if body.get("batiment_id"):
        batiment, ville = _require_batiment(db, user, body["batiment_id"])
        type_, nom, religionID, animaux = batiment.type, batiment.nom, batiment.religion_id, lire_animaux(batiment.animaux)
    else:
        ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
        if not ville:
            raise HTTPException(status_code=404, detail="La ville n'existe pas")
        _require_modifier(db, user, ville.civilisation_id)
        batiment, type_, religionID, animaux = None, body.get("type"), None, {}
        if not cat.batiment(type_):
            raise HTTPException(status_code=400, detail="Choisissez un type de bâtiment de la liste")
        nom = _nom(body.get("nom"), type_)
    religionID = body.get("religion_id") or religionID
    animaux = body["animaux"] if body.get("animaux") is not None else animaux
    etat, villes, batiments = charger(db, ville.civilisation_id, _voisines(db, ville.civilisation_id))
    avant = calculer(etat)
    refus = None
    try:
        if not batiment:
            _exiger_disponible(type_)
        _champs(db, type_, {"religion_id": religionID, "animaux": animaux})
        productions, receptions = _demandes(type_, animaux, body, _actuels(db, batiment) if batiment else ({}, []))
    except HTTPException as e:
        refus, productions, receptions = e.detail, None, None

    # Les nouvelles lignes se rangent après toutes les autres, comme à l'enregistrement
    neuf = 1 + max([b.id for b in etat.batiments] + [p.id for p in etat.productions] + [r.id for r in etat.receptions], default=0)
    ident = batiment.id if batiment else neuf
    if batiment:
        apres_batiments = [replace(b, religion_id=religionID, animaux=animaux) if b.id == ident else b for b in etat.batiments]
    else:
        apres_batiments = [*etat.batiments, Batiment(id=ident, ville_id=ville.id, type=type_, religion_id=religionID, animaux=animaux)]
    lignes_p, lignes_r = list(etat.productions), list(etat.receptions)
    if type_ == "paturage":
        possibles = cat.items_bruts_produits(type_, animaux)
        lignes_p = [p for p in lignes_p if p.batiment_id != ident or p.item in possibles]
    if productions is not None:
        gardees = [replace(p, quantite=productions[p.item]) for p in lignes_p if p.batiment_id == ident and p.item in productions]
        connus = {p.item for p in gardees}
        nouvelles = [Production(id=neuf + n, batiment_id=ident, item=item, quantite=q)
                     for n, (item, q) in enumerate(productions.items()) if item not in connus]
        lignes_p = [p for p in lignes_p if p.batiment_id != ident] + gardees + nouvelles
    if receptions is not None:
        restants, gardees = list(receptions), []
        for r in lignes_r:
            if r.receveur_id == ident and r.item in restants:
                restants.remove(r.item)
                gardees.append(r)
        nouvelles = [Reception(id=neuf + n, receveur_id=ident, item=item) for n, item in enumerate(restants)]
        lignes_r = [r for r in lignes_r if r.receveur_id != ident] + gardees + nouvelles
    simule = replace(etat, batiments=apres_batiments, productions=lignes_p, receptions=lignes_r)
    apres = calculer(simule)
    if refus is None:
        visees = {("productions", p.id) for p in lignes_p if p.batiment_id == ident} if productions is not None else set()
        visees |= {("receptions", r.id) for r in lignes_r if r.receveur_id == ident} if receptions is not None else set()
        refus = _refus(db, avant, apres, simule, visees, nouveau=SimpleNamespace(id=ident, nom=nom, type=type_))

    def libres(resultat):
        reseau = next(r for r in resultat["inventaire"] if ville.id in r["villes"])
        return {item: compte["libre"] for item, compte in reseau["items"].items()}
    libres_avant, libres_apres = libres(avant), libres(apres)
    disponibles = dict(libres_apres)
    for item, trajet in apres["mouvements"][apres["villes"][ville.id]["groupe"]].items():
        disponibles[item] = disponibles.get(item, 0) + trajet["vers"].get(("batiment", ident), 0)
    manque_avant, manque_apres = items_manquants(etat, avant), items_manquants(simule, apres)
    # Seulement les bâtiments de cette civilisation : ceux d'une voisine ne regardent pas ses dirigeants
    autres = [b for b in batiments.values() if b.id != ident and villes[b.ville_id].civilisation_id == ville.civilisation_id]
    score_avant, score_apres = avant["villes"][ville.id], apres["villes"][ville.id]
    return {
        "refus": refus,
        "score": {unite: {"avant": score_avant[cle], "apres": score_apres[cle]}
                  for unite, cle in (("UC", "UC"), ("UM", "UM_retenues"), ("UR", "UR_total"))},
        "UM_declarees": score_apres["UM"],
        "plafonne": score_apres["UM_retenues"] < score_apres["UM"],
        "inventaire": [{"item": i, "label": label_item(i), "avant": libres_avant.get(i, 0), "apres": libres_apres.get(i, 0)}
                       for i in sorted({*libres_avant, *libres_apres}) if libres_avant.get(i, 0) != libres_apres.get(i, 0)],
        "disponibles": {i: n for i, n in disponibles.items() if n},
        "retablis": [{"id": b.id, "nom": b.nom} for b in autres if b.id in manque_avant and b.id not in manque_apres],
        "en_manque": [{"id": b.id, "nom": b.nom} for b in autres if b.id not in manque_avant and b.id in manque_apres],
    }
