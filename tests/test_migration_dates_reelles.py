"""
Migration des dates réelles de 2026 saisies dans des champs de date RP (db/database.py, retirer_dates_reelles_rp).

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_migration_dates_reelles -v
"""
import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

from sqlmodel import Session, SQLModel, create_engine

from api.core import utils
from api.core.date_rp import lire_date_rp
from api.db import database, models

RP = {"rp": {"debut": "2026-11-14T14:00:00+01:00", "ans_par_semaine": 2}}


class MigrationDatesReellesTest(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier, chemin = dossier.name, os.path.join(dossier.name, "base.db")
        self.engine = create_engine(f"sqlite:///{chemin}")
        self.addCleanup(self.engine.dispose)
        SQLModel.metadata.create_all(self.engine)
        for nom, valeur in (("engine", self.engine), ("DATABASE_PATH", chemin), ("_backup_path", None)):
            patch = mock.patch.object(database, nom, valeur)
            patch.start()
            self.addCleanup(patch.stop)

    def ajouter(self, titre, date):
        with Session(self.engine) as db:
            civ = models.Civilisations(title=titre, date_founded=lire_date_rp(date))
            db.add(civ)
            db.commit()
            return civ.id

    def date(self, ID):
        with Session(self.engine) as db:
            return db.get(models.Civilisations, ID).date_founded

    def sauvegardes(self):
        return [f for f in os.listdir(self.dossier) if ".backup-" in f]

    def test_retire_2026_une_seule_fois(self):
        reelle, rp, negative = self.ajouter("a", "2026-12-04"), self.ajouter("b", "0012-03-01"), self.ajouter("c", "-2026-01-01")
        with Session(self.engine) as db:  # les dates vraiment réelles ne sont pas touchées
            db.add(models.ChroniquesFaits(title="f", date=dt.date(2026, 12, 4), date_rp=lire_date_rp("2026-12-04"), created_by=1))
            db.commit()
        with mock.patch.object(utils, "CONFIG", RP):
            database.retirer_dates_reelles_rp()
            self.assertIsNone(self.date(reelle))
            self.assertEqual(self.date(rp), dt.date(12, 3, 1))
            self.assertEqual(self.date(negative), lire_date_rp("-2026-01-01"))
            with Session(self.engine) as db:
                fait = db.get(models.ChroniquesFaits, 1)
                self.assertEqual((fait.date, fait.date_rp), (dt.date(2026, 12, 4), None))
            self.assertEqual(len(self.sauvegardes()), 1)
            plus_tard = self.ajouter("d", "2026-01-01")
            database.retirer_dates_reelles_rp()
            self.assertEqual(self.date(plus_tard), dt.date(2026, 1, 1))

    def test_sans_temporalite_rp_rien_ne_change(self):
        ID = self.ajouter("a", "2026-12-04")  # sans rp.debut, la date RP du jour est la date réelle
        with mock.patch.object(utils, "CONFIG", {}):
            database.retirer_dates_reelles_rp()
        self.assertEqual(self.date(ID), dt.date(2026, 12, 4))
        self.assertEqual(self.sauvegardes(), [])


if __name__ == "__main__":
    unittest.main()
