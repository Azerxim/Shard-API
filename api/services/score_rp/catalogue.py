"""
Catalogue du score RP : les règles de docs/SCORE_RP.md (Shard-2) sous forme de données.

Seule source de vérité des règles : le calcul (score_rp/calcul.py), l'API et le site (GET /api/score-rp/catalogue,
formulaires et Codex) le lisent ; rien n'est recopié ailleurs. Tenir ce fichier et SCORE_RP.md identiques.

Ce fichier donne les valeurs de base. Les administrateurs les ajustent depuis le site (page « Bâtiments du score RP »,
score_rp/admin.py) : bâtiments ajoutés, modifiés ou retirés (table scorecataloguebatiments) et taux (table
scorereglages). Ces réglages sont relus avant chaque requête et appliqués ici (appliquer_reglages) : BATIMENTS et les
taux ci-dessous sont alors remplacés d'un coup, le code de base restant dans BATIMENTS_BASE et REGLAGES_BASE.

Système de production (docs/PLAN_PRODUCTION.md) : les bâtiments ne sont pas reliés entre eux. Ils produisent dans
l'inventaire de leur réseau de villes reliées et y puisent ; l'inventaire n'est jamais négatif.

Catégories de bâtiments :
- source : produit toute seule ses items bruts (3, ou 2 pour un pâturage mixte) dans l'inventaire ;
- civil, militaire, religieux : rapportent des UC, UM ou UR, et reçoivent des items finis ou complexes
  (EMPLACEMENTS_PAR_BATIMENT au plus) ;
- bonus : produit la quantité déclarée de son item (PRODUCTION_MAX au plus), en prenant dans l'inventaire 1 item brut
  par item fini (« accepte »), ou les items finis de sa recette par item complexe (« recette ») ;
- special : effet particulier ; quelques-uns produisent 1 item fini sans source ;
- monument : une fois par civilisation, beaucoup de points ;
- connexion : le port (les routes et liaisons maritimes sont des connexions, voir CONNEXIONS).
"""

# ===== Constantes =====

POINTS_PAR_ITEM = 1                 # item fini reçu par un bâtiment du type renforcé
POINTS_PAR_ITEM_COMPLEXE = 2        # item complexe (recette d'items finis)
POINTS_PAR_ITEM_SANS_SOURCE = 2     # item des spéciaux sans source (savoir, soins, administration, entraînement)
PART_ITEM_OCCUPE = 0.5              # part de la valeur d'un item produit par un bâtiment occupé, ou acheté par une liaison occupée
PART_OCCUPEE = 0.5                  # part des points qu'un bâtiment occupé rapporte encore à son propriétaire
PART_PARTAGEE_OCCUPEE = 0.5         # part des points partagés à travers une connexion occupée
PLACES_PAR_SOURCE = 3               # items bruts d'une source
PLACES_PATURAGE_MIXTE = 2           # items bruts d'un pâturage de plusieurs espèces
PRODUCTION_MAX = 4                  # items qu'un bâtiment à bonus produit au plus
EMPLACEMENTS_PAR_BATIMENT = 2       # items (finis ou complexes) reçus par un bâtiment civil, militaire ou religieux
ITEMS_PAR_PRODUCTEUR_SANS_SOURCE = 1
ANIMAUX_MIN = 4                     # une espèce d'un pâturage compte à partir de 4 animaux
PLAFOND_SOLDATS = 0.75              # UM au plus 75 % des UC (villes reliées additionnées)
DISTANCE_SANS_CARTOGRAPHE = 500     # blocs ; au-delà, un cartographe dans l'une des deux villes
LIAISONS_PAR_PHARE = 2              # liaisons maritimes en plus pour un port qui a son phare
LONGUEUR_MAX = 100000               # blocs, garde-fou de saisie
ALERTE_JOURS_RP = 3                 # connexion coupée ou occupée : ce qui passait par elle compte encore, en alerte
ALERTE_ENTREPOT_JOURS_RP = 7        # même délai avec un entrepôt dans la ville qui reçoit ; ensuite : suspendu
MONUMENT_POINTS_MAX = 60            # total UC + UM + UR d'un monument proposé par un joueur (comme les monuments de base)
PREFIXE_MONUMENT = "monument_"      # type d'un monument proposé et retenu : monument_<identifiant>

UNITES = ("UC", "UM", "UR")
LOGEMENTS = ("maison", "immeuble")  # ce que renforcent les items des logements

CATEGORIES = {
    "source": "Sources",
    "civil": "Civils",
    "militaire": "Militaires",
    "religieux": "Religieux",
    "bonus": "Bâtiments à bonus",
    "special": "Spéciaux",
    "monument": "Monuments",
    "connexion": "Connexions",
}

# ===== Items =====

ITEMS_BRUTS = {
    "ble": "Blé",
    "betail": "Bétail",
    "peaux": "Peaux",
    "laine": "Laine",
    "chevaux": "Chevaux",
    "bois": "Bois",
    "poisson": "Poisson",
    "minerai": "Minerai",
    "pierre": "Pierre",
    "cire": "Cire",
    "raisin": "Raisin",
    "herbes": "Herbes médicinales",
}

# Item fini : libellé, bâtiments qui le reçoivent (types), unité rapportée ; sans_source : item d'un spécial sans source
ITEMS_FINIS = {
    "pain": {"label": "Pain", "donne_a": LOGEMENTS, "unite": "UC"},
    "biere": {"label": "Bière", "donne_a": LOGEMENTS, "unite": "UC"},
    "viande": {"label": "Viande", "donne_a": LOGEMENTS, "unite": "UC"},
    "cuir": {"label": "Cuir", "donne_a": LOGEMENTS, "unite": "UC"},
    "etoffe": {"label": "Étoffe", "donne_a": LOGEMENTS, "unite": "UC"},
    "meubles": {"label": "Meubles", "donne_a": LOGEMENTS, "unite": "UC"},
    "salaisons": {"label": "Salaisons", "donne_a": LOGEMENTS, "unite": "UC"},
    "armes": {"label": "Armes", "donne_a": ("caserne",), "unite": "UM"},
    "montures": {"label": "Montures", "donne_a": ("caserne",), "unite": "UM"},
    "arcs": {"label": "Arcs", "donne_a": ("tour",), "unite": "UM"},
    "pierre_taillee": {"label": "Pierre taillée", "donne_a": ("forteresse",), "unite": "UM"},
    "cierges": {"label": "Cierges", "donne_a": ("chapelle",), "unite": "UR"},
    "vin": {"label": "Vin", "donne_a": ("monastere",), "unite": "UR"},
    "encens": {"label": "Encens", "donne_a": ("temple", "cathedrale"), "unite": "UR"},
    # Items sans source
    "savoir": {"label": "Savoir", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "soins": {"label": "Soins", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "administration": {"label": "Administration", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "entrainement": {"label": "Entraînement", "donne_a": ("caserne",), "unite": "UM", "sans_source": True},
}

# Item complexe : libellé, recette (items finis pris dans l'inventaire pour en produire un), bâtiments qui le
# reçoivent, unité rapportée. Produit par un bâtiment à bonus dont « item » le nomme. Le contenu viendra du document
# d'équilibrage ou de la page admin (lot 7) : la table est vide pour l'instant.
#   "festin": {"label": "Festin", "recette": {"pain": 1, "viande": 1}, "donne_a": LOGEMENTS, "unite": "UC"}
ITEMS_COMPLEXES: dict[str, dict] = {}
ITEMS_COMPLEXES_BASE = dict(ITEMS_COMPLEXES)

# Espèces d'un pâturage et items bruts qu'elles produisent
ESPECES = {
    "moutons": {"label": "Moutons", "items": ("laine",)},
    "vaches": {"label": "Vaches", "items": ("betail", "peaux")},
    "cochons": {"label": "Cochons", "items": ("betail",)},
    "poules": {"label": "Poules", "items": ("betail",)},
    "chevaux": {"label": "Chevaux", "items": ("chevaux",)},
}

# ===== Bâtiments =====
# Clés d'un type :
#   label, categorie, points {UC, UM, UR} (base), limite ("ville", "civilisation" ou "port" : un par port de la ville),
#   produit (source : items bruts ; pâturage : selon ses espèces), accepte (bonus : items bruts pris, un par item fini),
#   item (bonus : item fini ou complexe produit ; spécial sans source : item fini), champs (religion, animaux),
#   effet (texte des effets sans calcul), places (source : items propres, sinon PLACES_PAR_SOURCE),
#   production_max (bonus : propre, sinon PRODUCTION_MAX). Un bâtiment à bonus qui produit un item complexe n'a pas
#   d'« accepte » : il prend la recette de l'item.

BATIMENTS = {
    # --- Sources ---
    "champ": {"label": "Champ", "categorie": "source", "produit": ("ble",)},
    "paturage": {"label": "Pâturage", "categorie": "source", "produit": (), "champs": ("animaux",)},
    "foret": {"label": "Forêt exploitée", "categorie": "source", "produit": ("bois",)},
    "pecherie": {"label": "Pêcherie", "categorie": "source", "produit": ("poisson",)},
    "mine": {"label": "Mine", "categorie": "source", "produit": ("minerai",)},
    "carriere": {"label": "Carrière", "categorie": "source", "produit": ("pierre",)},
    "rucher": {"label": "Rucher", "categorie": "source", "produit": ("cire",)},
    "vignoble": {"label": "Vignoble", "categorie": "source", "produit": ("raisin",)},
    "jardin_herbes": {"label": "Jardin d'herbes", "categorie": "source", "produit": ("herbes",)},

    # --- Civils ---
    # Logements : le joueur choisit maison ou immeuble (les lits ne se comptent pas)
    "maison": {"label": "Maison", "categorie": "civil", "points": {"UC": 5}},
    "immeuble": {"label": "Immeuble", "categorie": "civil", "points": {"UC": 10}},

    # --- Militaires ---
    "caserne": {"label": "Caserne", "categorie": "militaire", "points": {"UM": 5}},
    "tour": {"label": "Tour", "categorie": "militaire", "points": {"UM": 7}},
    "forteresse": {"label": "Forteresse", "categorie": "militaire", "points": {"UM": 20}, "limite": "ville"},

    # --- Religieux ---
    "cimetiere": {"label": "Cimetière", "categorie": "religieux", "points": {"UR": 1}, "champs": ("religion",)},
    "chapelle": {"label": "Chapelle, sanctuaire", "categorie": "religieux", "points": {"UR": 2}, "champs": ("religion",)},
    "monastere": {"label": "Monastère", "categorie": "religieux", "points": {"UR": 4, "UC": 2}, "champs": ("religion",)},
    "temple": {"label": "Temple", "categorie": "religieux", "points": {"UR": 7}, "champs": ("religion",)},
    "cathedrale": {"label": "Cathédrale", "categorie": "religieux", "points": {"UR": 15}, "limite": "ville", "champs": ("religion",)},

    # --- Bâtiments à bonus ---
    "boulangerie": {"label": "Boulangerie", "categorie": "bonus", "accepte": ("ble",), "item": "pain"},
    "taverne": {"label": "Taverne", "categorie": "bonus", "accepte": ("ble",), "item": "biere"},
    "boucherie": {"label": "Boucherie", "categorie": "bonus", "accepte": ("betail",), "item": "viande"},
    "tannerie": {"label": "Tannerie", "categorie": "bonus", "accepte": ("peaux",), "item": "cuir"},
    "tisserand": {"label": "Atelier de tisserand", "categorie": "bonus", "accepte": ("laine",), "item": "etoffe"},
    "menuiserie": {"label": "Menuiserie", "categorie": "bonus", "accepte": ("bois",), "item": "meubles"},
    "poissonnerie": {"label": "Poissonnerie", "categorie": "bonus", "accepte": ("poisson",), "item": "salaisons"},
    "forge": {"label": "Forge", "categorie": "bonus", "accepte": ("minerai",), "item": "armes"},
    "ecurie": {"label": "Écurie", "categorie": "bonus", "accepte": ("chevaux",), "item": "montures"},
    "archerie": {"label": "Archerie", "categorie": "bonus", "accepte": ("bois",), "item": "arcs"},
    "tailleur_pierre": {"label": "Atelier de tailleur de pierre", "categorie": "bonus", "accepte": ("pierre",), "item": "pierre_taillee"},
    "ciergerie": {"label": "Ciergerie", "categorie": "bonus", "accepte": ("cire",), "item": "cierges"},
    "pressoir": {"label": "Pressoir", "categorie": "bonus", "accepte": ("raisin",), "item": "vin"},
    "atelier_encens": {"label": "Atelier d'encens", "categorie": "bonus", "accepte": ("herbes",), "item": "encens"},

    # --- Spéciaux : économie ---
    "marche": {"label": "Marché", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
    "entrepot": {"label": "Entrepôt, grenier", "categorie": "special",
                 "effet": f"Connexion coupée : ce qui passait par elle reste en alerte {ALERTE_ENTREPOT_JOURS_RP} jours RP au lieu de {ALERTE_JOURS_RP}, dans la ville qui le reçoit."},
    "hotel_monnaies": {"label": "Hôtel des monnaies", "categorie": "special", "effet": "Nécessaire pour imprimer sa propre monnaie."},
    "relais": {"label": "Relais, caravansérail", "categorie": "special", "effet": "La distance d'une route repart de zéro au relais."},
    # --- Spéciaux : administration ---
    "hotel_de_ville": {"label": "Hôtel de ville", "categorie": "special", "limite": "ville", "item": "administration",
                       "effet": "Permet de faire de la ville la capitale."},
    "maison_conseil": {"label": "Maison du conseil", "categorie": "special", "limite": "ville",
                       "effet": "Permet de faire de la ville la capitale, sans point bonus. Pour remplacer une capitale perdue."},
    "tribunal": {"label": "Tribunal, prison", "categorie": "special", "limite": "ville", "effet": "Bâtiment RP, sans effet sur le score."},
    "ambassade": {"label": "Ambassade", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
    "cartographe": {"label": "Cartographe", "categorie": "special",
                    "effet": f"Permet une connexion de plus de {DISTANCE_SANS_CARTOGRAPHE} blocs."},
    # --- Spéciaux : santé et savoir ---
    "bibliotheque": {"label": "Bibliothèque, école", "categorie": "special", "limite": "ville", "item": "savoir"},
    "hopital": {"label": "Hôpital, hospice", "categorie": "special", "limite": "ville", "item": "soins",
                "effet": "Moins de pertes lors d'une révolte."},
    # --- Spéciaux : défense ---
    "remparts": {"label": "Remparts", "categorie": "special",
                 "effet": "Les bâtiments à l'intérieur ne peuvent pas être occupés tant qu'ils tiennent."},
    "phare": {"label": "Phare", "categorie": "special", "limite": "port",
              "effet": "Demande un port. Le port peut se connecter à 2 ports de plus."},
    "arene": {"label": "Arène, lices", "categorie": "special", "limite": "ville", "item": "entrainement", "effet": "Tournois RP."},

    # --- Monuments (une fois par civilisation) ---
    "palais": {"label": "Palais, château", "categorie": "monument", "points": {"UC": 35, "UM": 25}, "limite": "civilisation"},
    "grande_forteresse": {"label": "Grande forteresse", "categorie": "monument", "points": {"UM": 60}, "limite": "civilisation"},
    "grande_bibliotheque": {"label": "Grande bibliothèque", "categorie": "monument", "points": {"UC": 60}, "limite": "civilisation"},

    # --- Connexions ---
    "port": {"label": "Port", "categorie": "connexion",
             "effet": "Permet le commerce maritime et la connexion avec un autre port."},
}

# Valeurs du code, avant les réglages des administrateurs
BATIMENTS_BASE = dict(BATIMENTS)

# Taux modifiables par les administrateurs : nom de la constante, libellé, bornes
TAUX_MAX = 10                       # items d'une source, production d'un bâtiment à bonus, points : garde-fou de saisie
JOURS_RP_MAX = 60                   # délais d'alerte : garde-fou de saisie
REGLAGES = {
    "places_par_source": {"constante": "PLACES_PAR_SOURCE", "label": "Items d'une source", "min": 1, "max": TAUX_MAX,
                          "aide": "Items bruts qu'une source produit dans l'inventaire."},
    "places_paturage_mixte": {"constante": "PLACES_PATURAGE_MIXTE", "label": "Items d'un pâturage de plusieurs espèces", "min": 1, "max": TAUX_MAX,
                              "aide": "Un pâturage d'une seule espèce produit autant qu'une source."},
    "production_max": {"constante": "PRODUCTION_MAX", "label": "Production d'un bâtiment à bonus", "min": 1, "max": TAUX_MAX,
                       "aide": "Items qu'un bâtiment à bonus produit au plus (un item brut pris par item fini)."},
    "emplacements_par_batiment": {"constante": "EMPLACEMENTS_PAR_BATIMENT", "label": "Emplacements d'un bâtiment", "min": 1, "max": TAUX_MAX,
                                  "aide": "Items finis ou complexes qu'un bâtiment civil, militaire ou religieux reçoit au plus."},
    "points_par_item": {"constante": "POINTS_PAR_ITEM", "label": "Points d'un item fini", "min": 0, "max": TAUX_MAX,
                        "aide": "UC, UM ou UR qu'un item fini rapporte au bâtiment qui le reçoit."},
    "points_par_item_complexe": {"constante": "POINTS_PAR_ITEM_COMPLEXE", "label": "Points d'un item complexe", "min": 0, "max": TAUX_MAX,
                                 "aide": "UC, UM ou UR qu'un item complexe rapporte au bâtiment qui le reçoit."},
    "points_par_item_sans_source": {"constante": "POINTS_PAR_ITEM_SANS_SOURCE", "label": "Points d'un item sans source", "min": 0, "max": TAUX_MAX,
                                    "aide": "Savoir, soins, administration, entraînement."},
    "alerte_jours_rp": {"constante": "ALERTE_JOURS_RP", "label": "Alerte après une coupure (jours RP)", "min": 0, "max": JOURS_RP_MAX,
                        "aide": "Ce qui passait par une connexion coupée ou occupée compte encore pendant ce délai, puis est suspendu."},
    "alerte_entrepot_jours_rp": {"constante": "ALERTE_ENTREPOT_JOURS_RP", "label": "Alerte avec un entrepôt (jours RP)", "min": 0, "max": JOURS_RP_MAX,
                                 "aide": "Même délai quand la ville qui reçoit a un entrepôt."},
}
REGLAGES_BASE = {cle: globals()[info["constante"]] for cle, info in REGLAGES.items()}

# Types que le code nomme (calcul, connexions, occupations, capitale, pâturage) ou que des items finis renforcent :
# modifiables, mais pas supprimables
TYPES_REQUIS = {"paturage", "port", "phare", "entrepot", "cartographe", "relais", "remparts", "hotel_de_ville", "maison_conseil"}

# Routes et liaisons maritimes (table scoreconnexions)
CONNEXIONS = {
    "route": {"label": "Route", "effet": f"Connecte deux villes ; {DISTANCE_SANS_CARTOGRAPHE} blocs sans cartographe."},
    "maritime": {"label": "Liaison maritime", "effet": "Relie deux ports ; un bateau par sens."},
}
ETATS_CONNEXION = ("proposee", "ouverte", "coupee", "occupee")


# ===== Fonctions =====

def batiment(type_: str) -> dict | None:
    return BATIMENTS.get(type_)

def points_base(type_: str) -> dict:
    return dict((BATIMENTS.get(type_) or {}).get("points") or {})

def especes_valides(animaux: dict | None) -> list[str]:
    # Espèces connues d'au moins ANIMAUX_MIN animaux
    return [espece for espece, nombre in (animaux or {}).items() if espece in ESPECES and (nombre or 0) >= ANIMAUX_MIN]

def items_bruts_produits(type_: str, animaux: dict | None = None) -> tuple[str, ...]:
    if type_ == "paturage":
        items = []
        for espece in especes_valides(animaux):
            items += [item for item in ESPECES[espece]["items"] if item not in items]
        return tuple(items)
    return tuple((BATIMENTS.get(type_) or {}).get("produit") or ())

def places_source(type_: str, animaux: dict | None = None) -> int:
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") != "source":
        return 0
    places = info.get("places") or PLACES_PAR_SOURCE
    if type_ == "paturage":
        especes = especes_valides(animaux)
        if not especes:
            return 0
        return places if len(especes) == 1 else min(places, PLACES_PATURAGE_MIXTE)
    return places

def production_max(type_: str) -> int:
    """Items qu'un bâtiment à bonus produit au plus : sa limite propre, sinon le taux général. « sources_max » est
    l'ancien nom de la limite propre (page admin avant le système de production)."""
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") != "bonus":
        return 0
    return info.get("production_max") or info.get("sources_max") or PRODUCTION_MAX

def item_fini(type_: str) -> str | None:
    # Item produit par un bâtiment à bonus ou un spécial sans source (fini ou complexe)
    return (BATIMENTS.get(type_) or {}).get("item")

def item(cle: str) -> dict | None:
    """Item fini ou complexe (libellé, donne_a, unite ; recette pour un complexe)."""
    return ITEMS_FINIS.get(cle) or ITEMS_COMPLEXES.get(cle)

def est_complexe(cle: str | None) -> bool:
    return cle in ITEMS_COMPLEXES

def entrees(type_: str) -> dict[str, int]:
    """Ce qu'un bâtiment à bonus prend dans l'inventaire pour produire un item : { item: nombre }. Item fini : 1 item
    brut, le premier qu'il accepte (le choix entre plusieurs viendra avec la déclaration, lot 4) ; item complexe : sa
    recette."""
    info = BATIMENTS.get(type_) or {}
    produit = info.get("item")
    if info.get("categorie") != "bonus" or not produit:
        return {}
    if est_complexe(produit):
        return dict(ITEMS_COMPLEXES[produit].get("recette") or {})
    accepte = info.get("accepte") or ()
    return {accepte[0]: 1} if accepte else {}

def valeur_item(cle: str) -> int:
    """Points qu'un item rapporte au bâtiment qui le reçoit (avant les occupations)."""
    if est_complexe(cle):
        return POINTS_PAR_ITEM_COMPLEXE
    if (ITEMS_FINIS.get(cle) or {}).get("sans_source"):
        return POINTS_PAR_ITEM_SANS_SOURCE
    return POINTS_PAR_ITEM

def produit_sans_source(type_: str) -> bool:
    # Spéciaux qui donnent un item fini sans source (bibliothèque, hôpital, hôtel de ville, arène)
    info = BATIMENTS.get(type_) or {}
    return info.get("categorie") == "special" and bool(info.get("item"))

def est_producteur(type_: str) -> bool:
    return (BATIMENTS.get(type_) or {}).get("categorie") == "bonus" or produit_sans_source(type_)

def renforce(type_: str) -> tuple[str, ...]:
    info = item(item_fini(type_) or "")
    return info["donne_a"] if info else ()

def receveurs() -> set[str]:
    # Types qui peuvent recevoir des items finis ou complexes
    return {cible for info in (*ITEMS_FINIS.values(), *ITEMS_COMPLEXES.values()) for cible in info["donne_a"]}

def lire_points(texte) -> dict:
    """Points d'un monument proposé, rangés en JSON dans la table : { "UC": 30 }."""
    import json
    try:
        valeur = json.loads(texte or "{}") if isinstance(texte, str) else dict(texte or {})
    except (TypeError, ValueError):
        return {}
    return valeur if isinstance(valeur, dict) else {}

def types_requis() -> set[str]:
    """Types que le code ou les items finis nomment : ils ne se suppriment pas."""
    return TYPES_REQUIS | receveurs() | {"maison", "immeuble"}

def lire_item_complexe(definition) -> dict | None:
    """Définition d'un item complexe rangée en JSON (scorecatalogueitems), ou None si elle est incomplète."""
    if not isinstance(definition, dict) or not definition.get("label") or definition.get("unite") not in UNITES:
        return None
    recette = definition.get("recette")
    if not isinstance(recette, dict) or not recette:
        return None
    return {"label": definition["label"], "recette": {k: int(v) for k, v in recette.items()},
            "donne_a": tuple(definition.get("donne_a") or ()), "unite": definition["unite"]}

def appliquer_reglages(lignes, reglages, items=()) -> None:
    """Bâtiments ajoutés, modifiés ou retirés (lignes de scorecataloguebatiments : type, definition JSON, supprime),
    taux (scorereglages : cle, valeur) et items complexes (scorecatalogueitems : item, definition JSON) appliqués aux
    valeurs de base. Les monuments retenus sont ajoutés ensuite (enregistrer_monuments). Un nouveau dictionnaire
    remplace l'ancien d'un coup, comme pour les monuments."""
    import json
    global BATIMENTS, ITEMS_COMPLEXES
    complexes = dict(ITEMS_COMPLEXES_BASE)
    for ligne in items:
        try:
            definition = lire_item_complexe(json.loads(ligne.definition or "{}"))
        except (TypeError, ValueError):
            definition = None
        if definition:
            complexes[ligne.item] = definition
    ITEMS_COMPLEXES = complexes
    batiments = dict(BATIMENTS_BASE)
    for ligne in lignes:
        if ligne.supprime:
            batiments.pop(ligne.type, None)
            continue
        try:
            definition = json.loads(ligne.definition or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(definition, dict) and definition.get("label") and definition.get("categorie") in CATEGORIES:
            batiments[ligne.type] = {cle: tuple(v) if isinstance(v, list) else v for cle, v in definition.items()}
    valeurs = dict(REGLAGES_BASE)
    for reglage in reglages:
        if reglage.cle in REGLAGES:
            valeurs[reglage.cle] = reglage.valeur
    for cle, valeur in valeurs.items():
        globals()[REGLAGES[cle]["constante"]] = valeur
    monuments = {cle: info for cle, info in BATIMENTS.items() if cle.startswith(PREFIXE_MONUMENT)}
    BATIMENTS = {**batiments, **monuments}

def enregistrer_monuments(monuments) -> None:
    """Monuments proposés par les joueurs et retenus par les modérateurs RP (table scoremonuments) : ils s'ajoutent à
    BATIMENTS pour tout le monde, sous le type monument_<id>. Appelé avant chaque lecture du catalogue ou calcul
    (score_rp/monuments.rafraichir) ; les anciens sont d'abord retirés (un monument retiré disparaît de la liste)."""
    # Un nouveau dictionnaire remplace l'ancien d'un coup : une requête qui parcourt BATIMENTS en même temps garde le sien
    global BATIMENTS
    proposes = {}
    for m in monuments:
        points = {u: int(v) for u, v in lire_points(m.points).items() if u in UNITES and int(v or 0) > 0}
        proposes[f"{PREFIXE_MONUMENT}{m.id}"] = {"label": m.title, "categorie": "monument", "points": points,
                                                  "limite": "civilisation", "effet": m.description or None, "propose": True}
    actuels = {cle: info for cle, info in BATIMENTS.items() if cle.startswith(PREFIXE_MONUMENT)}
    if proposes != actuels:
        BATIMENTS = {**{cle: info for cle, info in BATIMENTS.items() if not cle.startswith(PREFIXE_MONUMENT)}, **proposes}

def catalogue_public() -> dict:
    """Le catalogue tel que le site le lit (GET /api/score-rp/catalogue)."""
    batiments = []
    for cle, info in BATIMENTS.items():
        produit = info.get("item")
        batiments.append({
            "type": cle,
            "label": info["label"],
            "categorie": info["categorie"],
            "points": points_base(cle),
            "limite": info.get("limite"),
            "produit": list(info.get("produit") or ()),
            "accepte": list(info.get("accepte") or ()),
            "item": produit,
            "renforce": list(renforce(cle)),
            "entrees": entrees(cle),
            "sans_source": produit_sans_source(cle),
            "champs": list(info.get("champs") or ()),
            "effet": info.get("effet"),
            "propose": bool(info.get("propose")),
            "places": (info.get("places") or PLACES_PAR_SOURCE) if info["categorie"] == "source" else None,  # pâturage : une espèce
            "production_max": production_max(cle) or None,
        })
    return {
        "categories": CATEGORIES,
        "batiments": batiments,
        "items_bruts": [{"item": cle, "label": label} for cle, label in ITEMS_BRUTS.items()],
        "items_finis": [{"item": cle, "label": info["label"], "donne_a": list(info["donne_a"]), "unite": info["unite"],
                         "sans_source": bool(info.get("sans_source")), "points": valeur_item(cle)}
                        for cle, info in ITEMS_FINIS.items()],
        "items_complexes": [{"item": cle, "label": info["label"], "recette": dict(info.get("recette") or {}),
                             "donne_a": list(info["donne_a"]), "unite": info["unite"], "points": valeur_item(cle)}
                            for cle, info in ITEMS_COMPLEXES.items()],
        "especes": [{"espece": cle, "label": info["label"], "items": list(info["items"])} for cle, info in ESPECES.items()],
        "connexions": [{"type": cle, **info} for cle, info in CONNEXIONS.items()],
        "constantes": {
            "points_par_item": POINTS_PAR_ITEM,
            "points_par_item_complexe": POINTS_PAR_ITEM_COMPLEXE,
            "points_par_item_sans_source": POINTS_PAR_ITEM_SANS_SOURCE,
            "part_item_occupe": PART_ITEM_OCCUPE,
            "part_occupee": PART_OCCUPEE,
            "places_par_source": PLACES_PAR_SOURCE,
            "places_paturage_mixte": PLACES_PATURAGE_MIXTE,
            "production_max": PRODUCTION_MAX,
            "emplacements_par_batiment": EMPLACEMENTS_PAR_BATIMENT,
            "alerte_jours_rp": ALERTE_JOURS_RP,
            "alerte_entrepot_jours_rp": ALERTE_ENTREPOT_JOURS_RP,
            "animaux_min": ANIMAUX_MIN,
            "plafond_soldats": PLAFOND_SOLDATS,
            "distance_sans_cartographe": DISTANCE_SANS_CARTOGRAPHE,
            "liaisons_par_phare": LIAISONS_PAR_PHARE,
        },
    }
