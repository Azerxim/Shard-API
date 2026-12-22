"""
Tests de la description longue d'une maison noble (api/services/crud_descriptions.py).

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_descriptions_maisons -v
"""
import unittest

from sqlmodel import Session, select

from api.db import models
from api.routes import descriptions, lignees
from tests import test_score_rp_api


class DescriptionMaisonTest(test_score_rp_api.BaseApi):
    def setUp(self):
        super().setUp()
        for module in (descriptions, lignees):
            self.client.app.include_router(module.router)
        with Session(self.engine) as db:
            chef = models.Personnages(name="Odon", user_id=self.ids["user_membre"])
            db.add(chef)
            db.commit()
            maison = models.Maisons(title="Orval", description="Intro", chef_id=chef.id, created_by=self.ids["user_chef"])
            db.add(maison)
            db.commit()
            self.url = f"/api/descriptions/maison/{maison.id}"

    def test_droits(self):
        # Fondateur, joueur du chef et modérateur RP ; pas les autres
        for nom, code in (("chef", 200), ("membre", 200), ("modo", 200), ("inconnu", 403)):
            self.assertEqual(self.en(nom).put(self.url, json={"description_longue": f"Par {nom}"}).status_code, code, nom)
        self.assertEqual(self.en(None).get(self.url).json()["description_longue"], "Par modo")
        self.assertEqual(self.en("chef").put("/api/descriptions/maison/999", json={"description_longue": "x"}).status_code, 404)

    def test_introduction_intacte_et_pas_d_historique(self):
        self.en("chef").put(self.url, json={"description_longue": "Longue"})
        [maison] = self.en(None).get("/api/lignees/maisons").json()
        self.assertEqual(maison["description"], "Intro")
        self.assertNotIn("description_longue", maison)   # lue à part, avec la fiche
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.HistoriqueModifications)).all(), [])


if __name__ == "__main__":
    unittest.main()
