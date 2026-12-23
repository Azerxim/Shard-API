"""
Administration du catalogue du score RP : page « Bâtiments du score RP », réservée aux administrateurs.

- Les bâtiments du code (catalogue.BATIMENTS_BASE) se modifient ou se retirent ; on en ajoute de nouveaux. Chaque
  changement est une ligne de scorecataloguebatiments (définition complète, ou supprime=True pour un type du code
  retiré) ; « rétablir » efface la ligne et rend la valeur du code.
- Les taux (catalogue.REGLAGES : items d'une source, production d'un atelier, emplacements, points, habitants d'une
  source ou d'un atelier, délais d'alerte) sont des lignes de scorereglages. Une source, un atelier ou un bâtiment qui
  reçoit des items peut aussi avoir son propre taux (places, production_max, emplacements).
- Un atelier a ses recettes : { item produit (fini ou complexe) : { ingrédient : nombre } }, un ingrédient « a|b »
  se prenant parmi a ou b.
- Les items bruts (un nom), finis et complexes (nom, bâtiments qui les reçoivent, unité) ajoutés ou modifiés sont des
  lignes de scorecatalogueitems ; leur production est dans le bâtiment : « produit » d'une source, « especes » du
  pâturage, « recettes » d'un atelier, « item » d'un spécial sans source. « Rétablir » vaut aussi pour un item du code.
- Garde-fous : la catégorie d'un type ne change pas ; un type déclaré dans une ville, ou que le code ou un item
  nomme (catalogue.types_requis), ne se supprime pas ; un item du code, produit par un bâtiment, pris par une
  recette ou déclaré dans une ville non plus ; son genre ne change pas. Baisser un taux ne supprime rien : ce qui dépasse devient une anomalie du calcul ou une demande qui
  manque d'items.
- Un bâtiment ou un item se désactive et s'active à volonté (scorecatalogueinactifs) : désactivé, il n'est plus proposé
  aux joueurs, mais ce qui est déjà déclaré dans les villes reste et compte. Ce qu'un administrateur ajoute commence
  désactivé. Une source ou un atelier actif sans rien d'actif à produire n'est pas proposé non plus (catalogue.disponible).
- Après chaque changement, le catalogue est relu et les civilisations qui ont ce type sont recalculées (population,
  armée, religions).
"""
import datetime as dt
import json
import re

from fastapi import HTTPException
from sqlmodel import Session, func, select

from ...db import models
from .. import crud
from . import catalogue as cat
from . import service

LABEL_MAX = 80
EFFET_MAX = 500
POINTS_MAX = 1000
CLE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
LIMITES = (None, "ville", "civilisation", "port")
CATEGORIES_CREABLES = ("source", "civil", "militaire", "religieux", "bonus", "special", "monument")
CATEGORIES_RECEVEURS = ("civil", "militaire", "religieux")
RECETTE_MAX = 4                     # ingrédients différents dans une recette
RECETTES_MAX = 6                    # recettes d'un atelier
ITEMS_BASE = {**cat.ITEMS_BRUTS_BASE, **cat.ITEMS_FINIS_BASE, **cat.ITEMS_COMPLEXES_BASE}


#region Lecture

def _items_utilises(db: Session) -> dict[str, int]:
    """Productions, réceptions et cessions en cours, par item."""
    compte = {}
    for item in db.exec(select(models.ScoreProductions.item)).all():
        compte[item] = compte.get(item, 0) + 1
    for item in db.exec(select(models.ScoreReceptions.item)).all():
        compte[item] = compte.get(item, 0) + 1
    for cession in service.cessions_en_cours(db):
        compte[cession.item] = compte.get(cession.item, 0) + 1
    return compte

def _declares(db: Session) -> dict[str, int]:
    B = models.ScoreBatiments
    return dict(db.exec(select(B.type, func.count(B.id)).group_by(B.type)).all())

def _definition_publique(cle: str, info: dict) -> dict:
    return {
        "type": cle,
        "label": info["label"],
        "categorie": info["categorie"],
        "points": cat.points_base(cle) if cle in cat.BATIMENTS else dict(info.get("points") or {}),
        "limite": info.get("limite"),
        "produit": list(info.get("produit") or ()),
        "recettes": {produit: dict(besoins) for produit, besoins in (info.get("recettes") or {}).items()},
        "item": info.get("item"),
        "effet": info.get("effet"),
        "places": info.get("places"),
        "production_max": info.get("production_max"),
        "emplacements": info.get("emplacements"),
        "especes": {e: list(v["items"]) for e, v in cat.ESPECES.items()} if cle == "paturage" else None,
    }

def catalogue_admin(db: Session) -> dict:
    service.rafraichir_catalogue(db)
    lignes = {l.type: l for l in db.exec(select(models.ScoreCatalogueBatiments)).all()}
    declares = _declares(db)
    requis = cat.types_requis()
    batiments = []
    for cle, info in cat.BATIMENTS.items():
        if cle.startswith(cat.PREFIXE_MONUMENT):
            continue  # monuments proposés par les joueurs : leur propre modération
        batiments.append({
            **_definition_publique(cle, info),
            "origine": "code" if cle in cat.BATIMENTS_BASE else "ajoute",
            "modifie": cle in lignes and cle in cat.BATIMENTS_BASE,
            "declares": declares.get(cle, 0),
            "requis": cle in requis,
            "actif": cle not in cat.BATIMENTS_INACTIFS,
            "disponible": cat.disponible(cle),
            "champs": list(info.get("champs") or ()),
        })
    retires = [{**_definition_publique(cle, cat.BATIMENTS_BASE[cle]), "declares": declares.get(cle, 0)}
               for cle, ligne in lignes.items() if ligne.supprime and cle in cat.BATIMENTS_BASE]
    reglages = {cle: getattr(cat, info["constante"]) for cle, info in cat.REGLAGES.items()}
    utilises = _items_utilises(db)
    regles = set(db.exec(select(models.ScoreCatalogueItems.item)).all())

    def suivi(cle: str) -> dict:
        origine = "code" if cle in ITEMS_BASE else "ajoute"
        return {"item": cle, "origine": origine, "modifie": origine == "code" and cle in regles,
                "produit_par": _producteurs(cle), "ingredient_de": _consommateurs(cle), "utilise": utilises.get(cle, 0),
                "actif": cat.item_actif(cle)}

    def recevable(cle: str, info: dict) -> dict:
        return {**suivi(cle), "label": info["label"], "donne_a": list(info["donne_a"]), "unite": info["unite"], "points": cat.valeur_item(cle)}
    return {
        "batiments": batiments,
        "retires": retires,
        "reglages": [{"cle": cle, "label": info["label"], "aide": info["aide"], "min": info["min"], "max": info["max"],
                      "valeur": reglages[cle], "base": cat.REGLAGES_BASE[cle]} for cle, info in cat.REGLAGES.items()],
        "categories": {cle: label for cle, label in cat.CATEGORIES.items() if cle in CATEGORIES_CREABLES or cle == "connexion"},
        "categories_creables": list(CATEGORIES_CREABLES),
        "items_bruts": [{**suivi(cle), "label": label} for cle, label in cat.ITEMS_BRUTS.items()],
        "items_finis": [{**recevable(cle, info), "sans_source": bool(info.get("sans_source"))} for cle, info in cat.ITEMS_FINIS.items()],
        "items_complexes": [recevable(cle, info) for cle, info in cat.ITEMS_COMPLEXES.items()],
        "especes": [{"espece": cle, "label": info["label"], "items": list(info["items"])} for cle, info in cat.ESPECES.items()],
        "receveurs_possibles": [{"type": t, "label": b["label"]} for t, b in cat.BATIMENTS.items()
                                if b["categorie"] in CATEGORIES_RECEVEURS and not t.startswith(cat.PREFIXE_MONUMENT)],
        "unites": list(cat.UNITES),
        "taux_max": cat.TAUX_MAX,
    }

#endregion


def _producteurs(cle: str) -> list[str]:
    """Bâtiments qui produisent cet item : ateliers (recettes), sources, pâturage (espèces), spéciaux sans source."""
    return [t for t, b in cat.BATIMENTS.items()
            if cle in (b.get("recettes") or {}) or cle in (b.get("produit") or ()) or b.get("item") == cle
            or (t == "paturage" and any(cle in e["items"] for e in cat.ESPECES.values()))]

def _consommateurs(cle: str) -> list[str]:
    """Ateliers dont une recette prend cet item."""
    return [t for t, b in cat.BATIMENTS.items()
            if any(cle in cat.alternatives(i) for besoins in (b.get("recettes") or {}).values() for i in besoins)]

#region Vérification

def _texte(valeur, maximum: int, quoi: str, requis: bool = False) -> str | None:
    texte = valeur.strip() if isinstance(valeur, str) else ""
    if requis and not texte:
        raise HTTPException(status_code=400, detail=f"{quoi} est obligatoire")
    if len(texte) > maximum:
        raise HTTPException(status_code=400, detail=f"{quoi} ne doit pas dépasser {maximum} caractères")
    return texte or None

def _taux(valeur, quoi: str) -> int | None:
    if valeur in (None, ""):
        return None  # le taux général
    if not isinstance(valeur, int) or isinstance(valeur, bool) or not 1 <= valeur <= cat.TAUX_MAX:
        raise HTTPException(status_code=400, detail=f"{quoi} : un nombre entier de 1 à {cat.TAUX_MAX}, ou vide pour le taux général")
    return valeur

def _items(valeurs, connus: dict, quoi: str) -> tuple:
    if not isinstance(valeurs, list) or any(v not in connus for v in valeurs):
        raise HTTPException(status_code=400, detail=f"{quoi} : choisissez dans la liste")
    return tuple(dict.fromkeys(valeurs))

def _definition(body: dict, categorie: str, ancienne: dict | None) -> dict:
    """Définition vérifiée d'un type, d'après le formulaire. `ancienne` : celle du type modifié (garde ce que le
    formulaire ne montre pas : champs religion ou animaux)."""
    definition = {"label": _texte(body.get("label"), LABEL_MAX, "Le nom", requis=True), "categorie": categorie}
    points = {}
    for unite, valeur in (body.get("points") or {}).items():
        if unite not in cat.UNITES:
            raise HTTPException(status_code=400, detail="Points : UC, UM ou UR")
        if valeur in (None, "", 0):
            continue
        if not isinstance(valeur, int) or isinstance(valeur, bool) or not 0 < valeur <= POINTS_MAX:
            raise HTTPException(status_code=400, detail=f"Points : un nombre entier de 0 à {POINTS_MAX}")
        points[unite] = valeur
    if points:
        definition["points"] = points
    limite = body.get("limite") or None
    if limite not in LIMITES:
        raise HTTPException(status_code=400, detail="Limite : aucune, une par ville, une par civilisation ou une par port")
    if categorie == "monument":
        limite = "civilisation"
    if limite:
        definition["limite"] = limite
    effet = _texte(body.get("effet"), EFFET_MAX, "L'effet")
    if effet:
        definition["effet"] = effet

    if categorie == "source":
        produit = _items(body.get("produit") or [], cat.ITEMS_BRUTS, "Ce que produit la source")
        paturage = (ancienne or {}).get("champs") == ("animaux",)
        if not produit and not paturage:
            raise HTTPException(status_code=400, detail="Une source produit au moins un item brut")
        definition["produit"] = () if paturage else produit
        if paturage:
            definition["especes"] = _especes(body.get("especes"))
        places = _taux(body.get("places"), "Places de la source")
        if places:
            definition["places"] = places
    if categorie == "bonus":
        definition["recettes"] = _recettes(body.get("recettes"))
        production = _taux(body.get("production_max"), "Production de l'atelier")
        if production:
            definition["production_max"] = production
    if categorie in CATEGORIES_RECEVEURS:
        place = _taux(body.get("emplacements"), "Emplacements du bâtiment")
        if place:
            definition["emplacements"] = place
    if categorie == "special" and body.get("item"):
        if body["item"] not in cat.ITEMS_FINIS:
            raise HTTPException(status_code=400, detail="Item fini inconnu")
        definition["item"] = body["item"]  # produit sans source
    champs = (ancienne or {}).get("champs")
    if categorie == "religieux":
        champs = ("religion",)  # les UR vont à une religion
    if champs:
        definition["champs"] = tuple(champs)
    return definition

def _especes(valeur) -> dict:
    """Items bruts de chaque espèce du pâturage ; une espèce absente du formulaire garde les siens."""
    if valeur is None:
        valeur = {}
    if not isinstance(valeur, dict) or any(e not in cat.ESPECES for e in valeur):
        raise HTTPException(status_code=400, detail="Espèce inconnue")
    especes = {e: list(info["items"]) for e, info in cat.ESPECES.items()}
    for espece, items in valeur.items():
        label = cat.ESPECES[espece]["label"]
        especes[espece] = list(_items(items, cat.ITEMS_BRUTS, f"Ce que produisent : {label}"))
        if not especes[espece]:
            raise HTTPException(status_code=400, detail=f"{label} : au moins un item brut")
    return especes

def _recettes(valeur) -> dict:
    """Recettes d'un atelier vérifiées : { item produit : { ingrédient : nombre } }. Un ingrédient est un item brut,
    fini ou complexe, ou plusieurs au choix séparés par « | »."""
    if not isinstance(valeur, dict) or not 1 <= len(valeur) <= RECETTES_MAX:
        raise HTTPException(status_code=400, detail=f"Un atelier a de 1 à {RECETTES_MAX} recettes")
    recettes = {}
    for produit, besoins in valeur.items():
        info = cat.item(produit)
        if info is None or info.get("sans_source"):
            raise HTTPException(status_code=400, detail="Recette : choisissez l'item fini ou complexe produit")
        if not isinstance(besoins, dict) or not 1 <= len(besoins) <= RECETTE_MAX:
            raise HTTPException(status_code=400, detail=f"Recette de {info['label']} : de 1 à {RECETTE_MAX} ingrédients")
        propre = {}
        for ingredient, nombre in besoins.items():
            items = cat.alternatives(ingredient) if isinstance(ingredient, str) else ()
            if not items or any(i not in cat.ITEMS_BRUTS and cat.item(i) is None for i in items) or produit in items:
                raise HTTPException(status_code=400, detail=f"Recette de {info['label']} : choisissez des ingrédients de la liste")
            if not isinstance(nombre, int) or isinstance(nombre, bool) or not 1 <= nombre <= cat.TAUX_MAX:
                raise HTTPException(status_code=400, detail=f"Recette de {info['label']} : de 1 à {cat.TAUX_MAX} de chaque ingrédient")
            propre[cat.SEPARATEUR.join(dict.fromkeys(items))] = nombre
        recettes[produit] = propre
    return recettes

def _enregistrer(db: Session, user, cle: str, definition: dict | None, supprime: bool = False):
    ligne = db.get(models.ScoreCatalogueBatiments, cle) or models.ScoreCatalogueBatiments(type=cle)
    ligne.definition = json.dumps(definition or {}, ensure_ascii=False)
    ligne.supprime = supprime
    ligne.updated_by, ligne.updated_at = user.id, dt.datetime.now()
    db.add(ligne)
    db.commit()

def _recalculer(db: Session, types: set[str]):
    """Civilisations qui ont un bâtiment de ces types : leurs UC, UM et religions suivent le nouveau catalogue."""
    service.rafraichir_catalogue(db)
    B = models.ScoreBatiments
    villes = {v for v in db.exec(select(B.ville_id).where(B.type.in_(types))).all()} if types else set()
    civilisations = set()
    for villeID in villes:
        ville = crud.get_ville_by_id(db, villeID)
        if ville and ville.civilisation_id:
            civilisations.add(ville.civilisation_id)
    for civilisationID in civilisations:
        service.synchroniser(db, civilisationID)

#endregion


#region Modifications

def _marquer(db: Session, user, genre: str, cle: str, actif: bool):
    ligne = db.get(models.ScoreCatalogueInactifs, (genre, cle))
    if actif and ligne:
        db.delete(ligne)
    elif not actif and not ligne:
        db.add(models.ScoreCatalogueInactifs(genre=genre, cle=cle, updated_by=user.id))
    db.commit()

def activer(db: Session, user, genre: str, cle: str, actif: bool) -> dict:
    """Propose (ou ne propose plus) un bâtiment ou un item aux joueurs. Aucun score ne change."""
    service.rafraichir_catalogue(db)
    if genre == "batiment" and (cle not in cat.BATIMENTS or cle.startswith(cat.PREFIXE_MONUMENT)):
        raise HTTPException(status_code=404, detail="Ce type de bâtiment n'existe pas")
    if genre == "item" and cat.genre_item(cle) is None:
        raise HTTPException(status_code=404, detail="Cet item n'existe pas")
    _marquer(db, user, genre, cle, actif)
    return catalogue_admin(db)

def creer_type(db: Session, user, body: dict) -> dict:
    service.rafraichir_catalogue(db)
    cle = body.get("type")
    if not isinstance(cle, str) or not CLE.match(cle) or cle.startswith(cat.PREFIXE_MONUMENT):
        raise HTTPException(status_code=400, detail="Identifiant : lettres minuscules sans accent, chiffres et _, 2 à 40 caractères (ex. moulin_a_eau)")
    if cle in cat.BATIMENTS or cle in cat.BATIMENTS_BASE:
        raise HTTPException(status_code=400, detail="Cet identifiant est déjà pris (peut-être par un bâtiment retiré : rétablissez-le)")
    categorie = body.get("categorie")
    if categorie not in CATEGORIES_CREABLES:
        raise HTTPException(status_code=400, detail="Choisissez une catégorie")
    _enregistrer(db, user, cle, _definition(body, categorie, None))
    _marquer(db, user, "batiment", cle, actif=False)
    return catalogue_admin(db)

def modifier_type(db: Session, user, cle: str, body: dict) -> dict:
    service.rafraichir_catalogue(db)
    ancienne = cat.BATIMENTS.get(cle)
    if not ancienne or cle.startswith(cat.PREFIXE_MONUMENT):
        raise HTTPException(status_code=404, detail="Ce type de bâtiment n'existe pas")
    if body.get("categorie") not in (None, ancienne["categorie"]):
        raise HTTPException(status_code=400, detail="La catégorie d'un bâtiment ne change pas : créez-en un autre")
    _enregistrer(db, user, cle, _definition(body, ancienne["categorie"], ancienne))
    _recalculer(db, {cle})
    return catalogue_admin(db)

def supprimer_type(db: Session, user, cle: str) -> dict:
    service.rafraichir_catalogue(db)
    if cle not in cat.BATIMENTS or cle.startswith(cat.PREFIXE_MONUMENT):
        raise HTTPException(status_code=404, detail="Ce type de bâtiment n'existe pas")
    if cle in cat.types_requis():
        raise HTTPException(status_code=400, detail=f"« {cat.BATIMENTS[cle]['label']} » est nécessaire aux règles (connexions, capitale, items…) : modifiez-le plutôt")
    declares = _declares(db).get(cle, 0)
    if declares:
        raise HTTPException(status_code=400, detail=f"« {cat.BATIMENTS[cle]['label']} » est déclaré {declares} fois dans les villes : ces bâtiments doivent d'abord être supprimés")
    if cle in cat.BATIMENTS_BASE:
        _enregistrer(db, user, cle, None, supprime=True)
    else:
        ligne = db.get(models.ScoreCatalogueBatiments, cle)
        if ligne:
            db.delete(ligne)
            db.commit()
        _marquer(db, user, "batiment", cle, actif=True)  # rien à garder d'un type disparu
    return catalogue_admin(db)

def retablir_type(db: Session, user, cle: str) -> dict:
    """Rend à un bâtiment du code sa valeur d'origine (et le remet au catalogue s'il était retiré)."""
    if cle not in cat.BATIMENTS_BASE:
        raise HTTPException(status_code=400, detail="Seul un bâtiment d'origine se rétablit")
    ligne = db.get(models.ScoreCatalogueBatiments, cle)
    if ligne:
        db.delete(ligne)
        db.commit()
    _recalculer(db, {cle})
    return catalogue_admin(db)

def _definition_item(body: dict, genre: str, sans_source: bool) -> dict:
    definition = {"genre": genre, "label": _texte(body.get("label"), LABEL_MAX, "Le nom", requis=True)}
    if genre == "brut":
        return definition  # un item brut ne se reçoit pas : il entre dans les recettes
    possibles = {t for t, b in cat.BATIMENTS.items() if b["categorie"] in CATEGORIES_RECEVEURS}
    donne_a = body.get("donne_a")
    if not isinstance(donne_a, list) or not donne_a or any(t not in possibles for t in donne_a):
        raise HTTPException(status_code=400, detail="Choisissez les bâtiments civils, militaires ou religieux qui le reçoivent")
    definition["donne_a"] = list(dict.fromkeys(donne_a))
    if body.get("unite") not in cat.UNITES:
        raise HTTPException(status_code=400, detail="Unité : UC, UM ou UR")
    definition["unite"] = body["unite"]
    if sans_source:
        definition["sans_source"] = True
    return definition

def _label_item(cle: str) -> str:
    return cat.ITEMS_BRUTS.get(cle) or cat.item(cle)["label"]

def _receveurs_item(cle: str) -> set[str]:
    return set((cat.item(cle) or {}).get("donne_a") or ())

def enregistrer_item(db: Session, user, cle: str, body: dict, creation: bool) -> dict:
    """Crée (creation) ou modifie un item brut, fini ou complexe. Son genre, et « sans source », se fixent à la création."""
    service.rafraichir_catalogue(db)
    if creation:
        genre = body.get("genre") or "complexe"
        if genre not in cat.GENRES:
            raise HTTPException(status_code=400, detail="Genre : brut, fini ou complexe")
        sans_source = genre == "fini" and bool(body.get("sans_source"))
        if not isinstance(cle, str) or not CLE.match(cle):
            raise HTTPException(status_code=400, detail="Identifiant : lettres minuscules sans accent, chiffres et _, 2 à 40 caractères (ex. festin)")
        if cat.genre_item(cle):
            raise HTTPException(status_code=400, detail="Cet identifiant est déjà pris par un autre item")
    else:
        genre = cat.genre_item(cle)
        if genre is None:
            raise HTTPException(status_code=404, detail="Cet item n'existe pas")
        if body.get("genre") not in (None, genre):
            raise HTTPException(status_code=400, detail="Le genre d'un item ne change pas : créez-en un autre")
        sans_source = bool((cat.item(cle) or {}).get("sans_source"))
    definition = _definition_item(body, genre, sans_source)
    touches = _receveurs_item(cle) | set(definition.get("donne_a") or ())  # anciens et nouveaux receveurs
    ligne = db.get(models.ScoreCatalogueItems, cle) or models.ScoreCatalogueItems(item=cle)
    ligne.definition = json.dumps(definition, ensure_ascii=False)
    ligne.updated_by, ligne.updated_at = user.id, dt.datetime.now()
    db.add(ligne)
    db.commit()
    if creation:
        _marquer(db, user, "item", cle, actif=False)
    _recalculer(db, touches)
    return catalogue_admin(db)

def supprimer_item(db: Session, user, cle: str) -> dict:
    service.rafraichir_catalogue(db)
    if cat.genre_item(cle) is None:
        raise HTTPException(status_code=404, detail="Cet item n'existe pas")
    label = _label_item(cle)
    if cle in ITEMS_BASE:
        raise HTTPException(status_code=400, detail=f"« {label} » fait partie des règles : modifiez-le plutôt")
    for types, verbe in ((_producteurs(cle), "produit par"), (_consommateurs(cle), "un ingrédient de")):
        if types:
            noms = ", ".join(cat.BATIMENTS[t]["label"] for t in types)
            raise HTTPException(status_code=400, detail=f"« {label} » est {verbe} : {noms}. Modifiez d'abord ce bâtiment")
    utilise = _items_utilises(db).get(cle, 0)
    if utilise:
        raise HTTPException(status_code=400, detail=f"« {label} » est déclaré {utilise} fois dans les villes : retirez-le d'abord")
    ligne = db.get(models.ScoreCatalogueItems, cle)
    if ligne:
        db.delete(ligne)
        db.commit()
    _marquer(db, user, "item", cle, actif=True)
    return catalogue_admin(db)

def retablir_item(db: Session, user, cle: str) -> dict:
    """Rend à un item du code son nom, ses receveurs et son unité d'origine."""
    service.rafraichir_catalogue(db)
    if cle not in ITEMS_BASE:
        raise HTTPException(status_code=400, detail="Seul un item d'origine se rétablit")
    touches = _receveurs_item(cle)
    ligne = db.get(models.ScoreCatalogueItems, cle)
    if ligne:
        db.delete(ligne)
        db.commit()
    service.rafraichir_catalogue(db)
    _recalculer(db, touches | _receveurs_item(cle))
    return catalogue_admin(db)

def modifier_reglages(db: Session, user, valeurs: dict) -> dict:
    if not isinstance(valeurs, dict):
        raise HTTPException(status_code=400, detail="Réglages invalides")
    for cle, valeur in valeurs.items():
        info = cat.REGLAGES.get(cle)
        if not info:
            raise HTTPException(status_code=400, detail=f"Réglage inconnu : {cle}")
        if not isinstance(valeur, int) or isinstance(valeur, bool) or not info["min"] <= valeur <= info["max"]:
            raise HTTPException(status_code=400, detail=f"{info['label']} : un nombre entier de {info['min']} à {info['max']}")
    for cle, valeur in valeurs.items():
        reglage = db.get(models.ScoreReglages, cle)
        if valeur == cat.REGLAGES_BASE[cle]:
            if reglage:
                db.delete(reglage)  # valeur du code : rien à garder
            continue
        reglage = reglage or models.ScoreReglages(cle=cle, valeur=valeur)
        reglage.valeur, reglage.updated_by, reglage.updated_at = valeur, user.id, dt.datetime.now()
        db.add(reglage)
    db.commit()
    service.rafraichir_catalogue(db)
    _recalculer(db, set(cat.BATIMENTS))
    return catalogue_admin(db)

#endregion
