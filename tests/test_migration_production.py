"""
Migration du système de production (db/database.passer_au_systeme_de_production, docs/PLAN_PRODUCTION.md lot 2) :
anciennes liaisons supprimées, jardin de simples renommé, une seule fois. Sur une base SQLite temporaire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_migration_production -v
"""
import json
import os
import tempfile
import unittest

from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select

from api.db import database, models


class MigrationProductionTest(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        chemin = os.path.join(self.dossier.name, "base.db")
        self.engine = create_engine(f"sqlite:///{chemin}")
        SQLModel.metadata.create_all(self.engine)
        self.anciens = (database.engine, database.DATABASE_PATH, database._backup_path)
        database.engine, database.DATABASE_PATH, database._backup_path = self.engine, chemin, None
        with Session(self.engine) as db:
            civ = models.Civilisations(title="Civ")
            db.add(civ)
            db.commit()
            ville = models.Villes(title="Ville", civilisation_id=civ.id)
            db.add(ville)
            db.commit()
            jardin = models.ScoreBatiments(ville_id=ville.id, type="jardin_simples", nom="Jardin")
            encens = models.ScoreBatiments(ville_id=ville.id, type="atelier_encens", nom="Encens")
            temple = models.ScoreBatiments(ville_id=ville.id, type="temple", nom="Temple")
            db.add_all([jardin, encens, temple])
            db.commit()
            db.add(models.ScoreAlimentations(source_id=jardin.id, bonus_id=encens.id, item="simples"))
            db.add(models.ScoreItems(producteur_id=encens.id, receveur_id=temple.id))
            db.add(models.ScoreCatalogueBatiments(type="jardin_simples", definition=json.dumps(
                {"label": "Jardin de simples", "categorie": "source", "produit": ["simples"]})))
            db.add(models.ScoreCatalogueBatiments(type="herboristerie", definition=json.dumps(
                {"label": "Herboristerie", "categorie": "bonus", "accepte": ["simples"], "item": "encens"})))
            db.commit()
            self.batiments = (jardin.id, encens.id, temple.id)

    def tearDown(self):
        database.engine, database.DATABASE_PATH, database._backup_path = self.anciens
        self.engine.dispose()
        self.dossier.cleanup()

    def test_migration(self):
        database.passer_au_systeme_de_production()
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.ScoreAlimentations)).all(), [])
            self.assertEqual(db.exec(select(models.ScoreItems)).all(), [])
            self.assertEqual(len(db.exec(select(models.ScoreBatiments)).all()), 3)  # les bâtiments restent
            self.assertEqual(db.get(models.ScoreBatiments, self.batiments[0]).type, "jardin_herbes")
            self.assertIsNone(db.get(models.ScoreCatalogueBatiments, "jardin_simples"))
            jardin = json.loads(db.get(models.ScoreCatalogueBatiments, "jardin_herbes").definition)
            self.assertEqual((jardin["label"], jardin["produit"]), ("Jardin d'herbes", ["herbes"]))
            self.assertEqual(json.loads(db.get(models.ScoreCatalogueBatiments, "herboristerie").definition)["accepte"], ["herbes"])
        self.assertTrue(database.migration_faite("systeme_production"))
        self.assertIsNotNone(database._backup_path)  # sauvegarde avant de supprimer

    def test_une_seule_fois(self):
        database.passer_au_systeme_de_production()
        with Session(self.engine) as db:
            db.add(models.ScoreAlimentations(source_id=self.batiments[0], bonus_id=self.batiments[1], item="herbes"))
            db.commit()
        database.passer_au_systeme_de_production()
        with Session(self.engine) as db:
            self.assertEqual(len(db.exec(select(models.ScoreAlimentations)).all()), 1)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM migrationsfaites")).scalar(), 1)


if __name__ == "__main__":
    unittest.main()
