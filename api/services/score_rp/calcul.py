"""
Calcul du score RP avec le système de production (docs/SCORE_RP.md, docs/PLAN_PRODUCTION.md ; données de
score_rp/catalogue.py).

Fonctions pures : elles prennent un `Etat` (villes, bâtiments, productions, réceptions, connexions, cessions) et ne
lisent pas la base de données, pour être testées seules (Shard-API/tests/test_score_rp.py). Le score n'est pas
stocké : il est recalculé à chaque lecture.

Les bâtiments ne sont pas reliés entre eux : ils produisent dans l'inventaire de leur réseau et y puisent.

Déroulé de `calculer` :
1. Bâtiments : type connu, champs requis, limites (1 par ville, 1 par civilisation, 1 phare par port). Un bâtiment en
   anomalie ne compte pas.
2. Connexions : mêmes règles qu'avant (ports, bateaux, places des ports). Réseau d'une ville : les villes
   de sa civilisation reliées par des connexions ouvertes (« composante »). Une connexion coupée ou occupée depuis
   moins de ALERTE_JOURS_RP relie encore, en alerte ; depuis moins de ALERTE_ENTREPOT_JOURS_RP aussi, si la ville qui
   reçoit a un entrepôt non occupé. Au-delà, ce qui passait par elle est suspendu. Les composantes reliées par une
   connexion occupée se partagent 50 % de leurs points (« ensemble »), comme avant.
3. Inventaire, par étage d'items : bruts, puis finis, puis complexes. À chaque étage :
   - entrées : sources (étage brut : PLACES_PAR_SOURCE items du type choisi, le premier possible si rien n'est
     déclaré), productions des ateliers servies à un étage d'avant, spéciaux sans source (étage fini) ;
   - sorties, dans cet ordre : cessions données (réservées d'abord, pour que le score de l'acheteur ne dépende pas de
     ce que le cédant fait ensuite), puis productions des ateliers dont la recette prend cet étage (l'étage le plus
     haut de ses ingrédients ; un ingrédient « a|b » se prend parmi a ou b), puis réceptions ;
     chaque groupe est servi dans l'ordre des identifiants (les plus anciennes déclarations d'abord) ;
   - chaque demande prend d'abord dans son réseau (sa ville d'abord), puis par une connexion en alerte ; elle préfère
     les items sains aux items dégradés. Rien n'est jamais pris deux fois : l'inventaire n'est jamais négatif.
   Un item est **dégradé** s'il vient d'un bâtiment occupé, d'un item dégradé, ou d'une cession passée par une liaison
   occupée : il ne rapporte que PART_ITEM_OCCUPE de sa valeur. Il est **en alerte** s'il a passé une connexion coupée
   ou occupée depuis peu : il compte encore, avec un avertissement.
4. Points d'un bâtiment = base (moins COUT_CIVIL UC pour une source ou un atelier, ses travailleurs) + items reçus
   (catalogue.valeur_item, moitié si dégradé) ; occupé, il ne rapporte que 50 %. Les UR vont à la religion du
   bâtiment.
5. Totaux par ville, par groupe (UM plafonnées à 100 % des UC totales du groupe, travailleurs compris) et par civilisation ; inventaire de chaque
   réseau ; état de chaque production, réception et cession.

État d'une production, d'une réception ou d'une cession :
- « servie » : tout ce qui est demandé est là ; « alerte » : servie, mais en partie par une connexion en alerte ;
- « partielle » : une production n'a pu faire qu'une partie de sa quantité ;
- « suspendue » : il manque des items qui sont dans une ville coupée depuis trop longtemps (ils reviendront avec la
  connexion) ;
- « manque » : il manque des items que rien ne produit (la déclaration refuse d'en arriver là, lot 4).

Les demi-points (bâtiments occupés, items dégradés, partages) sont gardés tels quels ; les totaux sont arrondis au
dixième.

Anomalies : règles enfreintes par ce qui est déclaré (limite dépassée, item qui ne va pas à ce bâtiment…). La
déclaration refuse toute modification qui en crée une nouvelle (`nouvelles_anomalies`) ; le calcul, lui, ignore
simplement ce qui est en trop, dans l'ordre des identifiants (le plus ancien garde sa place). Un manque d'items n'est
pas une anomalie : c'est l'état de la demande (voir `manques`).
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
class Production:
    # Atelier : un item de ses recettes et la quantité déclarée ; source : l'item brut choisi (quantité ignorée)
    id: int
    batiment_id: int
    item: str
    quantite: int = 1

@dataclass
class Reception:
    # Un item fini ou complexe reçu par un bâtiment civil, militaire ou religieux
    id: int
    receveur_id: int
    item: str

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
    depuis_jours_rp: float | None = None  # coupée ou occupée depuis tant de jours RP (None : on ne sait pas, suspendue)

@dataclass
class Cession:
    # `nombre` items cédés par une civilisation à une autre, du réseau d'une ville du cédant à celui d'une ville de
    # l'acheteur
    id: int
    cedant_id: int
    acheteur_id: int
    item: str
    cedant_ville_id: int
    acheteur_ville_id: int
    nombre: int = 1

@dataclass
class Etat:
    villes: dict[int, int]  # ville_id -> civilisation_id
    batiments: list[Batiment] = field(default_factory=list)
    productions: list[Production] = field(default_factory=list)
    receptions: list[Reception] = field(default_factory=list)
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

def _internes(etat: Etat, valides: set[int] | None):
    """Connexions valides entre deux villes connues d'une même civilisation."""
    for connexion in etat.connexions:
        if valides is not None and connexion.id not in valides:
            continue
        a, b = connexion.ville_a, connexion.ville_b
        if a in etat.villes and b in etat.villes and etat.villes[a] == etat.villes[b]:
            yield connexion

def groupes(etat: Etat, valides: set[int] | None = None):
    """(composante, ensemble) : ville -> plus petit identifiant de sa composante (connexions ouvertes) et de son
    ensemble (connexions ouvertes ou occupées), entre villes d'une même civilisation. `valides` : identifiants des
    connexions sans anomalie (toutes si None)."""
    composantes, ensembles = _Unions(etat.villes), _Unions(etat.villes)
    for connexion in _internes(etat, valides):
        if connexion.etat == "ouverte":
            composantes.unir(connexion.ville_a, connexion.ville_b)
            ensembles.unir(connexion.ville_a, connexion.ville_b)
        elif connexion.etat == "occupee":
            ensembles.unir(connexion.ville_a, connexion.ville_b)
    return ({ville: composantes.trouver(ville) for ville in etat.villes},
            {ville: ensembles.trouver(ville) for ville in etat.villes})

def reseaux_interrompus(etat: Etat, valides: set[int] | None = None, delai: float | None = None) -> dict:
    """ville -> réseau en comptant aussi les connexions coupées ou occupées depuis moins de `delai` jours RP (toutes si
    `delai` est None). Deux villes du même réseau ainsi compté, mais pas de la même composante, étaient reliées avant
    l'interruption."""
    unions = _Unions(etat.villes)
    for connexion in _internes(etat, valides):
        if connexion.etat == "ouverte":
            unions.unir(connexion.ville_a, connexion.ville_b)
        elif connexion.etat in ("coupee", "occupee"):
            if delai is None or (connexion.depuis_jours_rp is not None and connexion.depuis_jours_rp < delai):
                unions.unir(connexion.ville_a, connexion.ville_b)
    return {ville: unions.trouver(ville) for ville in etat.villes}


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
        if c.type == "maritime":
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




# ===== Inventaire =====

ETAGES = ("brut", "fini", "complexe")

def etage(item: str | None) -> str | None:
    """Étage d'un item : brut, fini ou complexe (None s'il est inconnu)."""
    if item in cat.ITEMS_BRUTS:
        return "brut"
    if cat.est_complexe(item):
        return "complexe"
    if item in cat.ITEMS_FINIS:
        return "fini"
    return None

def etage_recette(besoins: dict[str, int]) -> str | None:
    """Étage où une recette se sert : le plus haut de ses ingrédients (« pain|patate » : fini)."""
    rangs = [ETAGES.index(e) for ingredient in besoins for e in map(etage, cat.alternatives(ingredient)) if e]
    return ETAGES[max(rangs)] if rangs else None

@dataclass
class _Unite:
    # Un item de l'inventaire : où il est, d'où il vient, ce qu'il est devenu
    item: str
    ville_id: int
    origine: tuple                 # ("batiment", id) ou ("cession", id)
    degrade: bool = False
    alerte: bool = False
    prise: str | None = None       # None : libre ; sinon « production », « reception » ou « cession »
    preneur: tuple | None = None   # ("batiment", id) ou ("cession", id) qui l'a pris

class _Inventaire:
    """Tous les items produits, ville par ville. Une demande faite depuis une ville prend un item libre de son réseau
    (sa ville d'abord), sinon d'une ville reliée par une connexion en alerte ; les items sains d'abord."""

    def __init__(self, composante: dict, court: dict, long: dict, toutes: dict, entrepots: set[int]):
        self.unites: list[_Unite] = []
        self.composante, self.court, self.long, self.toutes, self.entrepots = composante, court, long, toutes, entrepots

    def ajouter(self, item: str, ville_id: int, origine: tuple, degrade: bool = False, alerte: bool = False):
        self.unites.append(_Unite(item, ville_id, origine, degrade, alerte))

    def _niveau(self, ville: int, autre: int) -> int | None:
        """0 : même ville ; 1 : même réseau ; 2 : par une connexion en alerte ; None : hors de portée."""
        if self.composante.get(ville) == self.composante.get(autre):
            return 0 if ville == autre else 1
        if self.court.get(ville) == self.court.get(autre):
            return 2
        if ville in self.entrepots and self.long.get(ville) == self.long.get(autre):
            return 2
        return None

    def _candidats(self, ingredient: str, ville: int) -> list[tuple]:
        items = set(cat.alternatives(ingredient))
        candidats = []
        for rang, unite in enumerate(self.unites):
            if unite.prise is None and unite.item in items:
                niveau = self._niveau(ville, unite.ville_id)
                if niveau is not None:
                    candidats.append((niveau == 2, unite.degrade, unite.alerte, niveau, rang, unite))
        return sorted(candidats, key=lambda c: c[:5])

    def prendre(self, besoins: dict[str, int], ville: int, usage: str, preneur: tuple) -> list[tuple[_Unite, bool]] | None:
        """Prend d'un coup les items de `besoins` ({ ingrédient: nombre }, « a|b » au choix) pour une demande faite
        depuis `ville`, ou rien s'il en manque un. Renvoie [(item pris, passé par une connexion en alerte)]."""
        choisis = []
        for ingredient, nombre in besoins.items():
            pris = {id(u) for u, _ in choisis}
            candidats = [c for c in self._candidats(ingredient, ville) if id(c[5]) not in pris]
            if len(candidats) < nombre:
                return None
            choisis += [(c[5], c[0] or c[5].alerte) for c in candidats[:nombre]]
        for unite, _ in choisis:
            unite.prise, unite.preneur = usage, preneur
        return choisis

    def suspendu(self, besoins: dict[str, int], ville: int) -> bool:
        """Les items qui manquent sont-ils dans une ville coupée depuis trop longtemps (ils reviendraient avec la
        connexion) ?"""
        for ingredient, nombre in besoins.items():
            items = set(cat.alternatives(ingredient))
            libres = sum(1 for u in self.unites if u.prise is None and u.item in items
                         and self.toutes.get(ville) == self.toutes.get(u.ville_id))
            if libres < nombre:
                return False
        return True


def _statut(fait: int, demande: int, alerte: bool, suspendu: bool) -> str:
    if fait >= demande:
        return "alerte" if alerte else "servie"
    if suspendu:
        return "suspendue"
    return "partielle" if fait else "manque"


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

    # --- 2. Connexions et réseaux ---
    valides = _connexions_valides(etat, actifs, anomalie)
    composante, ensemble = groupes(etat, valides)
    entrepots = {b.ville_id for b in actifs.values() if b.type == "entrepot" and not b.occupe}
    inventaire = _Inventaire(composante,
                             reseaux_interrompus(etat, valides, cat.ALERTE_JOURS_RP),
                             reseaux_interrompus(etat, valides, cat.ALERTE_ENTREPOT_JOURS_RP),
                             reseaux_interrompus(etat, valides, None),
                             entrepots)
    commerce = liens_commerciaux(etat, valides)

    # --- 3. Déclarations : ce qui est en trop ou ne va pas est une anomalie ---
    productions: dict[int, list[tuple[Production, int]]] = {}  # atelier -> [(production, quantité retenue)]
    choix_sources: dict[int, str] = {}                         # source -> item brut choisi
    for p in sorted(etat.productions, key=lambda p: p.id):
        b = actifs.get(p.batiment_id)
        if b is None:
            anomalie("production_orpheline", "Production d'un bâtiment absent ou en anomalie.", production_id=p.id)
            continue
        info = cat.batiment(b.type)
        if info["categorie"] == "bonus":
            if p.item not in cat.recettes(b.type):
                anomalie("production_incompatible", f"{info['label']} ne produit pas cet item.", production_id=p.id)
                continue
            lignes = productions.setdefault(b.id, [])
            if any(autre.item == p.item for autre, _ in lignes):
                anomalie("production_double", f"{info['label']} : une seule ligne par item produit.", production_id=p.id)
                continue
            if (p.quantite or 0) < 1:
                anomalie("production_quantite", "Une production compte au moins 1 item.", production_id=p.id)
                continue
            maximum = cat.production_max(b.type)
            restant = maximum - sum(n for _, n in lignes)
            if p.quantite > restant:
                anomalie("production_trop", f"{info['label']} produit au plus {maximum} items en tout.", production_id=p.id)
            if restant > 0:
                lignes.append((p, min(p.quantite, restant)))
        elif info["categorie"] == "source" and cat.places_source(b.type, b.animaux):
            if p.item not in cat.items_bruts_produits(b.type, b.animaux):
                anomalie("source_incompatible", f"{info['label']} ne produit pas cet item.", production_id=p.id)
                continue
            if b.id in choix_sources:
                anomalie("source_double", f"{info['label']} : un seul type d'item par source.", production_id=p.id)
                continue
            choix_sources[b.id] = p.item
        else:
            anomalie("production_incompatible", f"{info['label']} ne déclare pas de production.", production_id=p.id)

    receptions: list[Reception] = []
    recues: dict[int, int] = {}
    for r in sorted(etat.receptions, key=lambda r: r.id):
        receveur = actifs.get(r.receveur_id)
        info_item = cat.item(r.item)
        if receveur is None:
            anomalie("reception_orpheline", "Réception d'un bâtiment absent ou en anomalie.", reception_id=r.id)
            continue
        if info_item is None or receveur.type not in info_item["donne_a"]:
            anomalie("reception_incompatible",
                     f"{(info_item or {}).get('label', r.item)} ne se donne pas à : {cat.batiment(receveur.type)['label']}.",
                     reception_id=r.id)
            continue
        place = cat.emplacements(receveur.type)
        if recues.get(receveur.id, 0) >= place:
            anomalie("receveur_plein", f"{cat.batiment(receveur.type)['label']} reçoit au plus {place} item{'s' if place > 1 else ''}.",
                     reception_id=r.id)
            continue
        recues[receveur.id] = recues.get(receveur.id, 0) + 1
        receptions.append(r)

    cessions: list[Cession] = []
    for c in sorted(etat.cessions, key=lambda c: c.id):
        if etage(c.item) is None:
            anomalie("cession_item", f"Item inconnu : {c.item}.", cession_id=c.id)
            continue
        if etat.villes.get(c.cedant_ville_id) != c.cedant_id or etat.villes.get(c.acheteur_ville_id) != c.acheteur_id \
                or c.cedant_id == c.acheteur_id or (c.nombre or 0) < 1:
            anomalie("cession_orpheline", "Cession entre des villes absentes ou d'une autre civilisation.", cession_id=c.id)
            continue
        cessions.append(c)

    # --- 4. Inventaire, étage par étage ---
    production_sources: dict[int, dict[str, int]] = {}
    for b in actifs.values():
        places = cat.places_source(b.type, b.animaux)
        items = cat.items_bruts_produits(b.type, b.animaux)
        if not places or not items:
            continue
        choisi = choix_sources.get(b.id) or items[0]
        production_sources[b.id] = {choisi: places}
        for _ in range(places):
            inventaire.ajouter(choisi, b.ville_id, ("batiment", b.id), degrade=b.occupe)

    etats_productions, etats_receptions, etats_cessions = {}, {}, {}
    produits: dict[int, int] = {}
    points: dict[int, dict] = {b.id: cat.points_calcul(b.type) for b in actifs.values()}
    for niveau in ETAGES:
        if niveau == "fini":
            for b in actifs.values():
                if cat.produit_sans_source(b.type):
                    for _ in range(cat.ITEMS_PAR_PRODUCTEUR_SANS_SOURCE):
                        inventaire.ajouter(cat.item_fini(b.type), b.ville_id, ("batiment", b.id), degrade=b.occupe)

        # Cessions données : réservées d'abord
        for c in cessions:
            if etage(c.item) != niveau:
                continue
            lien = commerce.get((c.cedant_id, c.acheteur_id))
            servies, alerte = 0, False
            if lien is not None:
                for _ in range(c.nombre):
                    pris = inventaire.prendre({c.item: 1}, c.cedant_ville_id, "cession", ("cession", c.id))
                    if pris is None:
                        break
                    unite, par_alerte = pris[0]
                    inventaire.ajouter(c.item, c.acheteur_ville_id, ("cession", c.id),
                                       degrade=unite.degrade or lien == "occupee", alerte=par_alerte)
                    servies += 1
                    alerte = alerte or par_alerte
            suspendu = lien is not None and inventaire.suspendu({c.item: c.nombre - servies}, c.cedant_ville_id)
            etats_cessions[c.id] = {"servies": servies, "nombre": c.nombre, "lien": lien,
                                    "statut": "sans_liaison" if lien is None else _statut(servies, c.nombre, alerte, suspendu)}

        # Productions des ateliers dont la recette prend cet étage, dans l'ordre des déclarations
        lignes = sorted(((bonus_id, p, quantite) for bonus_id, liste in productions.items() for p, quantite in liste),
                        key=lambda e: e[1].id)
        for bonus_id, p, quantite in lignes:
            bonus = actifs[bonus_id]
            besoins = cat.entrees(bonus.type, p.item)
            if etage_recette(besoins) != niveau:
                continue
            fait, alerte = 0, False
            for _ in range(quantite):
                pris = inventaire.prendre(besoins, bonus.ville_id, "production", ("batiment", bonus.id))
                if pris is None:
                    break
                par_alerte = any(a for _, a in pris)
                inventaire.ajouter(p.item, bonus.ville_id, ("batiment", bonus.id),
                                   degrade=bonus.occupe or any(u.degrade for u, _ in pris), alerte=par_alerte)
                fait += 1
                alerte = alerte or par_alerte
            produits[bonus_id] = produits.get(bonus_id, 0) + fait
            manque = {item: n * (quantite - fait) for item, n in besoins.items()}
            etats_productions[p.id] = {"batiment_id": bonus_id, "item": p.item, "quantite": quantite, "produits": fait,
                                       "statut": _statut(fait, quantite, alerte, inventaire.suspendu(manque, bonus.ville_id))}

        # Réceptions
        for r in receptions:
            if etage(r.item) != niveau:
                continue
            receveur = actifs[r.receveur_id]
            pris = inventaire.prendre({r.item: 1}, receveur.ville_id, "reception", ("batiment", receveur.id))
            if pris is None:
                etats_receptions[r.id] = {"receveur_id": receveur.id, "item": r.item, "points": 0,
                                          "statut": _statut(0, 1, False, inventaire.suspendu({r.item: 1}, receveur.ville_id))}
                continue
            unite, par_alerte = pris[0]
            valeur = cat.valeur_item(r.item) * (cat.PART_ITEM_OCCUPE if unite.degrade else 1)
            unite_score = cat.item(r.item)["unite"]
            points[receveur.id][unite_score] = points[receveur.id].get(unite_score, 0) + valeur
            etats_receptions[r.id] = {"receveur_id": receveur.id, "item": r.item, "points": _arrondi(valeur),
                                      "unite": unite_score, "degrade": unite.degrade,
                                      "statut": "alerte" if par_alerte else "servie"}

    # --- 5. Points des bâtiments et des villes ---
    villes = {ville_id: _vide() for ville_id in etat.villes}
    travailleurs = {ville_id: 0.0 for ville_id in etat.villes}   # UC prises par les sources et les ateliers
    sortie_batiments = {}
    for b in batiments.values():
        if b.id not in actifs:
            sortie_batiments[b.id] = {"actif": False, "points": {}, "ville_id": b.ville_id}
            continue
        facteur = cat.PART_OCCUPEE if b.occupe else 1.0
        total = _vide()
        _ajouter(total, points[b.id], b.religion_id, facteur)
        _ajouter_total(villes[b.ville_id], total)
        travailleurs[b.ville_id] += cat.cout_civil(b.type) * facteur
        sortie = {"actif": True, "ville_id": b.ville_id, "points": _sortie(total), "occupe": b.occupe}
        if b.id in production_sources:
            sortie["production"] = production_sources[b.id]
        if cat.batiment(b.type)["categorie"] == "bonus":
            sortie["quantite"] = sum(n for _, n in productions.get(b.id, []))
            sortie["produits"] = produits.get(b.id, 0)
            sortie["production_max"] = cat.production_max(b.type)
        if b.type in cat.receveurs():
            sortie["items_recus"] = sum(1 for e in etats_receptions.values() if e["receveur_id"] == b.id and e["statut"] in ("servie", "alerte"))
            sortie["emplacements"] = cat.emplacements(b.type)
        sortie_batiments[b.id] = sortie

    # Des travailleurs sans logements : aucun habitant, pas moins. Borné ville par ville, avant les réseaux et la
    # civilisation : une ville d'ateliers ne retire rien aux autres
    # UC_total : tous les habitants, ceux qui travaillent compris (UC : les habitants libres)
    uc_totales = {}
    for ville_id, total in villes.items():
        uc_totales[ville_id] = total["UC"] + travailleurs[ville_id]
        total["UC"] = max(0, total["UC"])

    # --- 6. Groupes et plafond des soldats ---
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
        # Le plafond compte tous les habitants, ceux qui travaillent compris : déclarer une mine ne retire pas de soldats
        uc_effectif = sum(uc_totales[ville_id] for ville_id in liste)
        uc_effectif += cat.PART_PARTAGEE_OCCUPEE * sum(uc_totales[ville_id] for ville_id, autre in composante.items()
                                                       if autre != racine and ensemble[autre] == ensemble[racine])
        plafond = cat.PLAFOND_SOLDATS * uc_effectif
        um_retenues = min(effectif["UM"], plafond)
        ratio_um[racine] = um_retenues / effectif["UM"] if effectif["UM"] else 1.0
        sortie_groupes.append({
            "id": racine,
            "civilisation_id": etat.villes[racine],
            "villes": sorted(liste),
            "propres": _sortie(propres[racine]),
            "partages": _sortie(partages),
            "total": {**_sortie(effectif), "UC_total": _arrondi(uc_effectif)},
            "plafond_UM": _arrondi(plafond),
            "UM_retenues": _arrondi(um_retenues),
        })

    sortie_villes = {}
    civilisations: dict[int, dict] = {}
    uc_civilisations: dict[int, float] = {}
    for ville_id, total in villes.items():
        um_retenues = total["UM"] * ratio_um[composante[ville_id]]
        sortie_villes[ville_id] = {**_sortie(total), "UC_total": _arrondi(uc_totales[ville_id]), "UM_retenues": _arrondi(um_retenues), "groupe": composante[ville_id]}
        civ = civilisations.setdefault(etat.villes[ville_id], _vide())
        _ajouter_total(civ, {"UC": total["UC"], "UM": um_retenues, "UR": total["UR"]})
        uc_civilisations[etat.villes[ville_id]] = uc_civilisations.get(etat.villes[ville_id], 0) + uc_totales[ville_id]

    # --- 7. Inventaire de chaque réseau ---
    reseaux: dict[int, dict[str, dict]] = {racine: {} for racine in membres}
    # D'où vient et où va chaque item : { réseau: { item: { "de" | "vers": { ("batiment" | "cession", id): nombre } } } }
    mouvements: dict[int, dict[str, dict]] = {racine: {} for racine in membres}
    for unite in inventaire.unites:
        trajet = mouvements[composante[unite.ville_id]].setdefault(unite.item, {"de": {}, "vers": {}})
        trajet["de"][unite.origine] = trajet["de"].get(unite.origine, 0) + 1
        if unite.preneur is not None:
            trajet["vers"][unite.preneur] = trajet["vers"].get(unite.preneur, 0) + 1
        compte = reseaux[composante[unite.ville_id]].setdefault(
            unite.item, {"produit": 0, "achete": 0, "pris": 0, "cede": 0, "libre": 0})
        compte["achete" if unite.origine[0] == "cession" else "produit"] += 1
        if unite.prise is None:
            compte["libre"] += 1
        else:
            compte["cede" if unite.prise == "cession" else "pris"] += 1
    sortie_inventaire = [{"reseau": racine, "civilisation_id": etat.villes[racine], "villes": sorted(membres[racine]),
                          "items": {item: reseaux[racine][item] for item in sorted(reseaux[racine])}}
                         for racine in sorted(reseaux)]

    return {
        "batiments": sortie_batiments,
        "productions": etats_productions,
        "receptions": etats_receptions,
        "cessions": etats_cessions,
        "villes": sortie_villes,
        "groupes": sortie_groupes,
        "civilisations": {civ_id: {**_sortie(total), "UC_total": _arrondi(uc_civilisations[civ_id])}
                          for civ_id, total in civilisations.items()},
        "inventaire": sortie_inventaire,
        "mouvements": mouvements,
        "connexions": {c.id: {"valide": c.id in valides,
                              "relie": c.id in valides and c.etat in ("ouverte", "occupee")} for c in etat.connexions},
        "commerce": commerce,
        "anomalies": anomalies,
    }


def items_manquants(etat: Etat, resultat: dict) -> dict[int, dict[str, int]]:
    """{ id de bâtiment: { ingrédient (« a|b » au choix): nombre } } : ce qu'il faudrait ajouter à l'inventaire pour
    servir les productions et les réceptions qui ne le sont pas. Ce qui est libre dans le réseau est compté une seule
    fois, dans l'ordre des déclarations."""
    reseau_de = {ville: r["reseau"] for r in resultat["inventaire"] for ville in r["villes"]}
    libres = {r["reseau"]: {item: compte["libre"] for item, compte in r["items"].items()} for r in resultat["inventaire"]}
    types = {b.id: b for b in etat.batiments}
    manquants: dict[int, dict[str, int]] = {}

    def demander(batiment_id: int, besoins: dict[str, int]):
        reste = libres[reseau_de[types[batiment_id].ville_id]]
        for ingredient, nombre in besoins.items():
            for item in cat.alternatives(ingredient):
                pris = min(nombre, reste.get(item, 0))
                reste[item] = reste.get(item, 0) - pris
                nombre -= pris
            if nombre > 0:
                lignes = manquants.setdefault(batiment_id, {})
                lignes[ingredient] = lignes.get(ingredient, 0) + nombre

    for p in sorted(etat.productions, key=lambda p: p.id):
        detail = resultat["productions"].get(p.id)
        if detail and detail["produits"] < detail["quantite"]:
            reste = detail["quantite"] - detail["produits"]
            demander(p.batiment_id, {i: n * reste for i, n in cat.entrees(types[p.batiment_id].type, p.item).items()})
    for r in sorted(etat.receptions, key=lambda r: r.id):
        detail = resultat["receptions"].get(r.id)
        if detail and detail["statut"] in NON_SERVIES:
            demander(r.receveur_id, {r.item: 1})
    return manquants

def _cle_anomalie(anomalie: dict) -> tuple:
    return (anomalie["code"], anomalie.get("batiment_id"), anomalie.get("production_id"), anomalie.get("reception_id"),
            anomalie.get("connexion_id"), anomalie.get("cession_id"))

def nouvelles_anomalies(avant: dict, apres: dict) -> list[dict]:
    """Anomalies de `apres` absentes de `avant` (deux résultats de `calculer`) : une modification qui en crée est refusée."""
    connues = {_cle_anomalie(a) for a in avant["anomalies"]}
    return [a for a in apres["anomalies"] if _cle_anomalie(a) not in connues]

NON_SERVIES = ("partielle", "suspendue", "manque", "sans_liaison")

def manques(avant: dict, apres: dict) -> list[dict]:
    """Productions, réceptions et cessions servies (ou nouvelles) avant une modification et qui ne le sont plus après :
    la déclaration refuse d'en arriver là (l'inventaire n'est jamais négatif). Chacune : { genre, id, statut }."""
    pertes = []
    for genre in ("productions", "receptions", "cessions"):
        for ident, etat_apres in apres[genre].items():
            etat_avant = avant[genre].get(ident)
            if etat_apres["statut"] in NON_SERVIES and (etat_avant is None or etat_avant["statut"] not in NON_SERVIES
                                                         or _moins(etat_avant, etat_apres)):
                pertes.append({"genre": genre, "id": ident, "statut": etat_apres["statut"]})
    return pertes

def _moins(avant: dict, apres: dict) -> bool:
    # Une production ou une cession déjà partielle qui perd encore des items
    cle = "produits" if "produits" in avant else "servies" if "servies" in avant else None
    return cle is not None and apres.get(cle, 0) < avant.get(cle, 0)
