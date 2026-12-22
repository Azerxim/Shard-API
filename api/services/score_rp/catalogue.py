"""
Catalogue du score RP : les règles de SCORE_RP.md (racine de Shard-2) sous forme de données.

Seule source de vérité des règles : le calcul (score_rp/calcul.py), l'API et le site (GET /api/score-rp/catalogue,
formulaires et Codex) le lisent ; rien n'est recopié ailleurs. Tenir ce fichier et SCORE_RP.md identiques.

Ce fichier donne les valeurs de base. Les administrateurs les ajustent depuis le site (page « Bâtiments du score RP »,
score_rp/admin.py) : bâtiments ajoutés, modifiés ou retirés (table scorecataloguebatiments) et taux (table
scorereglages). Ces réglages sont relus avant chaque requête et appliqués ici (appliquer_reglages) : BATIMENTS et les
taux ci-dessous sont alors remplacés d'un coup, le code de base restant dans BATIMENTS_BASE et REGLAGES_BASE.

Catégories de bâtiments :
- source : produit des items bruts (3 places, une par item) pour les bâtiments à bonus ;
- civil, militaire, religieux : rapportent des UC, UM ou UR, et reçoivent les items finis ;
- bonus : transforme les items bruts reçus en items finis (un par item brut) ;
- special : effet particulier ; quelques-uns produisent 1 item fini sans source ;
- monument : une fois par civilisation, beaucoup de points ;
- connexion : le port (les routes et liaisons maritimes sont des connexions, voir CONNEXIONS).
"""

# ===== Constantes =====

POINTS_PAR_ITEM = 2                 # item fini donné à un bâtiment du type renforcé
POINTS_PAR_ITEM_DEGRADE = 1         # item venu d'une source ou d'un bâtiment à bonus occupé, ou par une connexion occupée
PART_OCCUPEE = 0.5                  # part des points qu'un bâtiment occupé rapporte encore à son propriétaire
PART_PARTAGEE_OCCUPEE = 0.5         # part des points partagés à travers une connexion occupée
PLACES_PAR_SOURCE = 3               # items bruts d'une source
PLACES_PATURAGE_MIXTE = 2           # items bruts d'un pâturage de plusieurs espèces
ITEMS_BRUTS_MAX_PAR_BONUS = 4       # sources d'un bâtiment à bonus
ITEMS_FINIS_MAX_PAR_BATIMENT = 3    # items finis reçus par un bâtiment
ITEMS_PAR_PRODUCTEUR_SANS_SOURCE = 1
ANIMAUX_MIN = 4                     # une espèce d'un pâturage compte à partir de 4 animaux
PLAFOND_SOLDATS = 0.75              # UM au plus 75 % des UC (villes reliées additionnées)
DISTANCE_SANS_CARTOGRAPHE = 500     # blocs ; au-delà, un cartographe dans l'une des deux villes
LIAISONS_PAR_PHARE = 2              # liaisons maritimes en plus pour un port qui a son phare
LONGUEUR_MAX = 100000               # blocs, garde-fou de saisie
DUREE_ENTREPOT_JOURS_RP = 7         # items finis gardés par un entrepôt quand la ville est coupée (lot 9)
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
    "simples": "Simples",
}

# Item fini : libellé, bâtiments qui le reçoivent (types), unité rapportée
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
    "savoir": {"label": "Savoir", "donne_a": LOGEMENTS, "unite": "UC"},
    "soins": {"label": "Soins", "donne_a": LOGEMENTS, "unite": "UC"},
    "administration": {"label": "Administration", "donne_a": LOGEMENTS, "unite": "UC"},
    "entrainement": {"label": "Entraînement", "donne_a": ("caserne",), "unite": "UM"},
}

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
#   produit (source : items bruts ; pâturage : selon ses espèces), accepte (bonus : items bruts), item (bonus ou spécial
#   sans source : item fini produit), champs (religion, animaux), effet (texte des effets sans calcul),
#   places (source : places propres, sinon PLACES_PAR_SOURCE), sources_max (bonus : propre, sinon ITEMS_BRUTS_MAX_PAR_BONUS)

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
    "jardin_simples": {"label": "Jardin de simples", "categorie": "source", "produit": ("simples",)},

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
    "atelier_encens": {"label": "Atelier d'encens", "categorie": "bonus", "accepte": ("simples",), "item": "encens"},

    # --- Spéciaux : économie ---
    "marche": {"label": "Marché", "categorie": "special", "effet": "Bâtiment RP, sans effet sur le score."},
    "entrepot": {"label": "Entrepôt, grenier", "categorie": "special",
                 "effet": f"Garde les items finis {DUREE_ENTREPOT_JOURS_RP} jours RP si la ville est coupée."},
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
TAUX_MAX = 10                       # places d'une source, sources d'un bâtiment à bonus : garde-fou de saisie
REGLAGES = {
    "places_par_source": {"constante": "PLACES_PAR_SOURCE", "label": "Places d'une source", "min": 1, "max": TAUX_MAX,
                          "aide": "Bâtiments à bonus qu'une source peut alimenter (une place chacun)."},
    "places_paturage_mixte": {"constante": "PLACES_PATURAGE_MIXTE", "label": "Places d'un pâturage de plusieurs espèces", "min": 1, "max": TAUX_MAX,
                              "aide": "Un pâturage d'une seule espèce a les places d'une source."},
    "items_bruts_max_par_bonus": {"constante": "ITEMS_BRUTS_MAX_PAR_BONUS", "label": "Sources d'un bâtiment à bonus", "min": 1, "max": TAUX_MAX,
                                  "aide": "Items bruts qu'un bâtiment à bonus reçoit au plus (un item fini chacun)."},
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

def sources_max(type_: str) -> int:
    """Sources (items bruts) qu'un bâtiment à bonus reçoit au plus : la sienne, sinon le taux général."""
    info = BATIMENTS.get(type_) or {}
    if info.get("categorie") != "bonus":
        return 0
    return info.get("sources_max") or ITEMS_BRUTS_MAX_PAR_BONUS

def item_fini(type_: str) -> str | None:
    return (BATIMENTS.get(type_) or {}).get("item")

def produit_sans_source(type_: str) -> bool:
    # Spéciaux qui donnent un item fini sans source (bibliothèque, hôpital, hôtel de ville, arène)
    info = BATIMENTS.get(type_) or {}
    return info.get("categorie") == "special" and bool(info.get("item"))

def est_producteur(type_: str) -> bool:
    return (BATIMENTS.get(type_) or {}).get("categorie") == "bonus" or produit_sans_source(type_)

def renforce(type_: str) -> tuple[str, ...]:
    item = item_fini(type_)
    return ITEMS_FINIS[item]["donne_a"] if item else ()

def receveurs() -> set[str]:
    # Types qui peuvent recevoir des items finis
    return {cible for item in ITEMS_FINIS.values() for cible in item["donne_a"]}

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

def appliquer_reglages(lignes, reglages) -> None:
    """Bâtiments ajoutés, modifiés ou retirés (lignes de scorecataloguebatiments : type, definition JSON, supprime) et
    taux (scorereglages : cle, valeur) appliqués aux valeurs de base. Les monuments retenus sont ajoutés ensuite
    (enregistrer_monuments). Un nouveau dictionnaire remplace l'ancien d'un coup, comme pour les monuments."""
    import json
    global BATIMENTS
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
        item = info.get("item")
        batiments.append({
            "type": cle,
            "label": info["label"],
            "categorie": info["categorie"],
            "points": points_base(cle),
            "limite": info.get("limite"),
            "produit": list(info.get("produit") or ()),
            "accepte": list(info.get("accepte") or ()),
            "item": item,
            "renforce": list(ITEMS_FINIS[item]["donne_a"]) if item else [],
            "sans_source": produit_sans_source(cle),
            "champs": list(info.get("champs") or ()),
            "effet": info.get("effet"),
            "propose": bool(info.get("propose")),
            "places": (info.get("places") or PLACES_PAR_SOURCE) if info["categorie"] == "source" else None,  # pâturage : une espèce
            "sources_max": sources_max(cle) or None,
        })
    return {
        "categories": CATEGORIES,
        "batiments": batiments,
        "items_bruts": [{"item": cle, "label": label} for cle, label in ITEMS_BRUTS.items()],
        "items_finis": [{"item": cle, "label": info["label"], "donne_a": list(info["donne_a"]), "unite": info["unite"]}
                        for cle, info in ITEMS_FINIS.items()],
        "especes": [{"espece": cle, "label": info["label"], "items": list(info["items"])} for cle, info in ESPECES.items()],
        "connexions": [{"type": cle, **info} for cle, info in CONNEXIONS.items()],
        "constantes": {
            "points_par_item": POINTS_PAR_ITEM,
            "points_par_item_degrade": POINTS_PAR_ITEM_DEGRADE,
            "part_occupee": PART_OCCUPEE,
            "places_par_source": PLACES_PAR_SOURCE,
            "places_paturage_mixte": PLACES_PATURAGE_MIXTE,
            "items_bruts_max_par_bonus": ITEMS_BRUTS_MAX_PAR_BONUS,
            "items_finis_max_par_batiment": ITEMS_FINIS_MAX_PAR_BATIMENT,
            "animaux_min": ANIMAUX_MIN,
            "plafond_soldats": PLAFOND_SOLDATS,
            "distance_sans_cartographe": DISTANCE_SANS_CARTOGRAPHE,
            "liaisons_par_phare": LIAISONS_PAR_PHARE,
        },
    }
