"""
Conseils pour une ville, tirés de son score, de ses bâtiments et de l'inventaire de son réseau. Réservés, comme
l'inventaire, à ceux qui voient les détails de la ville. Rien n'est déclaré à leur place : un conseil peut proposer
d'ouvrir une fenêtre (action : { genre: declarer | production, type?, item?, batiment_id? }), de donner un item libre à un bâtiment
(action : { genre: donner, batiment_id, item }) ou une page (lien). `item` : celui dont parle le conseil (son icône).
"""
import math

from . import catalogue as cat

CONSEILS_MAX = 5


def _label(type_: str) -> str:
    return (cat.batiment(type_) or {}).get("label", type_)

def _item(cle: str) -> str:
    return cat.label_ingredient(cle).lower()

def _source_de(ingredient: str) -> str | None:
    """Une source du catalogue qui donne cet ingrédient."""
    voulus = {i for i in cat.alternatives(ingredient) if cat.item_actif(i)}
    especes = {i for e in cat.ESPECES.values() for i in e["items"]}
    for type_, info in cat.BATIMENTS.items():
        if info.get("categorie") == "source" and cat.disponible(type_) and voulus & (especes if type_ == "paturage" else set(info.get("produit") or ())):
            return type_
    return None

def _logement(prefere: str) -> dict | None:
    """Action « déclarer un logement » : le type préféré, sinon l'autre, sinon rien (désactivés par les administrateurs)."""
    type_ = next((t for t in (prefere, *cat.LOGEMENTS) if cat.disponible(t)), None)
    return {"genre": "declarer", "type": type_} if type_ else None

def _manquant(recette: dict, libres: dict) -> str | None:
    """Premier ingrédient qui manque pour une unité de la recette."""
    return next((i for i, n in recette.items() if sum(libres.get(a, 0) for a in cat.alternatives(i)) < n), None)

def conseils(villeID: int, resultat: dict, etat, batiments: dict) -> list[dict]:
    """batiments : lignes scorebatiments par identifiant (toutes celles chargées)."""
    propositions = []

    def proposer(cle, texte, action=None, lien=None, item=None):
        propositions.append({"cle": cle, "texte": texte, "action": action, "lien": lien, "item": item})

    score = resultat["villes"][villeID]
    reseau = next(r for r in resultat["inventaire"] if villeID in r["villes"])
    libres = {item: infos.get("libre", 0) for item, infos in reseau["items"].items()}
    ville = [b for b in batiments.values() if b.ville_id == villeID]
    du_reseau = [b for b in batiments.values() if b.ville_id in reseau["villes"]]
    categorie = lambda b: (cat.batiment(b.type) or {}).get("categorie")  # noqa: E731
    productions = {b.id: [p for p in etat.productions if p.batiment_id == b.id] for b in du_reseau}
    places = {b.id: cat.emplacements(b.type) - sum(r.receveur_id == b.id for r in etat.receptions)
              for b in du_reseau if b.type in cat.receveurs()}

    # 1. Des travailleurs sans logement : la somme des bâtiments, avant d'être ramenée à zéro
    habitants = sum((resultat["batiments"].get(b.id, {}).get("points") or {}).get("UC", 0) for b in ville)
    if habitants < 0:
        manque = math.ceil(-habitants)
        proposer("logement", f"Les sources et ateliers emploient {manque} habitant{'s' if manque > 1 else ''} de plus que la ville n'en loge : il manque un logement.",
                 _logement("maison"))

    # 2. Des soldats au-delà du plafond
    perdus = score["UM"] - score["UM_retenues"]
    if perdus > 0:
        logement = math.ceil(perdus / cat.PLAFOND_SOLDATS)
        proposer("plafond", f"{math.ceil(perdus)} soldat{'s' if perdus > 1 else ''} ne compte{'nt' if perdus > 1 else ''} pas, faute d'habitants : il en faudrait environ {logement} de plus.",
                 _logement("immeuble"))

    # 3. Ateliers en manque ou à l'arrêt
    for b in ville:
        if categorie(b) != "bonus":
            continue
        en_manque = next((p for p in productions[b.id] if resultat["productions"].get(p.id, {}).get("statut") in ("manque", "partielle")), None)
        recettes = {i: r for i, r in cat.recettes(b.type).items() if cat.recette_active(b.type, i)}
        if en_manque:
            absent = _manquant(cat.entrees(b.type, en_manque.item), libres)
            source = _source_de(absent) if absent else None
            if source:
                proposer(f"manque-{b.id}", f"« {b.nom} » manque de {_item(absent)} : une source de plus ({_label(source).lower()}) en fournirait.",
                         {"genre": "declarer", "type": source, "item": next((i for i in cat.alternatives(absent) if cat.item_actif(i) and i in (cat.BATIMENTS[source].get("produit") or ())), None)},
                         item=cat.alternatives(absent)[0])
        elif not productions[b.id] and recettes:
            possible = next((i for i, r in recettes.items() if not _manquant(r, libres)), None)
            if possible:
                proposer(f"arret-{b.id}", f"« {b.nom} » ne produit rien, alors que l'inventaire permet d'y produire : {_item(possible)}.",
                         {"genre": "production", "batiment_id": b.id})
            else:
                absent = _manquant(next(iter(recettes.values())), libres)
                source = _source_de(absent) if absent else None
                if source:
                    proposer(f"arret-{b.id}", f"« {b.nom} » ne produit rien : il lui faudrait d'abord {_item(absent)} ({_label(source).lower()}).",
                             {"genre": "declarer", "type": source})

    # 4. Items libres qu'un bâtiment de la ville peut recevoir
    a_placer = {i: n for i, n in libres.items() if n > 0 and cat.item(i) and cat.item_actif(i)}
    for b in ville:
        if places.get(b.id, 0) < 1:
            continue
        utiles = sorted((i for i, n in a_placer.items() if n > 0 and b.type in cat.item(i)["donne_a"]), key=cat.valeur_item, reverse=True)
        if utiles:
            a_placer[utiles[0]] -= 1
            proposer(f"recevoir-{b.id}", f"« {b.nom} » a un emplacement vide et l'inventaire a un item libre pour lui : {_item(utiles[0])} (+{cat.valeur_item(utiles[0])}).",
                     {"genre": "donner", "batiment_id": b.id, "item": utiles[0]}, item=utiles[0])

    # 5. Items bruts libres qu'aucun atelier du réseau ne prend
    presents = {b.type for b in du_reseau}
    for brut, n in libres.items():
        if n < 1 or brut not in cat.ITEMS_BRUTS:
            continue
        ateliers = [(t, produit) for t, info in cat.BATIMENTS.items() if info.get("categorie") == "bonus" and cat.disponible(t)
                    for produit, r in cat.recettes(t).items() if cat.recette_active(t, produit) and any(brut in cat.alternatives(i) for i in r) and not _manquant(r, libres)]
        if ateliers and not any(t in presents for t, _ in ateliers):
            type_, produit = ateliers[0]
            proposer(f"brut-{brut}", f"{n} × {_item(brut)} libre{'s' if n > 1 else ''} : un nouvel atelier ({_label(type_).lower()}) s'en servirait, pour produire {_item(produit)}.",
                     {"genre": "declarer", "type": type_})

    # 6. Items finis que personne ne peut recevoir : à proposer aux autres civilisations
    sans_place = [i for i, n in a_placer.items() if n > 0 and not any(places.get(b.id, 0) > 0 and b.type in cat.item(i)["donne_a"] for b in du_reseau)]
    if sans_place:
        proposer("ceder", f"Aucun bâtiment n'a de place pour : {', '.join(_item(i) for i in sans_place[:3])}. Proposez-les à une autre civilisation.",
                 lien="/petites-annonces")
    return propositions[:CONSEILS_MAX]
