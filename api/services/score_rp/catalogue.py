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

Équilibrage (document « Minecraft tempérance », 2026-12-22) : sources de 6 items d'un type choisi, ateliers à
recettes (2 items bruts pour 1 item fini ; un ingrédient de plus pour un item complexe), un habitant (1 UC) pris par
chaque source et chaque atelier.

Catégories de bâtiments :
- source : produit toute seule PLACES_PAR_SOURCE items bruts du type choisi parmi « produit » (pâturage : parmi ceux
  de ses espèces) ; prend COUT_CIVIL UC à la ville ;
- civil, militaire, religieux : rapportent des UC, UM ou UR, et reçoivent des items finis ou complexes (« emplacements »
  au plus, sinon EMPLACEMENTS_PAR_BATIMENT) ;
- bonus (atelier) : produit les quantités déclarées de ses recettes (PRODUCTION_MAX items en tout), en prenant leurs
  ingrédients dans l'inventaire ; prend COUT_CIVIL UC à la ville. Un ingrédient « a|b » se prend parmi a ou b ;
- special : effet particulier ; quelques-uns produisent 1 item fini sans source ;
- monument : une fois par civilisation, beaucoup de points ;
- connexion : le port (les routes et liaisons maritimes sont des connexions, voir CONNEXIONS).
"""

# ===== Constantes =====

POINTS_PAR_ITEM = 1                 # item fini reçu par un bâtiment du type renforcé
POINTS_PAR_ITEM_COMPLEXE = 2        # item complexe (recette à un ingrédient de plus)
POINTS_PAR_ITEM_SANS_SOURCE = 2     # item des spéciaux sans source (savoir, soins, administration, entraînement)
PART_ITEM_OCCUPE = 0.5              # part de la valeur d'un item produit par un bâtiment occupé, ou acheté par une liaison occupée
PART_OCCUPEE = 0.5                  # part des points qu'un bâtiment occupé rapporte encore à son propriétaire
PART_PARTAGEE_OCCUPEE = 0.5         # part des points partagés à travers une connexion occupée
PLACES_PAR_SOURCE = 6               # items bruts d'une source (du type choisi)
PRODUCTION_MAX = 4                  # items qu'un atelier produit au plus, toutes recettes confondues
EMPLACEMENTS_PAR_BATIMENT = 2       # items reçus par un bâtiment civil, militaire ou religieux sans « emplacements » propres
COUT_CIVIL = 1                      # UC (habitants) prises à la ville par chaque source et chaque atelier
ITEMS_PAR_PRODUCTEUR_SANS_SOURCE = 1
ANIMAUX_MIN = 4                     # une espèce d'un pâturage compte à partir de 4 animaux
PLAFOND_SOLDATS = 1.0               # UM au plus 100 % des UC totales, travailleurs compris (villes reliées additionnées)
LIAISONS_PAR_PHARE = 2              # liaisons maritimes en plus pour un port qui a son phare
LONGUEUR_MAX = 100000               # blocs, garde-fou de saisie
ALERTE_JOURS_RP = 3                 # connexion coupée ou occupée : ce qui passait par elle compte encore, en alerte
ALERTE_ENTREPOT_JOURS_RP = 7        # même délai avec un entrepôt dans la ville qui reçoit ; ensuite : suspendu
MONUMENT_POINTS_MAX = 60            # total UC + UM + UR d'un monument proposé par un joueur (comme les monuments de base)
PREFIXE_MONUMENT = "monument_"      # type d'un monument proposé et retenu : monument_<identifiant>

UNITES = ("UC", "UM", "UR")
LOGEMENTS = ("maison", "immeuble")  # ce que renforcent les items des logements
MILITAIRES = ("caserne", "forteresse")
RELIGIEUX = ("eglise", "cathedrale")
SEPARATEUR = "|"                    # ingrédient au choix : « coton|laine »

CATEGORIES = {
    "source": "Sources",
    "civil": "Civils",
    "militaire": "Militaires",
    "religieux": "Religieux",
    "bonus": "Ateliers",
    "special": "Spéciaux",
    "monument": "Monuments",
    "connexion": "Connexions",
}

# ===== Items =====

ITEMS_BRUTS = {
    # Champs
    "ble": "Blé",
    "carotte": "Carotte",
    "patate": "Pomme de terre",
    "raisin": "Raisin",
    "sucre": "Sucre",
    "citrouille": "Citrouille",
    "champignon": "Champignon",
    "coton": "Coton",
    # Pâturages
    "viande": "Viande",
    "laine": "Laine",
    "cuir": "Cuir",
    "oeuf": "Œuf",
    "lait": "Lait",
    # Pêcheries, forêts, ruchers, vergers
    "poisson": "Poisson",
    "bois": "Bois",
    "miel": "Miel",
    "cire": "Cire",
    "pomme": "Pomme",
    "cacao": "Cacao",
    # Mines et carrières
    "fer": "Fer",
    "charbon": "Charbon",
    "or": "Or",
    "pierre": "Pierre",
}

# Item fini (+POINTS_PAR_ITEM) : libellé, bâtiments qui le reçoivent (types), unité rapportée ; sans_source : item d'un
# spécial sans source (+POINTS_PAR_ITEM_SANS_SOURCE). La recette est celle de l'atelier qui le produit.
ITEMS_FINIS = {
    "pain": {"label": "Pain", "donne_a": LOGEMENTS, "unite": "UC"},
    "biere": {"label": "Bière", "donne_a": LOGEMENTS, "unite": "UC"},
    "habits": {"label": "Habits", "donne_a": LOGEMENTS, "unite": "UC"},
    "outils": {"label": "Outils", "donne_a": LOGEMENTS, "unite": "UC"},
    "roti": {"label": "Rôti", "donne_a": LOGEMENTS, "unite": "UC"},
    "soupe_poisson": {"label": "Soupe de poisson", "donne_a": LOGEMENTS, "unite": "UC"},
    "fromage": {"label": "Fromage", "donne_a": LOGEMENTS, "unite": "UC"},
    "armes": {"label": "Armes légères", "donne_a": MILITAIRES, "unite": "UM"},
    "arc": {"label": "Arc", "donne_a": MILITAIRES, "unite": "UM"},
    "chevaux": {"label": "Chevaux", "donne_a": MILITAIRES, "unite": "UM"},
    "bougie": {"label": "Bougie", "donne_a": RELIGIEUX, "unite": "UR"},
    # Items sans source
    "savoir": {"label": "Savoir", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "soins": {"label": "Soins", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "administration": {"label": "Administration", "donne_a": LOGEMENTS, "unite": "UC", "sans_source": True},
    "entrainement": {"label": "Entraînement", "donne_a": MILITAIRES, "unite": "UM", "sans_source": True},
}

# Item complexe (+POINTS_PAR_ITEM_COMPLEXE) : libellé, bâtiments qui le reçoivent, unité rapportée. Sa recette (un
# ingrédient de plus que l'item fini de base) est celle de l'atelier qui le produit. Les administrateurs en ajoutent
# depuis la page admin (table scorecatalogueitems).
ITEMS_COMPLEXES: dict[str, dict] = {
    "habits_luxe": {"label": "Habits de luxe", "donne_a": LOGEMENTS, "unite": "UC"},
    "outils_precis": {"label": "Outils précis", "donne_a": LOGEMENTS, "unite": "UC"},
    "patisserie": {"label": "Pâtisserie", "donne_a": LOGEMENTS, "unite": "UC"},
    "tarte": {"label": "Tarte", "donne_a": LOGEMENTS, "unite": "UC"},
    "bonbons": {"label": "Bonbons", "donne_a": LOGEMENTS, "unite": "UC"},
    "bijoux": {"label": "Bijoux", "donne_a": LOGEMENTS, "unite": "UC"},
    "saucisses": {"label": "Saucisses", "donne_a": LOGEMENTS, "unite": "UC"},
    "bouillabaisse": {"label": "Bouillabaisse", "donne_a": LOGEMENTS, "unite": "UC"},
    "armes_lourdes": {"label": "Armes lourdes", "donne_a": MILITAIRES, "unite": "UM"},
    "arbalete": {"label": "Arbalète", "donne_a": MILITAIRES, "unite": "UM"},
    "vin": {"label": "Vin", "donne_a": RELIGIEUX, "unite": "UR"},
}

# Items du code, avant ceux que les administrateurs ajoutent ou modifient (table scorecatalogueitems)
ITEMS_BRUTS_BASE = dict(ITEMS_BRUTS)
ITEMS_FINIS_BASE = dict(ITEMS_FINIS)
ITEMS_COMPLEXES_BASE = dict(ITEMS_COMPLEXES)
GENRES = ("brut", "fini", "complexe")

# Espèces d'un pâturage et items bruts qu'elles produisent (le pâturage choisit l'un d'eux)
ESPECES = {
    "moutons": {"label": "Moutons", "items": ("laine", "viande")},
    "vaches": {"label": "Vaches", "items": ("lait", "viande", "cuir")},
    "cochons": {"label": "Cochons", "items": ("viande",)},
    "poules": {"label": "Poules", "items": ("oeuf", "viande")},
}
ESPECES_BASE = dict(ESPECES)        # avant les réglages : la définition du pâturage peut porter « especes »

# ===== Bâtiments =====
# Clés d'un type :
#   label, categorie, points {UC, UM, UR} (base), limite ("ville", "civilisation" ou "port" : un par port de la ville),
#   produit (source : items bruts possibles, un seul choisi ; pâturage : selon ses espèces), places (source : items
#   propres, sinon PLACES_PAR_SOURCE), recettes (atelier : { item produit : { ingrédient : nombre } }, « a|b » pour un
#   ingrédient au choix), production_max (atelier : propre, sinon PRODUCTION_MAX), emplacements (civil, militaire,
#   religieux : items reçus, sinon EMPLACEMENTS_PAR_BATIMENT), item (spécial sans source : item fini), champs
#   (religion, animaux), effet (texte des effets sans calcul).

BATIMENTS = {
    # --- Sources (6 items du type choisi ; 1 habitant) ---
    "champ": {"label": "Champ", "categorie": "source",
              "produit": ("ble", "carotte", "patate", "raisin", "sucre", "citrouille", "champignon", "coton")},
    "paturage": {"label": "Pâturage", "categorie": "source", "produit": (), "champs": ("animaux",)},
    "pecherie": {"label": "Pêcherie", "categorie": "source", "produit": ("poisson",)},
    "mine": {"label": "Mine", "categorie": "source", "produit": ("fer", "charbon", "or", "pierre")},
    "foret": {"label": "Bûcheron, forêt exploitée", "categorie": "source", "produit": ("bois",)},
    "rucher": {"label": "Rucher", "categorie": "source", "produit": ("miel", "cire")},
    "verger": {"label": "Verger", "categorie": "source", "produit": ("pomme", "cacao")},
    "carriere": {"label": "Carrière", "categorie": "source", "produit": ("pierre",)},

    # --- Civils ---
    # Logements : le joueur choisit maison ou immeuble (les lits ne se comptent pas)
    "maison": {"label": "Maison", "categorie": "civil", "points": {"UC": 1}, "emplacements": 1},
    "immeuble": {"label": "Immeuble", "categorie": "civil", "points": {"UC": 3}, "emplacements": 2},

    # --- Militaires ---
    "caserne": {"label": "Caserne", "categorie": "militaire", "points": {"UM": 1}, "emplacements": 1},
    "forteresse": {"label": "Forteresse", "categorie": "militaire", "points": {"UM": 3}, "emplacements": 2},

    # --- Religieux ---
    "eglise": {"label": "Église, chapelle, temple", "categorie": "religieux", "points": {"UR": 1}, "emplacements": 1,
               "champs": ("religion",)},
    "cathedrale": {"label": "Cathédrale", "categorie": "religieux", "points": {"UR": 3}, "emplacements": 2,
                   "champs": ("religion",)},

    # --- Ateliers (2 items bruts pour 1 item fini, un ingrédient de plus pour un item complexe ; 1 habitant) ---
    "tisserand": {"label": "Tisserand", "categorie": "bonus", "recettes": {
        "habits": {"coton|laine": 2},
        "habits_luxe": {"coton|laine": 2, "cuir": 1}}},
    "forge": {"label": "Forge", "categorie": "bonus", "recettes": {
        "armes": {"fer": 2},
        "armes_lourdes": {"fer": 2, "charbon": 1},
        "outils": {"fer": 2},
        "outils_precis": {"fer": 2, "charbon": 1}}},
    "boulangerie": {"label": "Boulangerie", "categorie": "bonus", "recettes": {
        "pain": {"ble": 2},
        "patisserie": {"ble": 2, "pomme|cacao|miel": 1},
        "tarte": {"oeuf": 2, "citrouille": 1}}},
    "taverne": {"label": "Taverne", "categorie": "bonus", "recettes": {
        "biere": {"ble|pomme": 2},
        "vin": {"raisin": 2, "bois": 1}}},
    "confiserie": {"label": "Confiserie", "categorie": "bonus", "recettes": {
        "bonbons": {"miel|sucre": 2, "pomme|cacao": 1}}},
    "orfevrerie": {"label": "Orfèvrerie", "categorie": "bonus", "recettes": {
        "bijoux": {"or": 1, "outils_precis": 1}}},
    "ciergerie": {"label": "Ciergerie", "categorie": "bonus", "recettes": {
        "bougie": {"cire": 2}}},
    "archerie": {"label": "Archerie", "categorie": "bonus", "recettes": {
        "arc": {"bois": 2},
        "arbalete": {"bois": 2, "fer": 1}}},
    "ecurie": {"label": "Écurie", "categorie": "bonus", "recettes": {
        "chevaux": {"ble": 2}}},
    "boucherie": {"label": "Boucherie", "categorie": "bonus", "recettes": {
        "roti": {"viande": 2},
        "saucisses": {"viande": 2, "pain": 1}}},
    "poissonnerie": {"label": "Poissonnerie", "categorie": "bonus", "recettes": {
        "soupe_poisson": {"poisson": 2},
        "bouillabaisse": {"poisson": 2, "pain|patate": 1}}},
    "fromagerie": {"label": "Fromagerie", "categorie": "bonus", "recettes": {
        "fromage": {"lait": 2}}},

    # --- Spéciaux : économie ---
    "marche": {"label": "Marché", "categorie": "special", "effet": "Nécessaire pour tracer une zone commerciale. Sans effet sur le score."},
    "entrepot": {"label": "Entrepôt, grenier", "categorie": "special",
                 "effet": f"Connexion coupée : ce qui passait par elle reste en alerte {ALERTE_ENTREPOT_JOURS_RP} jours RP au lieu de {ALERTE_JOURS_RP}, dans la ville qui le reçoit."},
    "hotel_monnaies": {"label": "Banque, hôtel des monnaies", "categorie": "special", "effet": "Nécessaire pour frapper sa propre monnaie."},
    "relais": {"label": "Relais, caravansérail", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
    # --- Spéciaux : administration ---
    "hotel_de_ville": {"label": "Hôtel de ville", "categorie": "special", "limite": "ville", "item": "administration",
                       "effet": "Permet de faire de la ville la capitale."},
    "maison_conseil": {"label": "Maison du conseil", "categorie": "special", "limite": "ville",
                       "effet": "Permet de faire de la ville la capitale, sans point bonus. Pour remplacer une capitale perdue."},
    "tribunal": {"label": "Tribunal, prison", "categorie": "special", "limite": "ville", "effet": "Bâtiment RP, sans effet sur le score."},
    "ambassade": {"label": "Ambassade", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
    "cartographe": {"label": "Cartographe", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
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

# Ce que l'on compte dans certains bâtiments, au choix du joueur et sans effet sur le score (ScoreBatiments.nombre)
COMPTES = {
    "port": {"label": "Bateaux au port", "un": "bateau", "plusieurs": "bateaux"},
    "marche": {"label": "Commerces du marché", "un": "commerce", "plusieurs": "commerces"},
}
COMPTE_MAX = 999                    # garde-fou de saisie

# Valeurs du code, avant les réglages des administrateurs
BATIMENTS_BASE = dict(BATIMENTS)
# Désactivés par les administrateurs (scorecatalogueinactifs) : connus du calcul, plus proposés aux joueurs
BATIMENTS_INACTIFS: frozenset[str] = frozenset()
ITEMS_INACTIFS: frozenset[str] = frozenset()

# Taux modifiables par les administrateurs : nom de la constante, libellé, bornes
TAUX_MAX = 10                       # items d'une source, production d'un atelier, points : garde-fou de saisie
JOURS_RP_MAX = 60                   # délais d'alerte : garde-fou de saisie
REGLAGES = {
    "places_par_source": {"constante": "PLACES_PAR_SOURCE", "label": "Items d'une source", "min": 1, "max": TAUX_MAX,
                          "aide": "Items bruts, du type choisi, qu'une source produit dans l'inventaire."},
    "production_max": {"constante": "PRODUCTION_MAX", "label": "Production d'un atelier", "min": 1, "max": TAUX_MAX,
                       "aide": "Items qu'un atelier produit au plus, toutes recettes confondues."},
    "emplacements_par_batiment": {"constante": "EMPLACEMENTS_PAR_BATIMENT", "label": "Emplacements d'un bâtiment", "min": 1, "max": TAUX_MAX,
                                  "aide": "Items reçus par un bâtiment civil, militaire ou religieux qui n'a pas ses propres emplacements."},
    "cout_civil": {"constante": "COUT_CIVIL", "label": "Habitants d'une source ou d'un atelier", "min": 0, "max": TAUX_MAX,
                   "aide": "UC que chaque source et chaque atelier prend à sa ville (ses travailleurs)."},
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

# Types que le code nomme (calcul, connexions, occupations, capitale, pâturage) ou que des items renforcent :
# modifiables, mais pas supprimables
TYPES_REQUIS = {"paturage", "port", "phare", "entrepot", "remparts", "hotel_de_ville", "maison_conseil"}

# Routes et liaisons maritimes (table scoreconnexions)
CONNEXIONS = {
    "route": {"label": "Route", "effet": "Connecte deux villes, quelle que soit la distance."},
    "maritime": {"label": "Liaison maritime", "effet": "Relie deux ports ; un bateau par sens."},
}
ETATS_CONNEXION = ("proposee", "ouverte", "coupee", "occupee")


# ===== Fonctions =====

def batiment(type_: str) -> dict | None:
    return BATIMENTS.get(type_)

def points_base(type_: str) -> dict:
    return dict((BATIMENTS.get(type_) or {}).get("points") or {})

def cout_civil(type_: str) -> int:
    """UC que le bâtiment prend à sa ville : ses travailleurs (sources et ateliers)."""
    return COUT_CIVIL if (BATIMENTS.get(type_) or {}).get("categorie") in ("source", "bonus") else 0

def points_calcul(type_: str) -> dict:
    """Points de base du bâtiment dans le calcul : ceux du catalogue, moins les habitants qu'il emploie."""
    points = points_base(type_)
    cout = cout_civil(type_)
    if cout:
        points["UC"] = points.get("UC", 0) - cout
    return points

def alternatives(ingredient: str) -> tuple[str, ...]:
    """Items qu'un ingrédient accepte : « coton|laine » -> ("coton", "laine")."""
    return tuple(i for i in ingredient.split(SEPARATEUR) if i)

def label_ingredient(ingredient: str) -> str:
    labels = [ITEMS_BRUTS.get(i) or (item(i) or {}).get("label") or i for i in alternatives(ingredient)]
    return " ou ".join(labels)

def especes_valides(animaux: dict | None) -> list[str]:
    # Espèces connues d'au moins ANIMAUX_MIN animaux
    return [espece for espece, nombre in (animaux or {}).items() if espece in ESPECES and (nombre or 0) >= ANIMAUX_MIN]

def items_bruts_produits(type_: str, animaux: dict | None = None) -> tuple[str, ...]:
    """Items qu'une source peut produire (elle en choisit un) ; pâturage : ceux de ses espèces."""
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
    if type_ == "paturage" and not especes_valides(animaux):
        return 0
    return info.get("places") or PLACES_PAR_SOURCE

def production_max(type_: str) -> int:
    """Items qu'un atelier produit au plus, toutes recettes confondues : sa limite propre, sinon le taux général."""
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") != "bonus":
        return 0
    return info.get("production_max") or PRODUCTION_MAX

def emplacements(type_: str) -> int:
    """Items qu'un bâtiment civil, militaire ou religieux reçoit au plus."""
    info = BATIMENTS.get(type_) or {}
    return info.get("emplacements") or EMPLACEMENTS_PAR_BATIMENT

def recettes(type_: str) -> dict[str, dict[str, int]]:
    """Recettes d'un atelier : { item produit : { ingrédient : nombre } } (seulement les items connus)."""
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") != "bonus":
        return {}
    return {produit: dict(besoins) for produit, besoins in (info.get("recettes") or {}).items() if item(produit) and besoins}

def item_fini(type_: str) -> str | None:
    """Item d'un spécial sans source ; atelier : son premier item (les autres viennent de `recettes`)."""
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") == "bonus":
        return next(iter(recettes(type_)), None)
    return info.get("item")

def item(cle: str) -> dict | None:
    """Item fini ou complexe (libellé, donne_a, unite)."""
    return ITEMS_FINIS.get(cle) or ITEMS_COMPLEXES.get(cle)

def genre_item(cle: str) -> str | None:
    """Genre d'un item : brut, fini ou complexe (None s'il est inconnu)."""
    if cle in ITEMS_BRUTS:
        return "brut"
    if cle in ITEMS_FINIS:
        return "fini"
    return "complexe" if cle in ITEMS_COMPLEXES else None

def est_complexe(cle: str | None) -> bool:
    return cle in ITEMS_COMPLEXES

def entrees(type_: str, produit: str | None = None) -> dict[str, int]:
    """Ce qu'un atelier prend dans l'inventaire pour produire un `produit` (son premier item par défaut) : sa recette."""
    produit = produit or item_fini(type_)
    return dict(recettes(type_).get(produit) or {})

def valeur_item(cle: str) -> int:
    """Points qu'un item rapporte au bâtiment qui le reçoit (avant les occupations)."""
    if est_complexe(cle):
        return POINTS_PAR_ITEM_COMPLEXE
    if (ITEMS_FINIS.get(cle) or {}).get("sans_source"):
        return POINTS_PAR_ITEM_SANS_SOURCE
    return POINTS_PAR_ITEM

def item_actif(cle: str | None) -> bool:
    """Un item désactivé ne se produit, ne se reçoit et ne se cède plus, sauf là où c'est déjà déclaré."""
    return cle not in ITEMS_INACTIFS

def recette_active(type_: str, produit: str) -> bool:
    """Recette ouverte aux joueurs : son item est actif, et chaque ingrédient a au moins un choix actif."""
    besoins = recettes(type_).get(produit)
    return bool(besoins) and item_actif(produit) and all(any(item_actif(i) for i in alternatives(ing)) for ing in besoins)

def disponible(type_: str) -> bool:
    """Un joueur peut-il le déclarer ? Il est actif et, pour une source ou un atelier, il a quelque chose d'actif à produire."""
    info = BATIMENTS.get(type_)
    if not info or type_ in BATIMENTS_INACTIFS:
        return False
    if info["categorie"] == "source":
        items = {i for e in ESPECES.values() for i in e["items"]} if type_ == "paturage" else info.get("produit") or ()
        return any(item_actif(i) for i in items)
    if info["categorie"] == "bonus":
        return any(recette_active(type_, produit) for produit in recettes(type_))
    return True

def produit_sans_source(type_: str) -> bool:
    # Spéciaux qui donnent un item fini sans source (bibliothèque, hôpital, hôtel de ville, arène)
    info = BATIMENTS.get(type_) or {}
    return info.get("categorie") == "special" and bool(info.get("item"))

def est_producteur(type_: str) -> bool:
    return (BATIMENTS.get(type_) or {}).get("categorie") == "bonus" or produit_sans_source(type_)

def renforce(type_: str) -> tuple[str, ...]:
    """Bâtiments que renforcent les items produits (toutes recettes d'un atelier)."""
    produits = list(recettes(type_)) or [item_fini(type_)]
    cibles = []
    for produit in produits:
        for cible in (item(produit or "") or {}).get("donne_a") or ():
            if cible not in cibles:
                cibles.append(cible)
    return tuple(cibles)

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

def lire_item(definition) -> tuple[str, dict] | None:
    """(genre, définition) d'un item rangé en JSON (scorecatalogueitems), ou None s'il est incomplet. Sans « genre » :
    un item complexe (les seuls rangés à l'origine). Sa recette est dans l'atelier qui le produit (« recettes »)."""
    if not isinstance(definition, dict) or not definition.get("label"):
        return None
    genre = definition.get("genre") or "complexe"
    if genre == "brut":
        return genre, {"label": definition["label"]}
    if genre not in GENRES or definition.get("unite") not in UNITES:
        return None
    lu = {"label": definition["label"], "donne_a": tuple(definition.get("donne_a") or ()), "unite": definition["unite"]}
    if genre == "fini" and definition.get("sans_source"):
        lu["sans_source"] = True
    return genre, lu

def _lire_especes(definition) -> dict:
    """Espèces du pâturage, avec les items choisis par les administrateurs ({ espèce : [item brut…] })."""
    choix = definition if isinstance(definition, dict) else {}
    especes = {}
    for cle, info in ESPECES_BASE.items():
        items = tuple(i for i in choix.get(cle) or () if i in ITEMS_BRUTS)
        especes[cle] = {**info, "items": items or info["items"]}
    return especes

def _lire_definition(definition: dict) -> dict:
    """Définition d'un bâtiment relue du JSON : listes en tuples, recettes en dictionnaires d'entiers."""
    lue = {cle: tuple(v) if isinstance(v, list) else v for cle, v in definition.items()}
    if isinstance(lue.get("recettes"), dict):
        lue["recettes"] = {produit: {ingredient: int(n) for ingredient, n in (besoins or {}).items()}
                           for produit, besoins in lue["recettes"].items() if isinstance(besoins, dict)}
    return lue

def appliquer_reglages(lignes, reglages, items=(), inactifs=()) -> None:
    """Bâtiments ajoutés, modifiés ou retirés (lignes de scorecataloguebatiments : type, definition JSON, supprime),
    taux (scorereglages : cle, valeur) et items bruts, finis et complexes (scorecatalogueitems : item, definition JSON) appliqués aux
    valeurs de base, puis ce qui est désactivé (scorecatalogueinactifs : genre, cle). Les monuments retenus sont ajoutés ensuite (enregistrer_monuments). Un nouveau dictionnaire
    remplace l'ancien d'un coup, comme pour les monuments."""
    import json
    global BATIMENTS, ITEMS_BRUTS, ITEMS_FINIS, ITEMS_COMPLEXES, ESPECES, BATIMENTS_INACTIFS, ITEMS_INACTIFS
    inactifs = list(inactifs)
    BATIMENTS_INACTIFS = frozenset(i.cle for i in inactifs if i.genre == "batiment")
    ITEMS_INACTIFS = frozenset(i.cle for i in inactifs if i.genre == "item")
    connus = {"brut": dict(ITEMS_BRUTS_BASE), "fini": dict(ITEMS_FINIS_BASE), "complexe": dict(ITEMS_COMPLEXES_BASE)}
    for ligne in items:
        try:
            lu = lire_item(json.loads(ligne.definition or "{}"))
        except (TypeError, ValueError):
            lu = None
        if lu:
            genre, definition = lu
            connus[genre][ligne.item] = definition["label"] if genre == "brut" else definition
    ITEMS_BRUTS, ITEMS_FINIS, ITEMS_COMPLEXES = connus["brut"], connus["fini"], connus["complexe"]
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
            batiments[ligne.type] = _lire_definition(definition)
    ESPECES = _lire_especes((batiments.get("paturage") or {}).get("especes"))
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

def catalogue_public(declares=(), utilises=()) -> dict:
    """Le catalogue tel que le site le lit (GET /api/score-rp/catalogue). Ce qui est désactivé n'y est pas, sauf ce que
    des villes ont encore (declares : types déclarés ; utilises : items produits, reçus ou cédés), marqué actif: False :
    il faut bien l'afficher, sans le proposer."""
    montre = lambda i: item_actif(i) or i in utilises  # noqa: E731
    visibles = {cle for cle in BATIMENTS if disponible(cle) or cle in declares}

    def recettes_montrees(type_: str) -> list[dict]:
        lignes = []
        for produit, besoins in recettes(type_).items():
            entrees = {SEPARATEUR.join(i for i in alternatives(ing) if montre(i)): n for ing, n in besoins.items()}
            if montre(produit) and all(entrees):
                lignes.append({"item": produit, "entrees": entrees, "complexe": est_complexe(produit), "actif": recette_active(type_, produit)})
        return lignes

    batiments = []
    for cle, info in BATIMENTS.items():
        if cle not in visibles:
            continue
        categorie = info["categorie"]
        special = produit_sans_source(cle) and montre(info["item"])
        recettes_type = recettes_montrees(cle)
        batiments.append({
            "type": cle,
            "label": info["label"],
            "categorie": categorie,
            "points": points_base(cle),
            "cout_civil": cout_civil(cle),
            "limite": info.get("limite"),
            "actif": disponible(cle),
            "produit": [i for i in info.get("produit") or () if montre(i)],
            "item": info["item"] if special else recettes_type[0]["item"] if recettes_type else None,
            "recettes": recettes_type,
            "renforce": [t for t in renforce(cle) if t in visibles] if special or recettes_type else [],
            "sans_source": special,
            "champs": list(info.get("champs") or ()),
            "effet": info.get("effet"),
            "propose": bool(info.get("propose")),
            "compte": COMPTES.get(cle),
            "places": (info.get("places") or PLACES_PAR_SOURCE) if categorie == "source" else None,
            "production_max": production_max(cle) or None,
            "emplacements": emplacements(cle) if categorie in ("civil", "militaire", "religieux") else None,
        })
    return {
        "categories": CATEGORIES,
        "batiments": batiments,
        "items_bruts": [{"item": cle, "label": label, "actif": item_actif(cle)} for cle, label in ITEMS_BRUTS.items() if montre(cle)],
        "items_finis": [{"item": cle, "label": info["label"], "donne_a": [t for t in info["donne_a"] if t in visibles], "unite": info["unite"],
                         "sans_source": bool(info.get("sans_source")), "points": valeur_item(cle), "actif": item_actif(cle)}
                        for cle, info in ITEMS_FINIS.items() if montre(cle)],
        "items_complexes": [{"item": cle, "label": info["label"], "donne_a": [t for t in info["donne_a"] if t in visibles], "unite": info["unite"],
                             "points": valeur_item(cle), "actif": item_actif(cle)}
                            for cle, info in ITEMS_COMPLEXES.items() if montre(cle)],
        "especes": [{"espece": cle, "label": info["label"], "items": [i for i in info["items"] if montre(i)]} for cle, info in ESPECES.items()],
        "connexions": [{"type": cle, **info} for cle, info in CONNEXIONS.items()],
        "constantes": {
            "points_par_item": POINTS_PAR_ITEM,
            "points_par_item_complexe": POINTS_PAR_ITEM_COMPLEXE,
            "points_par_item_sans_source": POINTS_PAR_ITEM_SANS_SOURCE,
            "part_item_occupe": PART_ITEM_OCCUPE,
            "part_occupee": PART_OCCUPEE,
            "places_par_source": PLACES_PAR_SOURCE,
            "production_max": PRODUCTION_MAX,
            "emplacements_par_batiment": EMPLACEMENTS_PAR_BATIMENT,
            "cout_civil": COUT_CIVIL,
            "alerte_jours_rp": ALERTE_JOURS_RP,
            "alerte_entrepot_jours_rp": ALERTE_ENTREPOT_JOURS_RP,
            "animaux_min": ANIMAUX_MIN,
            "plafond_soldats": PLAFOND_SOLDATS,
            "liaisons_par_phare": LIAISONS_PAR_PHARE,
        },
    }
