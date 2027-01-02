"""
Liste des personnages (services/crud_personnages.py) : nombre de requêtes constant, aperçu allégé ; paquet services/crud.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_crud_personnages_liste -v
"""
import ast
import pathlib
import re
import unittest

from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from api.db import models
from api.services import crud, crud_personnages

RACINE = pathlib.Path(__file__).parent.parent


class ListePersonnagesTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.requetes = 0
        event.listen(self.engine, "before_cursor_execute", self.compter)

    def compter(self, *_):
        self.requetes += 1

    def ajouter(self, nombre):
        for i in range(nombre):
            civ = models.Civilisations(title=f"Civ {i}", description="x" * 1000)
            maison = models.Maisons(title=f"Maison {i}", couleur="#112233")
            self.db.add_all([civ, maison])
            self.db.flush()
            p = models.Personnages(name=f"P{i:02}", civilisation_id=civ.id, maison_id=maison.id, description="h" * 900, description_longue="l" * 5000)
            self.db.add(p)
            self.db.flush()
            self.db.add_all([models.PersonnageMessages(personnage_id=p.id, journal_id=1, message_id=f"{i}-{n}", author_uid="1") for n in range(i)])
        self.db.commit()

    def mesurer(self):
        self.db.expire_all()
        self.requetes = 0
        return crud_personnages.list_personnages(self.db), self.requetes

    def test_requetes_constantes(self):
        self.ajouter(2)
        _, peu = self.mesurer()
        self.ajouter(15)
        fiches, beaucoup = self.mesurer()
        self.assertEqual(len(fiches), 17)
        self.assertEqual(peu, beaucoup)
        self.assertLessEqual(beaucoup, 10)

    def test_contenu_et_apercu(self):
        self.ajouter(3)
        self.db.add(models.Personnages(name="Seul", civilisation_id=999))  # civilisation disparue
        self.db.commit()
        fiches = crud_personnages.list_personnages(self.db)
        self.assertEqual([f["messages_count"] for f in fiches], [0, 1, 2, 0])
        self.assertEqual(fiches[1]["civilisation"]["title"], "Civ 1")
        self.assertEqual(fiches[1]["maison"]["couleur"], "#112233")
        self.assertIsNone(fiches[3]["civilisation"])
        self.assertEqual(len(fiches[0]["personnage"]["description_longue"]), 5000)
        apercu = crud_personnages.list_personnages(self.db, apercu=True)
        self.assertNotIn("description_longue", apercu[0]["personnage"])
        self.assertEqual(len(apercu[0]["personnage"]["description"]), crud_personnages.APERCU_DESCRIPTION)
        self.assertIsNone(apercu[3]["personnage"]["description"])


class PaquetCrudTest(unittest.TestCase):
    def test_noms_utilises_exposes(self):
        # « crud.nom » appelé n'importe où dans l'API doit exister dans le paquet
        absents = set()
        for fichier in (RACINE / "api").rglob("*.py"):
            for n in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "crud" and not hasattr(crud, n.attr):
                    absents.add(f"{fichier.name} : {n.attr}")
        self.assertEqual(absents, set())

    def test_sans_boucle(self):
        dossier = RACINE / "api/services/crud"
        imports = {f.stem: set(re.findall(r"^from \.(\w+) import", f.read_text(encoding="utf-8"), re.M)) for f in dossier.glob("*.py") if f.stem != "__init__"}
        self.assertEqual(imports["lectures"], set())
        while imports:
            libres = [m for m, requis in imports.items() if not requis & imports.keys()]
            self.assertTrue(libres, f"imports en boucle : {sorted(imports)}")
            for m in libres:
                del imports[m]


if __name__ == "__main__":
    unittest.main()
