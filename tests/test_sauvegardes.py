"""
Purge des sauvegardes automatiques de la base (db/database.py, purger_sauvegardes).

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_sauvegardes -v
"""
import os
import tempfile
import unittest
from unittest import mock

from api.db import database

AUTRES = ["base.db", "base.old.db", "base.backup-avant-essai.db", "autre.backup-2026-01-01_000000.db"]


class SauvegardesTest(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.dossier = dossier.name
        for nom, valeur in (("DATABASE_PATH", os.path.join(self.dossier, "base.db")), ("_backup_path", None)):
            patch = mock.patch.object(database, nom, valeur)
            patch.start()
            self.addCleanup(patch.stop)
        # La plus ancienne d'après son nom est écrite en dernier : la date du fichier ne compte pas
        self.noms = [f"base.backup-2026-12-{jour:02d}_120000.db" for jour in range(1, 9)]
        for nom in AUTRES + self.noms[::-1]:
            with open(os.path.join(self.dossier, nom), "w") as fichier:
                fichier.write(nom)

    def fichiers(self):
        return sorted(os.listdir(self.dossier))

    def test_garde_les_5_plus_recentes_et_les_autres_fichiers(self):
        database.purger_sauvegardes()
        self.assertEqual(self.fichiers(), sorted(AUTRES + self.noms[-5:]))

    def test_une_nouvelle_sauvegarde_remplace_la_plus_ancienne(self):
        nouvelle = os.path.basename(database.backup_database("essai"))
        self.assertEqual(self.fichiers(), sorted(AUTRES + self.noms[-4:] + [nouvelle]))

    def test_rien_n_est_supprime_si_la_copie_echoue(self):
        with mock.patch.object(database.shutil, "copy2", side_effect=OSError("disque plein")):
            self.assertIsNone(database.backup_database("essai"))
        self.assertEqual(self.fichiers(), sorted(AUTRES + self.noms))

    def test_une_suppression_impossible_ne_bloque_pas(self):
        with mock.patch.object(database.os, "remove", side_effect=OSError("refusé")):
            self.assertIsNotNone(database.backup_database("essai"))


if __name__ == "__main__":
    unittest.main()
