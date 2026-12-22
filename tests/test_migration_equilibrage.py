"""
Migration de l'équilibrage des Ouvrages Tempérance (db/database.py, appliquer_equilibrage_temperance) sur une base
SQLite temporaire qui a encore les bâtiments et items d'avant :
- types renommés (tour en caserne, temple en cathédrale, vignoble en champ de raisin…), types retirés supprimés avec ce
  qu'ils produisent et reçoivent ;
- items renommés ou supprimés dans les productions, réceptions et cessions ; répartitions des pâturages retirées ;
- réglages de la page admin des anciens bâtiments du code retirés, ateliers ajoutés convertis en recettes ;
- une seule fois, avec une sauvegarde avant.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_migration_equilibrage -v
"""
import json
import os
import tempfile
import unittest

from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select

from api.db import database, models


class MigrationEquilibrageTest(unittest.TestCase):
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
            b = {t: models.ScoreBatiments(ville_id=ville.id, type=t, nom=t)
                 for t in ("tour", "temple", "chapelle", "vignoble", "pressoir", "tannerie", "boucherie", "maison", "paturage")}
            db.add_all(b.values())
            db.commit()
            db.add_all([
                models.ScoreProductions(batiment_id=b["boucherie"].id, item="viande", quantite=2),
                models.ScoreProductions(batiment_id=b["pressoir"].id, item="vin", quantite=1),
                models.ScoreProductions(batiment_id=b["tannerie"].id, item="cuir", quantite=1),
                models.ScoreProductions(batiment_id=b["paturage"].id, item="betail", quantite=2),
                models.ScoreReceptions(receveur_id=b["maison"].id, item="viande"),
                models.ScoreReceptions(receveur_id=b["maison"].id, item="meubles"),
                models.ScoreReceptions(receveur_id=b["tour"].id, item="arcs"),
                models.ScoreCessions(cedant_id=civ.id, acheteur_id=autre.id, item="minerai", nombre=2,
                                     cedant_ville_id=ville.id, acheteur_ville_id=ville.id),
                models.ScoreCessions(cedant_id=civ.id, acheteur_id=autre.id, item="encens", nombre=1,
                                     cedant_ville_id=ville.id, acheteur_ville_id=ville.id),
                models.ScoreCatalogueBatiments(type="maison", definition=json.dumps({"label": "Maison", "categorie": "civil", "points": {"UC": 5}})),
                models.ScoreCatalogueBatiments(type="moulin", definition=json.dumps(
                    {"label": "Moulin", "categorie": "bonus", "accepte": ["ble"], "item": "pain", "production_max": 2})),
                models.ScoreReglages(cle="places_par_source", valeur=3),
                models.ScoreReglages(cle="items_bruts_max_par_bonus", valeur=4),
                models.ScoreReglages(cle="production_max", valeur=3),
            ])
            db.commit()
            self.ids = {t: x.id for t, x in b.items()}

    def tearDown(self):
        database.engine, database.DATABASE_PATH, database._backup_path = self.anciens
        self.engine.dispose()
        self.dossier.cleanup()

    def test_equilibrage(self):
        database.appliquer_equilibrage_temperance()
        with Session(self.engine) as db:
            types = {b.id: b.type for b in db.exec(select(models.ScoreBatiments)).all()}
            self.assertEqual(types, {self.ids["tour"]: "caserne", self.ids["temple"]: "cathedrale", self.ids["chapelle"]: "eglise",
                                     self.ids["vignoble"]: "champ", self.ids["pressoir"]: "taverne", self.ids["boucherie"]: "boucherie",
                                     self.ids["maison"]: "maison", self.ids["paturage"]: "paturage"})   # la tannerie est supprimée
            productions = {(p.batiment_id, p.item, p.quantite) for p in db.exec(select(models.ScoreProductions)).all()}
            self.assertEqual(productions, {(self.ids["boucherie"], "roti", 2), (self.ids["pressoir"], "vin", 1),
                                           (self.ids["vignoble"], "raisin", 6)})   # la répartition du pâturage est retirée
            receptions = {(r.receveur_id, r.item) for r in db.exec(select(models.ScoreReceptions)).all()}
            self.assertEqual(receptions, {(self.ids["maison"], "roti"), (self.ids["tour"], "arc")})
            self.assertEqual([c.item for c in db.exec(select(models.ScoreCessions)).all()], ["fer"])
            self.assertIsNone(db.get(models.ScoreCatalogueBatiments, "maison"))   # l'ancienne valeur du code ne vaut plus
            moulin = json.loads(db.get(models.ScoreCatalogueBatiments, "moulin").definition)
            self.assertEqual((moulin["recettes"], moulin["production_max"], "accepte" in moulin), ({"pain": {"ble": 2}}, 2, False))
            self.assertEqual({r.cle: r.valeur for r in db.exec(select(models.ScoreReglages)).all()}, {"production_max": 3})
        self.assertTrue(database.migration_faite("equilibrage_temperance"))
        self.assertIsNotNone(database._backup_path)

    def test_une_seule_fois(self):
        database.appliquer_equilibrage_temperance()
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE scorebatiments SET type = 'tour' WHERE id = :i"), {"i": self.ids["maison"]})
        database.appliquer_equilibrage_temperance()
        with Session(self.engine) as db:
            self.assertEqual(db.get(models.ScoreBatiments, self.ids["maison"]).type, "tour")
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM migrationsfaites")).scalar(), 1)


if __name__ == "__main__":
    unittest.main()
