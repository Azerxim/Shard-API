"""
Ancien calcul du score RP, avec des liaisons source → bâtiment à bonus → receveur. Le service le lit encore jusqu'au
lot 4 du système de production (docs/PLAN_PRODUCTION.md), puis il disparaît avec tests/test_score_rp_ancien.py. Le
nouveau calcul, par l'inventaire, est dans calcul.py.

Calcul du score RP (règles de SCORE_RP.md, données de score_rp/catalogue.py).

Fonctions pures : elles prennent un `Etat` (villes, bâtiments, alimentations, items donnés, connexions) et ne lisent
pas la base de données, pour être testées seules (Shard-API/tests/test_score_rp.py). Le score n'est pas stocké : il
est recalculé à chaque lecture.

Déroulé de `calculer` :
1. Bâtiments : type connu, champs requis, limites (1 par ville, 1 par civilisation, 1 phare par port). Un bâtiment en
   anomalie ne compte pas.
2. Connexions (lot 6) : type connu, deux villes différentes, une seule connexion d'un même type entre deux villes ;
   route : au-delà de 500 blocs entre deux relais (longueur / (relais + 1)), un cartographe dans l'une des deux villes ;
   liaison maritime : un port à chaque bout connu, au moins un bateau, et pas plus de liaisons que n'en permettent les
   ports de la ville (1 par port, 2 de plus par phare). Une connexion en anomalie ne relie rien. Les règles qui portent
   sur l'autre bout ne sont vérifiées que si sa ville est dans l'état (le service charge les deux civilisations pour
   déclarer une connexion entre elles). Une connexion proposée compte dans les places des ports mais ne relie rien.
   Groupes de villes : villes d'une même civilisation reliées par des connexions ouvertes (une « composante ») ; les
   composantes reliées par une connexion occupée forment un ensemble où elles se partagent 50 % de leurs points. Une
   connexion coupée ne relie rien. Les connexions entre civilisations ne forment pas de groupe : elles portent le
   commerce (liaisons commerciales : route avec caravanier dans les deux sens, liaison maritime dans le sens de ses
   bateaux).
2 bis. Cessions (lot 7) : une civilisation cède à une autre des places de l'une de ses sources ou des bonus inutilisés
   de l'un de ses producteurs. La cession réserve ces places ou ces items chez le cédant pour toute sa durée, que
   l'acheteur s'en serve ou non ; l'acheteur les branche sur ses propres bâtiments (alimentations et items marqués de
   la cession). Rien ne passe sans liaison commerciale ouverte ou occupée du cédant vers l'acheteur ; occupée, chaque
   item ne rapporte que +1. Les cessions échues ne sont pas dans l'état (le service ne charge que les cessions en cours).
3. Alimentations source → bâtiment à bonus : item brut compatible, places de la source (3, ou 2 pour un pâturage
   mixte), 1 item d'une même source vers un même bâtiment, 3 items bruts par bâtiment à bonus. Les places se comptent
   sur ce qui est déclaré ; une alimentation entre villes non reliées garde sa place mais ne produit rien.
4. Items finis donnés : type renforcé, EMPLACEMENTS_PAR_BATIMENT items par bâtiment receveur, pas plus d'items donnés que de production
   déclarée (moins les bonus cédés). Les items propres passent avant les items cédés dans la production, pour que le
   score du cédant ne dépende pas de ce que l'acheteur en fait. Chaque item rapporte sa valeur (catalogue.valeur_item : +1 fini, +2 complexe ou sans source), la moitié
   s'il vient d'une source ou d'un producteur occupé, ou s'il passe par une connexion occupée. (Le lot 3 du
   système de production remplace ces liaisons par l'inventaire.)
5. Points d'un bâtiment = base + items reçus ; occupé, il ne rapporte que 50 %. Les UR vont à la religion du bâtiment.
6. Totaux par ville, par groupe (UM plafonnées à 75 % des UC du groupe) et par civilisation ; inventaire des places
   libres de sources et des bonus inutilisés.

Les demi-points (bâtiments occupés, partages) sont gardés tels quels ; les totaux sont arrondis au dixième.

Anomalies : règles enfreintes par ce qui est déclaré (limite dépassée, source pleine…). La déclaration (lot 4) refuse
toute modification qui en crée une nouvelle (`nouvelles_anomalies`) ; le calcul, lui, ignore simplement ce qui est
en trop, dans l'ordre des identifiants (le plus ancien garde sa place).
"""
from dataclasses import dataclass, field

from . import catalogue as cat


# ===== Données d'entrée =====

@dataclass
class Batiment:
    id: int
    ville_id: int
    type: str
    religion_id: int | None = None
    animaux: dict | None = None
    occupe: bool = False

@dataclass
class Alimentation:
    # Une place de la source utilisée par un bâtiment à bonus, pour un item brut
    id: int
    source_id: int
    bonus_id: int
    item: str
    cession_id: int | None = None  # place achetée : la source est celle d'une autre civilisation

@dataclass
class ItemDonne:
    # Un item fini d'un producteur (bâtiment à bonus ou spécial sans source) donné à un bâtiment receveur
    id: int
    producteur_id: int
    receveur_id: int
    cession_id: int | None = None  # bonus acheté : le producteur est celui d'une autre civilisation

@dataclass
class Connexion:
    id: int
    ville_a: int
    ville_b: int
    etat: str = "ouverte"  # proposee (entre civilisations, pas encore acceptée), ouverte, coupee, occupee
    type: str = "route"    # route ou maritime
    longueur: int | None = None
    relais: int = 0
    bateau_a: bool = False
    bateau_b: bool = False
    caravanier: bool = False
    gardee: bool = False   # coupée depuis moins de ALERTE_ENTREPOT_JOURS_RP : un entrepôt garde ses items (lot 9)

@dataclass
class Cession:
    # Places d'une source ou bonus inutilisés d'un producteur (batiment_id) cédés par une civilisation à une autre
    id: int
    cedant_id: int
    acheteur_id: int
    batiment_id: int
    nombre: int = 1

@dataclass
class Etat:
    villes: dict[int, int]  # ville_id -> civilisation_id
    batiments: list[Batiment] = field(default_factory=list)
    alimentations: list[Alimentation] = field(default_factory=list)
    items: list[ItemDonne] = field(default_factory=list)
    connexions: list[Connexion] = field(default_factory=list)
    cessions: list[Cession] = field(default_factory=list)


# ===== Outils =====

def _arrondi(valeur: float):
    valeur = round(valeur, 1)
    return int(valeur) if valeur == int(valeur) else valeur

def _vide():
    return {"UC": 0.0, "UM": 0.0, "UR": {}}

def _ajouter(total: dict, points: dict, religion_id: int | None, facteur: float = 1.0):
    for unite in ("UC", "UM"):
        total[unite] += points.get(unite, 0) * facteur
    if points.get("UR"):
        total["UR"][religion_id] = total["UR"].get(religion_id, 0) + points["UR"] * facteur

def _ajouter_total(total: dict, autre: dict, facteur: float = 1.0):
    total["UC"] += autre["UC"] * facteur
    total["UM"] += autre["UM"] * facteur
    for religion_id, valeur in autre["UR"].items():
        total["UR"][religion_id] = total["UR"].get(religion_id, 0) + valeur * facteur

def _sortie(total: dict) -> dict:
    return {
        "UC": _arrondi(total["UC"]),
        "UM": _arrondi(total["UM"]),
        "UR": {religion_id: _arrondi(valeur) for religion_id, valeur in total["UR"].items() if valeur},
        "UR_total": _arrondi(sum(total["UR"].values())),
    }

class _Unions:
    def __init__(self, elements):
        self.parent = {element: element for element in elements}

    def trouver(self, element):
        while self.parent[element] != element:
            self.parent[element] = self.parent[self.parent[element]]
            element = self.parent[element]
        return element

    def unir(self, a, b):
        ra, rb = self.trouver(a), self.trouver(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


# ===== Groupes de villes =====

def groupes(etat: Etat, valides: set[int] | None = None):
    """(composante, ensemble) : ville -> plus petit identifiant de sa composante (connexions ouvertes) et de son
    ensemble (connexions ouvertes ou occupées), entre villes d'une même civilisation. `valides` : identifiants des
    connexions sans anomalie (toutes si None)."""
    composantes, ensembles = _Unions(etat.villes), _Unions(etat.villes)
    for connexion in etat.connexions:
        if valides is not None and connexion.id not in valides:
            continue
        a, b = connexion.ville_a, connexion.ville_b
        if a not in etat.villes or b not in etat.villes or etat.villes[a] != etat.villes[b]:
            continue
        if connexion.etat == "ouverte":
            composantes.unir(a, b)
            ensembles.unir(a, b)
        elif connexion.etat == "occupee":
            ensembles.unir(a, b)
    return ({ville: composantes.trouver(ville) for ville in etat.villes},
            {ville: ensembles.trouver(ville) for ville in etat.villes})

def composantes_gardees(etat: Etat, valides: set[int] | None = None) -> dict:
    """ville -> composante en comptant aussi les connexions coupées depuis peu (Connexion.gardee) : deux villes de la
    même composante gardée mais pas de la même composante étaient reliées avant la coupure."""
    unions = _Unions(etat.villes)
    for connexion in etat.connexions:
        if valides is not None and connexion.id not in valides:
            continue
        a, b = connexion.ville_a, connexion.ville_b
        if a not in etat.villes or b not in etat.villes or etat.villes[a] != etat.villes[b]:
            continue
        if connexion.etat in ("ouverte", "occupee") or (connexion.etat == "coupee" and connexion.gardee):
            unions.unir(a, b)
    return {ville: unions.trouver(ville) for ville in etat.villes}

def relation(composante: dict, ensemble: dict, ville_a: int | None, ville_b: int | None) -> str | None:
    """« meme » : même composante ; « occupee » : reliées seulement par une connexion occupée ; None : non reliées."""
    if ville_a not in composante or ville_b not in composante:
        return None
    if composante[ville_a] == composante[ville_b]:
        return "meme"
    if ensemble[ville_a] == ensemble[ville_b]:
        return "occupee"
    return None


# ===== Connexions =====

def capacite_maritime(actifs: dict, ville_id: int) -> int:
    """Liaisons maritimes possibles depuis une ville : 1 par port, 2 de plus par phare (un phare par port)."""
    ports = sum(1 for b in actifs.values() if b.ville_id == ville_id and b.type == "port")
    phares = sum(1 for b in actifs.values() if b.ville_id == ville_id and b.type == "phare")
    return ports + cat.LIAISONS_PAR_PHARE * min(phares, ports)

def _connexions_valides(etat: Etat, actifs: dict, anomalie) -> set[int]:
    def a_un(ville_id, type_):
        return any(b.ville_id == ville_id and b.type == type_ for b in actifs.values())

    valides, paires, liaisons = set(), set(), {}
    for c in sorted(etat.connexions, key=lambda c: c.id):
        nom = (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type)
        connues = [v for v in (c.ville_a, c.ville_b) if v in etat.villes]
        if c.type not in cat.CONNEXIONS:
            anomalie("connexion_type", f"Type de connexion inconnu : {c.type}.", connexion_id=c.id)
            continue
        if c.ville_a == c.ville_b:
            anomalie("connexion_boucle", f"{nom} : une connexion relie deux villes différentes.", connexion_id=c.id)
            continue
        paire = (c.type, min(c.ville_a, c.ville_b), max(c.ville_a, c.ville_b))
        if paire in paires:
            anomalie("connexion_double", f"{nom} : ces deux villes sont déjà reliées ainsi.", connexion_id=c.id)
            continue
        if c.type == "route" and len(connues) == 2 and (c.longueur or 0) / ((c.relais or 0) + 1) > cat.DISTANCE_SANS_CARTOGRAPHE \
                and not any(a_un(v, "cartographe") for v in connues):
            anomalie("connexion_cartographe",
                     f"Route de plus de {cat.DISTANCE_SANS_CARTOGRAPHE} blocs entre deux relais : il faut un cartographe dans l'une des deux villes.",
                     connexion_id=c.id)
            continue
        if c.type == "maritime":
            if len(connues) == 2 and (c.longueur or 0) > cat.DISTANCE_SANS_CARTOGRAPHE and not any(a_un(v, "cartographe") for v in connues):
                anomalie("connexion_cartographe",
                         f"Liaison maritime de plus de {cat.DISTANCE_SANS_CARTOGRAPHE} blocs : il faut un cartographe dans l'une des deux villes.",
                         connexion_id=c.id)
                continue
            if any(not a_un(v, "port") for v in connues):
                anomalie("connexion_port", "Liaison maritime : il faut un port dans les deux villes.", connexion_id=c.id)
                continue
            if not (c.bateau_a or c.bateau_b):
                anomalie("connexion_bateau", "Liaison maritime : il faut un bateau dans au moins l'un des deux ports.", connexion_id=c.id)
                continue
            if any(liaisons.get(v, 0) >= capacite_maritime(actifs, v) for v in connues):
                anomalie("connexion_ports_pleins",
                         f"Liaison maritime : un port se connecte à un seul autre port, {cat.LIAISONS_PAR_PHARE} de plus avec un phare.",
                         connexion_id=c.id)
                continue
            for v in connues:
                liaisons[v] = liaisons.get(v, 0) + 1
        paires.add(paire)
        valides.add(c.id)
    return valides

def liens_commerciaux(etat: Etat, valides: set[int] | None = None) -> dict[tuple, str]:
    """{ (cédant, acheteur): « ouverte » ou « occupee » } : liaisons commerciales entre deux civilisations. Une route
    avec caravanier porte le commerce dans les deux sens, une liaison maritime dans le sens de ses bateaux (le bateau
    d'un port envoie). Une liaison ouverte l'emporte sur une liaison occupée ; coupée ou proposée, elle ne porte rien."""
    liens = {}
    for c in etat.connexions:
        if (valides is not None and c.id not in valides) or c.etat not in ("ouverte", "occupee"):
            continue
        civ_a, civ_b = etat.villes.get(c.ville_a), etat.villes.get(c.ville_b)
        if not civ_a or not civ_b or civ_a == civ_b:
            continue
        sens = []
        if c.type == "route" and c.caravanier:
            sens = [(civ_a, civ_b), (civ_b, civ_a)]
        elif c.type == "maritime":
            sens = ([(civ_a, civ_b)] if c.bateau_a else []) + ([(civ_b, civ_a)] if c.bateau_b else [])
        for paire in sens:
            if liens.get(paire) != "ouverte":
                liens[paire] = c.etat
    return liens


# ===== Calcul =====

def calculer(etat: Etat) -> dict:
    anomalies = []

    def anomalie(code: str, message: str, **refs):
        anomalies.append({"code": code, "message": message, **refs})

    batiments = {b.id: b for b in sorted(etat.batiments, key=lambda b: b.id)}
    actifs: dict[int, Batiment] = {}

    # --- 1. Bâtiments ---
    vus_ville: dict[tuple, int] = {}
    vus_civilisation: dict[tuple, int] = {}
    for b in batiments.values():
        info = cat.batiment(b.type)
        if info is None:
            anomalie("type_inconnu", f"Type de bâtiment inconnu : {b.type}.", batiment_id=b.id)
            continue
        if b.ville_id not in etat.villes:
            anomalie("ville_inconnue", "Le bâtiment n'est dans aucune ville connue.", batiment_id=b.id)
            continue
        champs = info.get("champs") or ()
        if "religion" in champs and not b.religion_id:
            anomalie("religion", "Un bâtiment religieux doit avoir une religion.", batiment_id=b.id)
            continue
        if "animaux" in champs and not cat.especes_valides(b.animaux):
            anomalie("animaux", f"Un pâturage doit abriter au moins {cat.ANIMAUX_MIN} animaux d'une même espèce.", batiment_id=b.id)
            continue
        limite = info.get("limite")
        if limite == "ville":
            cle = (b.ville_id, b.type)
            if cle in vus_ville:
                anomalie("limite_ville", f"{info['label']} : un seul par ville.", batiment_id=b.id)
                continue
            vus_ville[cle] = b.id
        elif limite == "civilisation":
            cle = (etat.villes[b.ville_id], b.type)
            if cle in vus_civilisation:
                anomalie("limite_civilisation", f"{info['label']} : un seul par civilisation.", batiment_id=b.id)
                continue
            vus_civilisation[cle] = b.id
        actifs[b.id] = b

    # Phares : un par port de la ville
    for ville_id in etat.villes:
        ports = sum(1 for b in actifs.values() if b.ville_id == ville_id and b.type == "port")
        phares = [b for b in actifs.values() if b.ville_id == ville_id and b.type == "phare"]
        for phare in phares[ports:]:
            anomalie("limite_port", "Phare : il en faut un port par phare dans la ville.", batiment_id=phare.id)
            del actifs[phare.id]

    # --- 1 bis. Connexions ---
    valides = _connexions_valides(etat, actifs, anomalie)
    composante, ensemble = groupes(etat, valides)
    gardees = composantes_gardees(etat, valides)
    entrepots = {b.ville_id for b in actifs.values() if b.type == "entrepot" and not b.occupe}
    commerce = liens_commerciaux(etat, valides)

    # --- 1 ter. Cessions : le bâtiment cédé doit être un bâtiment actif du cédant ---
    cessions: dict[int, Cession] = {}
    for c in sorted(etat.cessions, key=lambda c: c.id):
        b = actifs.get(c.batiment_id)
        if b is None or etat.villes.get(b.ville_id) != c.cedant_id or c.acheteur_id == c.cedant_id or (c.nombre or 0) < 1:
            anomalie("cession_orpheline", "Cession d'un bâtiment absent, en anomalie ou d'une autre civilisation.", cession_id=c.id)
            continue
        if cat.batiment(b.type)["categorie"] != "source" and not cat.est_producteur(b.type):
            anomalie("cession_incompatible", f"{cat.batiment(b.type)['label']} n'a rien à céder.", cession_id=c.id)
            continue
        cessions[c.id] = c
    servies: dict[int, int] = {}                # cession -> places ou items branchés par l'acheteur

    def cession_de(ligne, batiment_cede: Batiment, cote: Batiment) -> Cession | None:
        """La cession d'une alimentation ou d'un item acheté, si elle porte bien sur ce bâtiment et vers la
        civilisation du bâtiment qui s'en sert ; sinon une anomalie."""
        c = cessions.get(ligne.cession_id)
        if c is None or c.batiment_id != batiment_cede.id or etat.villes.get(cote.ville_id) != c.acheteur_id:
            return None
        return c

    # --- 2. Alimentations ---
    places_prises: dict[int, int] = {}          # source -> places cédées puis alimentations déclarées valides
    bruts_recus: dict[int, int] = {}            # bonus -> alimentations déclarées valides
    qualites: dict[int, list[bool]] = {}        # producteur -> items qu'il peut produire (True : dégradé)
    places_cedees: dict[int, int] = {}
    for c in cessions.values():
        source = actifs[c.batiment_id]
        if cat.batiment(source.type)["categorie"] != "source":
            continue
        if places_prises.get(source.id, 0) + c.nombre > cat.places_source(source.type, source.animaux):
            anomalie("cession_source_pleine", "La source n'a plus assez de places pour ce qu'elle a cédé.", cession_id=c.id)
            continue
        places_prises[source.id] = places_prises.get(source.id, 0) + c.nombre
        places_cedees[source.id] = places_cedees.get(source.id, 0) + c.nombre
    for a in sorted(etat.alimentations, key=lambda a: a.id):
        source, bonus = actifs.get(a.source_id), actifs.get(a.bonus_id)
        if source is None or bonus is None:
            anomalie("alimentation_orpheline", "Source ou bâtiment à bonus absent ou en anomalie.", alimentation_id=a.id)
            continue
        if cat.batiment(source.type)["categorie"] != "source" or cat.batiment(bonus.type)["categorie"] != "bonus":
            anomalie("alimentation_incompatible", "Une alimentation relie une source à un bâtiment à bonus.", alimentation_id=a.id)
            continue
        if a.item not in cat.items_bruts_produits(source.type, source.animaux) or a.item not in (cat.batiment(bonus.type).get("accepte") or ()):
            anomalie("alimentation_incompatible",
                     f"{cat.batiment(source.type)['label']} ne fournit pas ce qu'il faut à : {cat.batiment(bonus.type)['label']}.",
                     alimentation_id=a.id)
            continue
        cession = None
        if a.cession_id is not None:
            cession = cession_de(a, source, bonus)
            if cession is None:
                anomalie("alimentation_cession", "Place de source achetée sans cession en cours.", alimentation_id=a.id)
                continue
            if servies.get(cession.id, 0) >= cession.nombre:
                anomalie("cession_epuisee", "Toutes les places achetées sont déjà branchées.", alimentation_id=a.id)
                continue
        elif places_prises.get(source.id, 0) >= cat.places_source(source.type, source.animaux):
            anomalie("source_pleine", "Toutes les places de la source sont prises.", alimentation_id=a.id)
            continue
        if bruts_recus.get(bonus.id, 0) >= cat.sources_max(bonus.type):
            anomalie("bonus_plein", f"{cat.batiment(bonus.type)['label']} reçoit au plus {cat.sources_max(bonus.type)} items bruts.", alimentation_id=a.id)
            continue
        if cession is not None:
            servies[cession.id] = servies.get(cession.id, 0) + 1
            lien = commerce.get((cession.cedant_id, cession.acheteur_id))
        else:
            places_prises[source.id] = places_prises.get(source.id, 0) + 1
            lien = relation(composante, ensemble, source.ville_id, bonus.ville_id)
        bruts_recus[bonus.id] = bruts_recus.get(bonus.id, 0) + 1
        if lien is None:
            continue  # villes non reliées : la place reste prise, rien ne passe
        qualites.setdefault(bonus.id, []).append(source.occupe or lien == "occupee" or bonus.occupe)

    # Spéciaux sans source : un item chacun
    for b in actifs.values():
        if cat.produit_sans_source(b.type):
            qualites[b.id] = [b.occupe] * cat.ITEMS_PAR_PRODUCTEUR_SANS_SOURCE
    for producteur_id in qualites:
        qualites[producteur_id].sort()  # les items sains d'abord

    def capacite_declaree(b: Batiment) -> int:
        if cat.produit_sans_source(b.type):
            return cat.ITEMS_PAR_PRODUCTEUR_SANS_SOURCE
        return bruts_recus.get(b.id, 0)

    # --- 3. Items finis donnés ---
    points: dict[int, dict] = {b.id: cat.points_base(b.type) for b in actifs.values()}
    items_recus: dict[int, int] = {}
    items_donnes: dict[int, int] = {}           # bonus cédés puis items déclarés valides, par producteur
    items_produits: dict[int, int] = {}         # effectivement produits et donnés
    bonus_cedes: dict[int, int] = {}
    details_items = {}
    for c in cessions.values():
        producteur = actifs[c.batiment_id]
        if not cat.est_producteur(producteur.type):
            continue
        if items_donnes.get(producteur.id, 0) + c.nombre > capacite_declaree(producteur):
            anomalie("cession_sans_production", "Le producteur ne produit plus assez pour ce qu'il a cédé.", cession_id=c.id)
            continue
        items_donnes[producteur.id] = items_donnes.get(producteur.id, 0) + c.nombre
        bonus_cedes[producteur.id] = bonus_cedes.get(producteur.id, 0) + c.nombre
    # Les items propres d'abord, puis les items achetés
    for i in sorted(etat.items, key=lambda i: (i.cession_id is not None, i.id)):
        producteur, receveur = actifs.get(i.producteur_id), actifs.get(i.receveur_id)
        if producteur is None or receveur is None:
            anomalie("item_orphelin", "Producteur ou bâtiment receveur absent ou en anomalie.", item_id=i.id)
            continue
        if not cat.est_producteur(producteur.type):
            anomalie("item_incompatible", f"{cat.batiment(producteur.type)['label']} ne produit pas d'item fini.", item_id=i.id)
            continue
        item = cat.item_fini(producteur.type)
        if receveur.type not in cat.item(item)["donne_a"]:
            anomalie("item_incompatible",
                     f"{cat.item(item)['label']} ne se donne pas à : {cat.batiment(receveur.type)['label']}.", item_id=i.id)
            continue
        cession = None
        if i.cession_id is not None:
            cession = cession_de(i, producteur, receveur)
            if cession is None or producteur.id not in bonus_cedes:
                anomalie("item_cession", "Bonus acheté sans cession en cours.", item_id=i.id)
                continue
            if servies.get(cession.id, 0) >= cession.nombre:
                anomalie("cession_epuisee", "Tous les bonus achetés sont déjà donnés.", item_id=i.id)
                continue
        elif items_donnes.get(producteur.id, 0) >= capacite_declaree(producteur):
            anomalie("item_sans_production", "Le producteur donne plus d'items qu'il n'en produit.", item_id=i.id)
            continue
        if items_recus.get(receveur.id, 0) >= cat.EMPLACEMENTS_PAR_BATIMENT:
            anomalie("receveur_plein", f"Un bâtiment reçoit au plus {cat.EMPLACEMENTS_PAR_BATIMENT} items finis.", item_id=i.id)
            continue
        if cession is not None:
            servies[cession.id] = servies.get(cession.id, 0) + 1
            lien = commerce.get((cession.cedant_id, cession.acheteur_id))
        else:
            items_donnes[producteur.id] = items_donnes.get(producteur.id, 0) + 1
            lien = relation(composante, ensemble, producteur.ville_id, receveur.ville_id)
            if lien is None and receveur.ville_id in entrepots and producteur.ville_id in gardees \
                    and gardees.get(producteur.ville_id) == gardees.get(receveur.ville_id):
                lien = "gardee"  # coupée depuis peu : l'entrepôt de la ville du receveur garde l'item
        items_recus[receveur.id] = items_recus.get(receveur.id, 0) + 1

        rang = items_produits.get(producteur.id, 0)
        production = qualites.get(producteur.id, [])
        if rang >= len(production) or lien is None:
            raison = ("pas de liaison commerciale" if cession is not None else "villes non reliées") if lien is None else "production interrompue"
            details_items[i.id] = {"actif": False, "points": 0, "raison": raison}
            continue
        items_produits[producteur.id] = rang + 1
        degrade = production[rang] or lien == "occupee"
        valeur = cat.valeur_item(item) * (cat.PART_ITEM_OCCUPE if degrade else 1)
        unite = cat.item(item)["unite"]
        points[receveur.id][unite] = points[receveur.id].get(unite, 0) + valeur
        details_items[i.id] = {"actif": True, "points": valeur, "unite": unite, "degrade": degrade, "raison": None,
                               "garde": lien == "gardee"}

    # --- 4. Points des bâtiments et des villes ---
    villes = {ville_id: _vide() for ville_id in etat.villes}
    sortie_batiments = {}
    for b in batiments.values():
        if b.id not in actifs:
            sortie_batiments[b.id] = {"actif": False, "points": {}, "ville_id": b.ville_id}
            continue
        facteur = cat.PART_OCCUPEE if b.occupe else 1.0
        total = _vide()
        _ajouter(total, points[b.id], b.religion_id, facteur)
        _ajouter_total(villes[b.ville_id], total)
        sortie = {"actif": True, "ville_id": b.ville_id, "points": _sortie(total), "occupe": b.occupe}
        if cat.batiment(b.type)["categorie"] == "source":
            places = cat.places_source(b.type, b.animaux)
            sortie["places"] = places
            sortie["places_libres"] = max(0, places - places_prises.get(b.id, 0))
            sortie["places_cedees"] = places_cedees.get(b.id, 0)
        if cat.est_producteur(b.type):
            sortie["items_produits"] = len(qualites.get(b.id, []))
            sortie["bonus_inutilises"] = max(0, capacite_declaree(b) - items_donnes.get(b.id, 0))
            sortie["bonus_cedes"] = bonus_cedes.get(b.id, 0)
        if b.type in cat.receveurs():
            sortie["items_recus"] = items_recus.get(b.id, 0)
        sortie_batiments[b.id] = sortie

    # --- 5. Groupes et plafond des soldats ---
    membres: dict[int, list[int]] = {}
    for ville_id, racine in composante.items():
        membres.setdefault(racine, []).append(ville_id)
    propres = {}
    for racine, liste in membres.items():
        propres[racine] = _vide()
        for ville_id in liste:
            _ajouter_total(propres[racine], villes[ville_id])
    sortie_groupes = []
    ratio_um = {}
    for racine, liste in sorted(membres.items()):
        effectif = _vide()
        _ajouter_total(effectif, propres[racine])
        partages = _vide()
        for autre in membres:
            if autre != racine and ensemble[autre] == ensemble[racine]:
                _ajouter_total(partages, propres[autre], cat.PART_PARTAGEE_OCCUPEE)
        _ajouter_total(effectif, partages)
        plafond = cat.PLAFOND_SOLDATS * effectif["UC"]
        um_retenues = min(effectif["UM"], plafond)
        ratio_um[racine] = um_retenues / effectif["UM"] if effectif["UM"] else 1.0
        sortie_groupes.append({
            "id": racine,
            "civilisation_id": etat.villes[racine],
            "villes": sorted(liste),
            "propres": _sortie(propres[racine]),
            "partages": _sortie(partages),
            "total": _sortie(effectif),
            "plafond_UM": _arrondi(plafond),
            "UM_retenues": _arrondi(um_retenues),
        })

    sortie_villes = {}
    civilisations: dict[int, dict] = {}
    for ville_id, total in villes.items():
        um_retenues = total["UM"] * ratio_um[composante[ville_id]]
        sortie_villes[ville_id] = {**_sortie(total), "UM_retenues": _arrondi(um_retenues), "groupe": composante[ville_id]}
        civ = civilisations.setdefault(etat.villes[ville_id], _vide())
        _ajouter_total(civ, {"UC": total["UC"], "UM": um_retenues, "UR": total["UR"]})

    # --- 6. Inventaire ---
    places_libres = [{"source_id": b_id, "items": list(cat.items_bruts_produits(batiments[b_id].type, batiments[b_id].animaux)),
                      "nombre": sortie["places_libres"]}
                     for b_id, sortie in sortie_batiments.items() if sortie.get("places_libres")]
    bonus_inutilises = [{"producteur_id": b_id, "item": cat.item_fini(batiments[b_id].type), "nombre": sortie["bonus_inutilises"]}
                        for b_id, sortie in sortie_batiments.items() if sortie.get("bonus_inutilises")]

    return {
        "batiments": sortie_batiments,
        "items": details_items,
        "villes": sortie_villes,
        "groupes": sortie_groupes,
        "civilisations": {civ_id: _sortie(total) for civ_id, total in civilisations.items()},
        "inventaire": {"places_libres": places_libres, "bonus_inutilises": bonus_inutilises},
        "connexions": {c.id: {"valide": c.id in valides,
                              "relie": c.id in valides and c.etat in ("ouverte", "occupee")} for c in etat.connexions},
        "commerce": commerce,
        "cessions": {c.id: {"valide": c.id in cessions and not any(a.get("cession_id") == c.id for a in anomalies),
                            "servies": servies.get(c.id, 0),
                            "lien": commerce.get((c.cedant_id, c.acheteur_id))} for c in etat.cessions},
        "anomalies": anomalies,
    }


def _cle_anomalie(anomalie: dict) -> tuple:
    return (anomalie["code"], anomalie.get("batiment_id"), anomalie.get("alimentation_id"), anomalie.get("item_id"),
            anomalie.get("connexion_id"), anomalie.get("cession_id"))

def nouvelles_anomalies(avant: dict, apres: dict) -> list[dict]:
    """Anomalies de `apres` absentes de `avant` (deux résultats de `calculer`) : une modification qui en crée est refusée."""
    connues = {_cle_anomalie(a) for a in avant["anomalies"]}
    return [a for a in apres["anomalies"] if _cle_anomalie(a) not in connues]
