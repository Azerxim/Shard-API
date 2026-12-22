"""
Migrations du système de production (db/database.py, docs/PLAN_PRODUCTION.md lots 2 et 4) sur une base SQLite
temporaire qui a encore l'ancien modèle (tables scorealimentations et scoreitems, colonne batiment_id des cessions) :
- passer_au_systeme_de_production : anciennes liaisons vidées, jardin de simples renommé, une seule fois ;
- supprimer_anciennes_liaisons : anciennes tables et colonne supprimées, index aux bons noms, reprise si besoin.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_migration_production -v
"""
import json
import os
import tempfile
import unittest

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, create_engine, select

from api.db import database, models

ANCIENNES_TABLES = [
    "CREATE TABLE scorealimentations (id INTEGER PRIMARY KEY, source_id INTEGER, bonus_id INTEGER, item VARCHAR, "
    "cession_id INTEGER, created_at DATETIME)",
    "CREATE TABLE scoreitems (id INTEGER PRIMARY KEY, producteur_id INTEGER, receveur_id INTEGER, cession_id INTEGER, "
    "created_at DATETIME)",
    "ALTER TABLE scorecessions ADD COLUMN batiment_id INTEGER",
]


class MigrationsProductionTest(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        chemin = os.path.join(self.dossier.name, "base.db")
        self.engine = create_engine(f"sqlite:///{chemin}")
        SQLModel.metadata.create_all(self.engine)
        self.anciens = (database.engine, database.DATABASE_PATH, database._backup_path)
        database.engine, database.DATABASE_PATH, database._backup_path = self.engine, chemin, None
        with Session(self.engine) as db:
            civ, autre = models.Civilisations(title="Civ"), models.Civilisations(title="Autre")
            db.add_all([civ, autre])
            db.commit()
            ville = models.Villes(title="Ville", civilisation_id=civ.id)
            db.add(ville)
            db.commit()
            jardin = models.ScoreBatiments(ville_id=ville.id, type="jardin_simples", nom="Jardin")
            encens = models.ScoreBatiments(ville_id=ville.id, type="atelier_encens", nom="Encens")
            db.add_all([jardin, encens])
            db.add(models.ScoreCatalogueBatiments(type="jardin_simples", definition=json.dumps(
                {"label": "Jardin de simples", "categorie": "source", "produit": ["simples"]})))
            db.add(models.ScoreCatalogueBatiments(type="herboristerie", definition=json.dumps(
                {"label": "Herboristerie", "categorie": "bonus", "accepte": ["simples"], "item": "encens"})))
            db.commit()
            self.ids = {"civ": civ.id, "autre": autre.id, "ville": ville.id, "jardin": jardin.id, "encens": encens.id}
        with self.engine.begin() as connection:
            for requete in ANCIENNES_TABLES:
                connection.execute(text(requete))
            connection.execute(text("INSERT INTO scorealimentations (source_id, bonus_id, item) VALUES (:s, :b, 'simples')"),
                               {"s": self.ids["jardin"], "b": self.ids["encens"]})
            connection.execute(text("INSERT INTO scoreitems (producteur_id, receveur_id) VALUES (:p, :p)"), {"p": self.ids["encens"]})
            connection.execute(text("INSERT INTO scorecessions (cedant_id, acheteur_id, batiment_id, nombre, status, created_at) "
                                    "VALUES (:c, :a, :b, 1, 'active', '2026-12-01')"),
                               {"c": self.ids["civ"], "a": self.ids["autre"], "b": self.ids["jardin"]})

    def tearDown(self):
        database.engine, database.DATABASE_PATH, database._backup_path = self.anciens
        self.engine.dispose()
        self.dossier.cleanup()

    def compter(self, table):
        with self.engine.connect() as connection:
            return connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()

    def test_passer_au_systeme_de_production(self):
        database.passer_au_systeme_de_production()
        self.assertEqual((self.compter("scorealimentations"), self.compter("scoreitems"), self.compter("scorecessions")), (0, 0, 0))
        with Session(self.engine) as db:
            self.assertEqual(len(db.exec(select(models.ScoreBatiments)).all()), 2)  # les bâtiments restent
            self.assertEqual(db.get(models.ScoreBatiments, self.ids["jardin"]).type, "jardin_herbes")
            self.assertIsNone(db.get(models.ScoreCatalogueBatiments, "jardin_simples"))
            jardin = json.loads(db.get(models.ScoreCatalogueBatiments, "jardin_herbes").definition)
            self.assertEqual((jardin["label"], jardin["produit"]), ("Jardin d'herbes", ["herbes"]))
            self.assertEqual(json.loads(db.get(models.ScoreCatalogueBatiments, "herboristerie").definition)["accepte"], ["herbes"])
        self.assertTrue(database.migration_faite("systeme_production"))
        self.assertIsNotNone(database._backup_path)  # sauvegarde avant de supprimer

    def test_une_seule_fois(self):
        database.passer_au_systeme_de_production()
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO scorealimentations (source_id, bonus_id, item) VALUES (1, 2, 'herbes')"))
        database.passer_au_systeme_de_production()
        self.assertEqual(self.compter("scorealimentations"), 1)
        self.assertEqual(self.compter("migrationsfaites"), 1)

    def test_supprimer_anciennes_liaisons(self):
        database.passer_au_systeme_de_production()
        database.supprimer_anciennes_liaisons()
        inspecteur = inspect(self.engine)
        self.assertFalse({"scorealimentations", "scoreitems"} & set(inspecteur.get_table_names()))
        self.assertNotIn("batiment_id", {c["name"] for c in inspecteur.get_columns("scorecessions")})
        self.assertEqual(sorted(i["name"] for i in inspecteur.get_indexes("scorecessions")),
                         ["ix_scorecessions_acheteur_id", "ix_scorecessions_cedant_id"])
        self.assertTrue(database.migration_faite("suppression_liaisons"))
        database.supprimer_anciennes_liaisons()  # plus rien à faire
        self.assertEqual(self.compter("migrationsfaites"), 2)

    def test_reconstruction_deux_fois(self):
        # Une table reconstruite une fois se reconstruit encore (les index ne gardent pas le nom de la copie)
        database.supprimer_anciennes_liaisons()
        colonnes = {c["name"]: c for c in inspect(self.engine).get_columns("scorecessions")}
        self.assertTrue(database._rebuild_table(models.ScoreCessions, colonnes, "test"))
        self.assertEqual(sorted(i["name"] for i in inspect(self.engine).get_indexes("scorecessions")),
                         ["ix_scorecessions_acheteur_id", "ix_scorecessions_cedant_id"])

    def test_cessions_d_items_gardees(self):
        with Session(self.engine) as db:
            db.add(models.ScoreCessions(cedant_id=self.ids["civ"], acheteur_id=self.ids["autre"], item="pain", nombre=2,
                                        cedant_ville_id=self.ids["ville"], acheteur_ville_id=self.ids["ville"]))
            db.commit()
        database.supprimer_anciennes_liaisons()
        with Session(self.engine) as db:
            self.assertEqual([c.item for c in db.exec(select(models.ScoreCessions)).all()], ["pain"])


if __name__ == "__main__":
    unittest.main()
