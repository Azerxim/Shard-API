import datetime as dt
import os
import re
import shutil

from sqlmodel import create_engine, Session
from ..core import utils

DATABASE_PATH = f"./{utils.DATABASE['name']}.db"
DATABASE_URL = f"sqlite:///{DATABASE_PATH}"

# Une seule sauvegarde par démarrage, faite juste avant la première modification de colonne
_backup_path = None

# Nombre de sauvegardes automatiques gardées : les plus anciennes sont supprimées
SAUVEGARDES_GARDEES = 5

engine = create_engine(
    DATABASE_URL, echo=utils.DATABASE['debug']
)

def get_db():
    db = Session(engine)
    try:
        yield db
    finally:
        db.close()

def create_db_and_tables():
    """Crée la base de données et les tables si elles n'existent pas"""
    from sqlmodel import SQLModel
    SQLModel.metadata.create_all(engine)

def migrate_commerces_owner_to_members():
    """
    Ancienne colonne Commerces.owner_id -> ligne "Fondateur" dans CommerceMembers, puis suppression de la colonne.
    À appeler après create_db_and_tables (la table commercemembers doit exister). Sans effet si déjà migré.
    """
    import datetime as dt
    from sqlalchemy import inspect, text, MetaData
    from . import models

    inspector = inspect(engine)
    if "commerces" not in inspector.get_table_names():
        return
    existing_columns = [col['name'] for col in inspector.get_columns("commerces")]
    if "owner_id" not in existing_columns:
        return

    print("Migration : propriétaires des commerces -> membres Fondateur...")
    with engine.begin() as connection:
        commerces = connection.execute(text("SELECT id, owner_id, created_at FROM commerces WHERE owner_id IS NOT NULL")).all()
        for commerce_id, owner_id, created_at in commerces:
            params = {"commerce_id": commerce_id, "user_id": owner_id}
            if connection.execute(text("SELECT 1 FROM commercemembers WHERE commerce_id = :commerce_id AND role = 'Fondateur'"), params).first():
                continue
            if connection.execute(text("SELECT 1 FROM commercemembers WHERE commerce_id = :commerce_id AND user_id = :user_id"), params).first():
                connection.execute(text("UPDATE commercemembers SET role = 'Fondateur' WHERE commerce_id = :commerce_id AND user_id = :user_id"), params)
            else:
                connection.execute(
                    text("INSERT INTO commercemembers (user_id, commerce_id, role, joined_at) VALUES (:user_id, :commerce_id, 'Fondateur', :joined_at)"),
                    {**params, "joined_at": created_at or dt.datetime.now()}
                )

        # SQLite refuse DROP COLUMN sur une colonne à clé étrangère : reconstruction de la table sans owner_id
        columns = ", ".join(col.name for col in models.Commerces.__table__.columns if col.name in existing_columns)
        models.Commerces.__table__.to_metadata(MetaData(), name="commerces_new").create(connection)
        connection.execute(text(f"INSERT INTO commerces_new ({columns}) SELECT {columns} FROM commerces"))
        connection.execute(text("DROP TABLE commerces"))
        connection.execute(text("ALTER TABLE commerces_new RENAME TO commerces"))
    print(f"Migration terminée : {len(commerces)} commerce(s) avec fondateur, colonne owner_id supprimée.")

def migrate_livres_civilisation_to_liens():
    """
    Ancienne colonne Livres.civilisation_id -> lien "civilisation" dans LivresLiens, puis suppression de la colonne
    (après sauvegarde de la base). À appeler après create_db_and_tables (la table livresliens doit exister).
    Sans effet si déjà migré. Les valeurs 0 (champ caché du formulaire) et les civilisations disparues sont ignorées.
    """
    from sqlalchemy import inspect, text
    from . import models

    inspector = inspect(engine)
    if "livres" not in inspector.get_table_names():
        return
    existing_columns = [col['name'] for col in inspector.get_columns("livres")]
    if "civilisation_id" not in existing_columns:
        return

    print("Migration : civilisations des livres -> liens des livres...")
    with engine.begin() as connection:
        rows = connection.execute(text(
            "SELECT livres.id, livres.civilisation_id, livres.user_id, livres.created_at FROM livres "
            "JOIN civilisations ON civilisations.id = livres.civilisation_id WHERE livres.civilisation_id > 0"
        )).all()
        for livre_id, civilisation_id, user_id, created_at in rows:
            params = {"livre_id": livre_id, "entity_id": civilisation_id}
            if connection.execute(text("SELECT 1 FROM livresliens WHERE livre_id = :livre_id AND entity_type = 'civilisation' AND entity_id = :entity_id"), params).first():
                continue
            connection.execute(
                text("INSERT INTO livresliens (livre_id, entity_type, entity_id, created_by, created_at) VALUES (:livre_id, 'civilisation', :entity_id, :user_id, :created_at)"),
                {**params, "user_id": user_id, "created_at": created_at or dt.datetime.now()}
            )
    # Reconstruction de la table sans la colonne (SQLite ne supprime pas une colonne à clé étrangère), valeurs conservées
    if _rebuild_table(models.Livres, existing_columns, "colonne civilisation_id reprise par livresliens"):
        print(f"Migration terminée : {len(rows)} lien(s) de civilisation créé(s), colonne civilisation_id supprimée.")
    else:
        print("Migration : liens créés, mais la colonne civilisation_id n'a pas pu être retirée (elle n'est plus lue).")

def migrate_catalogue_prix_en_petits_tetras():
    """
    Ancienne colonne MagasinArticles.prix (tetras d'avant la frappe, 1 tetra = 1 diamant) -> prix_petits, en petits
    tetras de la monnaie frappée (1 diamant = 8 tetras, 1 tetra = 8 petits) : la valeur en diamants est conservée,
    1 ancien tetra = 64 petits tetras. À appeler avant check_database_tables, qui ajouterait prix_petits à 0.
    Sans effet si déjà migré. Sauvegarde de la base avant toute modification.
    """
    from sqlalchemy import inspect, text
    from . import models

    inspector = inspect(engine)
    if "magasinarticles" not in inspector.get_table_names():
        return
    existing_columns = [col['name'] for col in inspector.get_columns("magasinarticles")]
    if "prix" not in existing_columns or "prix_petits" in existing_columns:
        return

    print("Migration : prix du catalogue en petits tetras (1 ancien tetra = 1 diamant = 64 petits tetras)...")
    if backup_database("conversion des prix du catalogue") is None:
        print("Migration annulée : sans sauvegarde, les prix du catalogue restent en anciens tetras.")
        return
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE magasinarticles ADD COLUMN prix_petits INTEGER NOT NULL DEFAULT 0"))
        total = connection.execute(text(f"UPDATE magasinarticles SET prix_petits = prix * {PETITS_TETRAS_PAR_ANCIEN_TETRA}")).rowcount
    # Reconstruction de la table sans l'ancienne colonne, valeurs conservées
    if _rebuild_table(models.MagasinArticles, existing_columns + ["prix_petits"], "colonne prix reprise par prix_petits"):
        print(f"Migration terminée : {total} prix converti(s), colonne prix supprimée.")
    else:
        print(f"Migration : {total} prix converti(s), mais la colonne prix n'a pas pu être retirée (elle n'est plus lue).")

def supprimer_ajustements_population():
    """
    Population officielle supprimée le 18 décembre 2026 (la population d'une ville est ses UC du score RP) : la table
    des ajustements de population et les notifications qui en parlaient disparaissent. Sauvegarde de la base avant.
    Sans effet si déjà fait.
    """
    from sqlalchemy import inspect, text

    if "populationajustements" not in inspect(engine).get_table_names():
        return
    print("Migration : suppression des ajustements de population (remplacés par le score RP)...")
    if backup_database("suppression des ajustements de population") is None:
        print("Migration annulée : sans sauvegarde, la table populationajustements est gardée (elle n'est plus lue).")
        return
    with engine.begin() as connection:
        ajustements = connection.execute(text("SELECT COUNT(*) FROM populationajustements")).scalar() or 0
        notifications = connection.execute(text(
            "DELETE FROM notifications WHERE title LIKE 'Ajustement de population%'")).rowcount
        connection.execute(text("DROP TABLE populationajustements"))
    print(f"Migration terminée : {ajustements} ajustement(s) et {notifications} notification(s) supprimés.")

def separer_logements():
    """
    Lits retirés du score RP le 19 décembre 2026 : l'ancien type « logement » (maison sous 6 lits, immeuble au-delà)
    devient « maison » ou « immeuble » selon ses lits, qui ne sont plus gardés. Sans effet si déjà fait.
    """
    from sqlalchemy import inspect, text

    if "scorebatiments" not in inspect(engine).get_table_names():
        return
    with engine.begin() as connection:
        nombre = connection.execute(text(
            "UPDATE scorebatiments SET type = CASE WHEN COALESCE(lits, 0) >= 6 THEN 'immeuble' ELSE 'maison' END, lits = NULL "
            "WHERE type = 'logement'")).rowcount
    if nombre:
        print(f"Migration : {nombre} logement(s) du score RP rangés en maisons et immeubles (lits retirés).")

def migration_faite(nom: str) -> bool:
    from sqlalchemy import inspect, text
    if "migrationsfaites" not in inspect(engine).get_table_names():
        return False
    with engine.connect() as connection:
        return connection.execute(text("SELECT 1 FROM migrationsfaites WHERE nom = :nom"), {"nom": nom}).first() is not None

def noter_migration(connection, nom: str):
    from sqlalchemy import text
    connection.execute(text("INSERT INTO migrationsfaites (nom, faite_at) VALUES (:nom, :quand)"),
                       {"nom": nom, "quand": dt.datetime.now()})

def passer_au_systeme_de_production():
    """
    Système de production, 22 décembre 2026 (docs/PLAN_PRODUCTION.md, lot 2) : les liaisons source → bâtiment à bonus
    → receveur sont remplacées par des productions et des réceptions qui passent par l'inventaire. Les anciennes
    liaisons et cessions étaient des données de test : elles sont supprimées, pas converties. Les bâtiments restent.
    Le jardin de simples devient le jardin d'herbes (item « herbes »), y compris dans les types de la page admin.
    Sauvegarde de la base avant, si elle a quelque chose à supprimer. Une seule fois (table migrationsfaites).
    """
    from sqlalchemy import inspect, text

    nom = "systeme_production"
    tables = set(inspect(engine).get_table_names())
    if "migrationsfaites" not in tables or migration_faite(nom):
        return
    anciennes = [t for t in ("scoreitems", "scorealimentations", "scorecessions") if t in tables]
    with engine.connect() as connection:
        lignes = {t: connection.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0 for t in anciennes}
    if any(lignes.values()):
        print("Migration : système de production, suppression des anciennes liaisons du score RP...")
        if backup_database("système de production") is None:
            print("Migration annulée : sans sauvegarde, les anciennes liaisons sont gardées.")
            return
    with engine.begin() as connection:
        for table in anciennes:  # items et alimentations d'abord : ils renvoient aux cessions
            connection.execute(text(f"DELETE FROM {table}"))
        renommes = 0
        if "scorebatiments" in tables:
            renommes = connection.execute(text(
                "UPDATE scorebatiments SET type = 'jardin_herbes' WHERE type = 'jardin_simples'")).rowcount
        if "scorecataloguebatiments" in tables:
            connection.execute(text(
                "UPDATE scorecataloguebatiments SET type = 'jardin_herbes' WHERE type = 'jardin_simples' "
                "AND NOT EXISTS (SELECT 1 FROM scorecataloguebatiments WHERE type = 'jardin_herbes')"))
            connection.execute(text(
                "UPDATE scorecataloguebatiments SET definition = REPLACE(REPLACE(definition, '\"simples\"', '\"herbes\"'), "
                "'Jardin de simples', 'Jardin d''herbes') WHERE definition LIKE '%simples%'"))
        noter_migration(connection, nom)
    supprimes = ", ".join(f"{n} {t}" for t, n in lignes.items() if n)
    if supprimes or renommes:
        print(f"Migration terminée : {supprimes or 'rien'} supprimé(s), {renommes} jardin(s) renommé(s).")

def supprimer_anciennes_liaisons():
    """
    Système de production, lot 4 (22 décembre 2026) : plus rien ne lit les anciennes liaisons. Les tables
    scorealimentations et scoreitems disparaissent, et les cessions perdent leur colonne batiment_id (une cession porte
    sur des items de l'inventaire) ; les cessions de l'ancien modèle, sans item, sont supprimées. Sauvegarde de la base
    avant. Regarde ce qui reste à faire plutôt que la note de migrationsfaites : une reconstruction de table qui a
    échoué (index d'une reconstruction d'avant, corrigé dans _rebuild_table) est reprise au démarrage suivant.
    """
    from sqlalchemy import inspect, text
    from . import models

    nom = "suppression_liaisons"
    inspecteur = inspect(engine)
    tables = set(inspecteur.get_table_names())
    anciennes = [t for t in ("scoreitems", "scorealimentations") if t in tables]
    colonnes = {c["name"]: c for c in inspecteur.get_columns("scorecessions")} if "scorecessions" in tables else {}
    if "migrationsfaites" not in tables or not (anciennes or "batiment_id" in colonnes):
        return
    print("Migration : suppression des anciennes liaisons du score RP (tables et colonne des cessions)...")
    if backup_database("suppression des anciennes liaisons") is None:
        print("Migration annulée : sans sauvegarde, les anciennes tables sont gardées (elles ne sont plus lues).")
        return
    with engine.begin() as connection:
        for table in anciennes:
            connection.execute(text(f'DROP TABLE "{table}"'))
        if colonnes:
            condition = "item IS NULL" if "item" in colonnes else "1 = 1"
            connection.execute(text(f"DELETE FROM scorecessions WHERE {condition}"))
    if "batiment_id" in colonnes and _rebuild_table(models.ScoreCessions, colonnes, "colonne batiment_id retirée") is False:
        return  # reprise au prochain démarrage
    if not migration_faite(nom):
        with engine.begin() as connection:
            noter_migration(connection, nom)
    print("Migration terminée : anciennes liaisons supprimées.")

# Équilibrage « Les Ouvrages Tempérance » (document « Minecraft tempérance », 22 décembre 2026)
EQUILIBRAGE_TYPES = {  # anciens types gardés sous un autre nom
    "tour": "caserne", "cimetiere": "eglise", "chapelle": "eglise", "monastere": "eglise", "temple": "cathedrale",
    "vignoble": "champ", "pressoir": "taverne",
}
EQUILIBRAGE_RETIRES = ("tannerie", "menuiserie", "tailleur_pierre", "atelier_encens", "jardin_herbes")
EQUILIBRAGE_ITEMS = {  # items finis renommés (productions, réceptions, cessions)
    "viande": "roti", "salaisons": "soupe_poisson", "arcs": "arc", "cierges": "bougie", "etoffe": "habits",
}
EQUILIBRAGE_BRUTS = {"minerai": "fer", "betail": "viande", "peaux": "cuir"}  # cessions d'items bruts
EQUILIBRAGE_ANCIENS_TYPES = (  # bâtiments du code d'avant : leurs réglages de la page admin ne valent plus
    "champ", "paturage", "foret", "pecherie", "mine", "carriere", "rucher", "vignoble", "jardin_herbes", "maison",
    "immeuble", "caserne", "tour", "forteresse", "cimetiere", "chapelle", "monastere", "temple", "cathedrale",
    "boulangerie", "taverne", "boucherie", "tannerie", "tisserand", "menuiserie", "poissonnerie", "forge", "ecurie",
    "archerie", "tailleur_pierre", "ciergerie", "pressoir", "atelier_encens", "hotel_monnaies",
)

def appliquer_equilibrage_temperance():
    """
    Équilibrage des Ouvrages Tempérance (22 décembre 2026, docs/SCORE_RP.md) : sources de 6 items d'un type choisi,
    ateliers à recettes, nouveaux bâtiments de base (maison 1 UC, immeuble 3 UC, caserne 1 UM, forteresse 3 UM,
    église 1 UR, cathédrale 3 UR). Une seule fois (table migrationsfaites), sauvegarde de la base avant :
    - tours en casernes ; cimetières, chapelles et monastères en églises ; temples en cathédrales ; vignobles en champs
      de raisin ; pressoirs en tavernes (vin) ;
    - tanneries, menuiseries, ateliers de tailleur de pierre et d'encens, jardins d'herbes supprimés, avec ce qu'ils
      produisent et ce que leur occupation retenait ;
    - productions des sources (anciennes répartitions des pâturages) supprimées : chaque source produit le premier
      item possible jusqu'à ce que ses dirigeants en choisissent un autre ;
    - items finis renommés (viande des boucheries en rôti, salaisons en soupe de poisson, étoffe en habits…), ceux
      qui n'existent plus supprimés des productions, réceptions et cessions ;
    - réglages de la page admin des anciens bâtiments du code et des taux qui ont changé de sens retirés ; les
      ateliers ajoutés depuis la page admin reçoivent une recette (2 items bruts pour leur item).
    """
    import json
    from sqlalchemy import inspect, text

    nom = "equilibrage_temperance"
    tables = set(inspect(engine).get_table_names())
    if "migrationsfaites" not in tables or migration_faite(nom) or "scorebatiments" not in tables:
        return
    with engine.connect() as connection:
        a_faire = sum(connection.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0
                      for t in ("scorebatiments", "scorecataloguebatiments", "scorereglages") if t in tables)
    if a_faire:
        print("Migration : équilibrage des Ouvrages Tempérance (bâtiments, items et réglages du score RP)...")
        if backup_database("équilibrage des Ouvrages Tempérance") is None:
            print("Migration annulée : sans sauvegarde, rien n'est changé.")
            return
    from ..services.score_rp import catalogue as cat
    with engine.begin() as connection:
        def ids(condition: str, valeurs: dict | None = None) -> list[int]:
            return [r[0] for r in connection.execute(text(f"SELECT id FROM scorebatiments WHERE {condition}"), valeurs or {})]

        def supprimer_batiments(identifiants: list[int]):
            for ident in identifiants:
                connection.execute(text("DELETE FROM scoreproductions WHERE batiment_id = :i"), {"i": ident})
                connection.execute(text("DELETE FROM scorereceptions WHERE receveur_id = :i"), {"i": ident})
                if "scoreoccupations" in tables:
                    connection.execute(text("DELETE FROM scoreoccupations WHERE batiment_id = :i"), {"i": ident})
                connection.execute(text("DELETE FROM scorebatiments WHERE id = :i"), {"i": ident})

        # Bâtiments
        retires = ids("type IN (" + ", ".join(f"'{t}'" for t in EQUILIBRAGE_RETIRES) + ")")
        supprimer_batiments(retires)
        sources = [t for t, b in cat.BATIMENTS_BASE.items() if b["categorie"] == "source"] + ["vignoble"]
        connection.execute(text("DELETE FROM scoreproductions WHERE batiment_id IN (SELECT id FROM scorebatiments WHERE type IN ("
                                + ", ".join(f"'{t}'" for t in sources) + "))"))
        vignobles = ids("type = 'vignoble'")
        renommes = 0
        for ancien, nouveau in EQUILIBRAGE_TYPES.items():
            renommes += connection.execute(text("UPDATE scorebatiments SET type = :n WHERE type = :a"), {"n": nouveau, "a": ancien}).rowcount
        for ident in vignobles:  # un vignoble devient un champ de raisin
            connection.execute(text("INSERT INTO scoreproductions (batiment_id, item, quantite, created_at, updated_at) "
                                    "VALUES (:b, 'raisin', :q, :t, :t)"), {"b": ident, "q": cat.PLACES_PAR_SOURCE, "t": dt.datetime.now()})

        # Items des productions, réceptions et cessions
        connues = set(cat.ITEMS_BRUTS) | set(cat.ITEMS_FINIS) | set(cat.ITEMS_COMPLEXES)
        for table in ("scoreproductions", "scorereceptions"):
            for ancien, nouveau in EQUILIBRAGE_ITEMS.items():
                connection.execute(text(f"UPDATE {table} SET item = :n WHERE item = :a"), {"n": nouveau, "a": ancien})
            connection.execute(text(f"UPDATE {table} SET item = 'chevaux' WHERE item = 'montures'"))
            connection.execute(text(f"DELETE FROM {table} WHERE item NOT IN (" + ", ".join(f"'{i}'" for i in connues) + ")"))
        if "scorecessions" in tables:
            connection.execute(text("DELETE FROM scorecessions WHERE item = 'chevaux'"))  # ancien item brut
            for ancien, nouveau in {**EQUILIBRAGE_ITEMS, "montures": "chevaux", **EQUILIBRAGE_BRUTS}.items():
                connection.execute(text("UPDATE scorecessions SET item = :n WHERE item = :a"), {"n": nouveau, "a": ancien})
            connection.execute(text("DELETE FROM scorecessions WHERE item NOT IN (" + ", ".join(f"'{i}'" for i in connues) + ")"))

        # Réglages de la page admin
        if "scorereglages" in tables:
            connection.execute(text("DELETE FROM scorereglages WHERE cle NOT IN (" + ", ".join(f"'{c}'" for c in cat.REGLAGES)
                                    + ") OR cle = 'places_par_source'"))
        if "scorecataloguebatiments" in tables:
            connection.execute(text("DELETE FROM scorecataloguebatiments WHERE type IN ("
                                    + ", ".join(f"'{t}'" for t in EQUILIBRAGE_ANCIENS_TYPES) + ")"))
            for type_, definition in connection.execute(text("SELECT type, definition FROM scorecataloguebatiments")).all():
                try:
                    lue = json.loads(definition or "{}")
                except ValueError:
                    continue
                if lue.get("categorie") != "bonus" or lue.get("recettes"):
                    continue
                produit = EQUILIBRAGE_ITEMS.get(lue.get("item"), lue.get("item"))
                accepte = [EQUILIBRAGE_BRUTS.get(i, i) for i in lue.get("accepte") or [] if EQUILIBRAGE_BRUTS.get(i, i) in cat.ITEMS_BRUTS]
                lue.pop("accepte", None)
                lue.pop("item", None)
                lue.pop("sources_max", None)
                if produit and accepte:
                    lue["recettes"] = {produit: {cat.SEPARATEUR.join(accepte): 2}}
                connection.execute(text("UPDATE scorecataloguebatiments SET definition = :d WHERE type = :t"),
                                   {"d": json.dumps(lue, ensure_ascii=False), "t": type_})
        noter_migration(connection, nom)
    if a_faire:
        print(f"Migration terminée : {renommes} bâtiment(s) changé(s) de type, {len(retires)} supprimé(s).")

def retirer_dates_reelles_rp():
    """
    Dates réelles de 2026 dans des champs de date RP (2 janvier 2027) : le formulaire des magasins proposait la date du
    jour réel. Ces dates sont effacées (colonnes facultatives de type DateRpSQL), après sauvegarde de la base. Une seule
    fois (table migrationsfaites). À appeler après check_database_tables : toutes les colonnes doivent exister.
    Sans « rp.debut » dans la configuration, la date RP est la date réelle : rien n'est changé.
    """
    from sqlalchemy import inspect, text
    from ..core.date_rp import DateRpSQL
    from . import models

    nom = "dates_reelles_rp_2026"
    tables = set(inspect(engine).get_table_names())
    if "migrationsfaites" not in tables or migration_faite(nom) or not ((utils.CONFIG or {}).get("rp") or {}).get("debut"):
        return
    colonnes = [(table.name, colonne.name) for table in models.SQLModel.metadata.tables.values() if table.name in tables
                for colonne in table.columns if isinstance(colonne.type, DateRpSQL) and colonne.nullable]
    with engine.connect() as connection:
        a_effacer = [(t, c, n) for t, c in colonnes
                     if (n := connection.execute(text(f"SELECT COUNT(*) FROM {t} WHERE {c} LIKE '2026-%'")).scalar())]
    if a_effacer and backup_database("retrait des dates réelles de 2026 des champs RP") is None:
        print("Migration annulée : sans sauvegarde, les dates de 2026 sont gardées.")
        return
    with engine.begin() as connection:
        for t, c, _ in a_effacer:
            connection.execute(text(f"UPDATE {t} SET {c} = NULL WHERE {c} LIKE '2026-%'"))
        noter_migration(connection, nom)
    if a_effacer:
        print("Migration terminée : dates réelles de 2026 effacées (" + ", ".join(f"{t}.{c} : {n}" for t, c, n in a_effacer) + ").")

# Un tetra d'avant la frappe valait un diamant ; un diamant se frappe en 8 tetras de 8 petits tetras
PETITS_TETRAS_PAR_ANCIEN_TETRA = 8 * 8

def purger_sauvegardes():
    """Ne garde que les SAUVEGARDES_GARDEES sauvegardes automatiques les plus récentes, d'après la date de leur nom
    (copy2 conserve la date de la base, pas celle de la copie). Les autres fichiers ne sont jamais touchés."""
    from topazdevsdk import colors

    dossier, base = os.path.split(os.path.splitext(DATABASE_PATH)[0])
    motif = re.compile(re.escape(base) + r"\.backup-\d{4}-\d{2}-\d{2}_\d{6}\.db")
    try:
        sauvegardes = sorted(f for f in os.listdir(dossier or ".") if motif.fullmatch(f))
    except OSError as error:
        print(f"{colors.BColors.YELLOW}  ✗ Purge des sauvegardes impossible ({error}){colors.BColors.END}")
        return
    for fichier in sauvegardes[:-SAUVEGARDES_GARDEES]:
        try:
            os.remove(os.path.join(dossier, fichier))
            print(f"{colors.BColors.CYAN}  → Ancienne sauvegarde supprimée : {fichier}{colors.BColors.END}")
        except OSError as error:
            print(f"{colors.BColors.YELLOW}  ✗ Sauvegarde {fichier} non supprimée ({error}){colors.BColors.END}")


def backup_database(reason: str):
    """Copie le fichier SQLite avant la première modification de structure du démarrage.
    Renvoie le chemin de la sauvegarde, ou None si elle n'a pas pu être faite."""
    global _backup_path
    from topazdevsdk import colors

    if _backup_path is not None:
        return _backup_path
    if not os.path.exists(DATABASE_PATH):
        return None
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = f"{os.path.splitext(DATABASE_PATH)[0]}.backup-{stamp}.db"
    try:
        shutil.copy2(DATABASE_PATH, target)
    except Exception as error:
        print(f"{colors.BColors.RED}  ✗ Sauvegarde impossible ({error}) : aucune modification de colonne ne sera tentée{colors.BColors.END}")
        return None
    _backup_path = target
    print(f"{colors.BColors.CYAN}  → Sauvegarde avant {reason} : {target}{colors.BColors.END}")
    purger_sauvegardes()
    return target


def _rebuild_table(model_class, existing_columns, details: str):
    """Reconstruit une table d'après son modèle en conservant les valeurs des colonnes communes.
    C'est la seule façon, sous SQLite, de corriger un type ou une nullabilité sans perdre de données.
    En cas d'échec (une valeur NULL dans une colonne devenue NOT NULL, par exemple), la transaction
    est annulée et la table reste inchangée."""
    from topazdevsdk import colors
    from sqlalchemy import text, MetaData

    table_name = model_class.__tablename__
    if backup_database(f"correction de '{table_name}'") is None and os.path.exists(DATABASE_PATH):
        return False

    # Colonnes présentes à la fois dans le modèle et dans la table : seules celles-là sont recopiées
    columns = [col.name for col in model_class.__table__.columns if col.name in existing_columns]
    quoted = ", ".join(f'"{name}"' for name in columns)
    temp_name = f"{table_name}__rebuild"
    # Copie dans un registre à part, mais avec toutes les tables : sans elles, une clé étrangère (user_id → users)
    # ne trouve pas sa cible et la création échoue. La copie temporaire ne pollue pas le registre des modèles.
    registre = MetaData()
    for table in model_class.metadata.sorted_tables:
        table.to_metadata(registre)
    try:
        with engine.begin() as connection:
            connection.execute(text(f'DROP TABLE IF EXISTS "{temp_name}"'))
            # Index laissés sous le nom de la copie par une reconstruction d'avant : ils bloqueraient celle-ci
            for (index,) in connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE :motif"),
                                               {"motif": f"ix_{temp_name}_%"}).all():
                connection.execute(text(f'DROP INDEX "{index}"'))
            model_class.__table__.to_metadata(registre, name=temp_name).create(connection)
            connection.execute(text(f'INSERT INTO "{temp_name}" ({quoted}) SELECT {quoted} FROM "{table_name}"'))
            connection.execute(text(f'DROP TABLE "{table_name}"'))
            connection.execute(text(f'ALTER TABLE "{temp_name}" RENAME TO "{table_name}"'))
            # Les index de la copie gardent son nom après le renommage : ils reprennent celui du modèle
            for index in model_class.__table__.indexes:
                connection.execute(text(f'DROP INDEX IF EXISTS "{index.name.replace(table_name, temp_name, 1)}"'))
                index.create(connection)
    except Exception as error:
        print(f"{colors.BColors.RED}  ✗ Table '{table_name}' non corrigée ({details}) : {error}{colors.BColors.END}")
        print(f"{colors.BColors.YELLOW}    La table est inchangée et ses données intactes. Correction à faire à la main.{colors.BColors.END}")
        try:
            with engine.begin() as connection:
                connection.execute(text(f'DROP TABLE IF EXISTS "{temp_name}"'))
        except Exception:
            pass
        return False
    print(f"{colors.BColors.GREEN}  ✓ Table '{table_name}' reconstruite ({details}), valeurs conservées{colors.BColors.END}")
    return True


def check_database_tables():
    """
    Vérifie et met à jour la structure des tables par rapport aux modèles SQLModel
    Ajoute les nouvelles colonnes si elles sont manquantes
    Vérifie les types de données et signale les incohérences
    """
    from topazdevsdk import colors
    from sqlalchemy import inspect, text
    from . import models
    import inspect as inspect_module

    print(f"{colors.BColors.CYAN}Vérification de la structure des tables...{colors.BColors.END}")
    
    inspector = inspect(engine)
    existing_tables = inspector.get_table_names()
    
    # Découvrir dynamiquement tous les modèles SQLModel avec une table
    import inspect as inspect_module
    model_classes = [
        obj for name, obj in inspect_module.getmembers(models)
        if (inspect_module.isclass(obj) and 
            issubclass(obj, models.SQLModel) and 
            hasattr(obj, '__table__') and
            obj is not models.SQLModel)
    ]
    
    for model_class in model_classes:
        # Obtenir le nom de la table à partir du modèle SQLModel
        table_name = model_class.__tablename__
        print(f"{colors.BColors.YELLOW}  Vérification de la table '{table_name}'...{colors.BColors.END}")
        
        # Si la table n'existe pas encore, elle sera créée par SQLModel
        if table_name not in existing_tables:
            print(f"{colors.BColors.GREEN}  ✓ Table '{table_name}' sera créée{colors.BColors.END}")
            continue
        
        # Obtenir les colonnes existantes dans la base de données
        existing_columns = {col['name']: col for col in inspector.get_columns(table_name)}
        
        # Obtenir les colonnes du modèle SQLModel
        # SQLModel utilise __table__ pour accéder à la table SQLAlchemy
        model_table = model_class.__table__
        
        # Incohérences de type ou de nullabilité relevées sur cette table, corrigées après la boucle
        mismatched_columns = []

        # Vérifier et ajouter les colonnes manquantes et vérifier les types
        with engine.begin() as connection:
            for column in model_table.columns:
                column_name = column.name
                
                if column_name not in existing_columns:
                    # COLONNE MANQUANTE - L'ajouter
                    # Construire le type SQL
                    col_type = str(column.type.compile(engine.dialect))
                    
                    # Déterminer si la colonne accepte NULL
                    nullable = "NULL" if column.nullable else "NOT NULL"
                    
                    # Construire la clause DEFAULT si nécessaire
                    default_clause = ""
                    if column.default is not None:
                        if callable(column.default.arg):
                            default_clause = ""  # Les defaults callable (comme now()) sont gérés par la DB
                        else:
                            default_clause = f"DEFAULT {column.default.arg}"
                    
                    # Construire la requête ALTER TABLE
                    alter_stmt = f"ALTER TABLE {table_name} ADD COLUMN {column_name} {col_type} {nullable} {default_clause}".strip()
                    
                    try:
                        backup_database(f"ajout de '{column_name}' à '{table_name}'")
                        connection.execute(text(alter_stmt))
                        print(f"{colors.BColors.GREEN}  ✓ Colonne '{column_name}' ajoutée à '{table_name}'{colors.BColors.END}")
                    except Exception as e:
                        print(f"{colors.BColors.YELLOW}  ⚠ Impossible d'ajouter '{column_name}': {str(e)}{colors.BColors.END}")
                else:
                    # COLONNE EXISTE - Vérifier le type de données
                    existing_col = existing_columns[column_name]
                    expected_type = str(column.type.compile(engine.dialect)).upper()
                    actual_type = str(existing_col['type']).upper() if existing_col['type'] else 'UNKNOWN'
                    
                    # Normaliser les types pour la comparaison
                    expected_type_normalized = _normalize_sql_type(expected_type)
                    actual_type_normalized = _normalize_sql_type(actual_type)
                    
                    # Vérifier la nullabilité
                    expected_nullable = column.nullable
                    actual_nullable = existing_col['nullable']
                    
                    # Afficher les détails
                    if expected_type_normalized == actual_type_normalized and expected_nullable == actual_nullable:
                        print(f"{colors.BColors.GREEN}  ✓ Colonne '{column_name}' : {actual_type} (correct){colors.BColors.END}")
                    else:
                        mismatch_details = []
                        if expected_type_normalized != actual_type_normalized:
                            mismatch_details.append(f"type ({actual_type} vs {expected_type})")
                        if expected_nullable != actual_nullable:
                            nullable_str = "NULL" if actual_nullable else "NOT NULL"
                            expected_nullable_str = "NULL" if expected_nullable else "NOT NULL"
                            mismatch_details.append(f"nullable ({nullable_str} vs {expected_nullable_str})")
                        
                        details_str = ", ".join(mismatch_details)
                        print(f"{colors.BColors.RED}  ✗ Colonne '{column_name}' : incohérence détectée ({details_str}){colors.BColors.END}")
                        # La correction se fait après la boucle, par reconstruction de la table :
                        # supprimer puis recréer la colonne effacerait toutes ses valeurs.
                        mismatched_columns.append(f"{column_name} : {details_str}")

        # Correction des incohérences relevées : reconstruction de la table, valeurs conservées
        if mismatched_columns:
            print(f"{colors.BColors.YELLOW}  → Correction de '{table_name}' par reconstruction ({len(mismatched_columns)} colonne(s))...{colors.BColors.END}")
            _rebuild_table(model_class, existing_columns, "; ".join(mismatched_columns))

    if _backup_path:
        print(f"{colors.BColors.CYAN}Sauvegarde de la base avant correction : {_backup_path}{colors.BColors.END}")
    purger_sauvegardes()
    print(f"{colors.BColors.GREEN}Vérification des tables terminée{colors.BColors.END}")


def _normalize_sql_type(sql_type: str) -> str:
    """
    Normalise les types SQL pour la comparaison
    Exemple: VARCHAR(255) et VARCHAR sont considérés comme équivalents
    """
    # Supprimer les paramètres de type (VARCHAR(255) -> VARCHAR)
    base_type = sql_type.split('(')[0].strip().upper()
    
    # Créer des mappings d'équivalence
    type_equivalence = {
        'INT': ['INT', 'INTEGER'],
        'VARCHAR': ['VARCHAR', 'STRING', 'TEXT'],
        'BOOLEAN': ['BOOLEAN', 'BOOL'],
        'DATETIME': ['DATETIME', 'TIMESTAMP'],
    }
    
    # Trouver la catégorie équivalente
    for category, types in type_equivalence.items():
        if base_type in types:
            return category
    
    return base_type