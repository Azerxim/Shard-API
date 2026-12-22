"""
Tests de l'administration du catalogue du score RP (api/services/score_rp/admin.py) sur une base en mémoire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_score_rp_admin -v
"""
from fastapi import HTTPException

from api.db import models, schemas
from api.services import crud
from api.services.score_rp import catalogue
from tests.test_score_rp_api import BaseApi


class AdminCatalogueTest(BaseApi):

    def setUp(self):
        super().setUp()
        from sqlmodel import Session
        with Session(self.engine) as db:
            admin = models.Users(username="admin", email="admin@test", hashed_password="x", is_admin=True)
            db.add(admin)
            db.commit()
            self.ids["user_admin"] = admin.id

        def administrateur():
            if self.courant != "admin":
                raise HTTPException(status_code=403, detail="Access denied")
            with Session(self.engine) as db:
                return schemas.Users(**db.get(models.Users, self.ids["user_admin"]).model_dump())
        self.client.app.dependency_overrides[crud.secu_get_current_active_admin] = administrateur

    def tearDown(self):
        catalogue.appliquer_reglages([], [])  # le catalogue est partagé par tous les tests

    def declarer(self, type_, nom=None):
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": type_, "nom": nom})
        self.assertEqual(r.status_code, 200, r.text)
        return next(b["id"] for b in reversed(r.json()["batiments"]) if b["type"] == type_)

    def admin(self, methode, chemin, **kwargs):
        return getattr(self.en("admin"), methode)(f"/api/score-rp/admin/{chemin}", **kwargs)

    def type_admin(self, donnees, cle):
        return next(b for b in donnees["batiments"] if b["type"] == cle)

    def test_reserve_aux_administrateurs(self):
        self.assertEqual(self.en("modo").get("/api/score-rp/admin/catalogue").status_code, 403)
        r = self.admin("get", "catalogue")
        self.assertEqual(r.status_code, 200)
        forge = self.type_admin(r.json(), "forge")
        self.assertEqual((forge["origine"], forge["modifie"], forge["requis"]), ("code", False, False))
        self.assertTrue(self.type_admin(r.json(), "caserne")["requis"])  # renforcée par des items finis

    def test_ajouter_un_batiment(self):
        r = self.admin("post", "batiments", json={
            "type": "moulin", "label": "Moulin", "categorie": "bonus", "accepte": ["ble"], "item": "pain", "sources_max": 2})
        self.assertEqual(r.status_code, 200, r.text)
        moulin = self.type_admin(r.json(), "moulin")
        self.assertEqual((moulin["origine"], moulin["sources_max"]), ("ajoute", 2))
        # Visible de tous, déclarable, et limité à ses 2 sources
        self.assertIn("moulin", [b["type"] for b in self.en("chef").get("/api/score-rp/catalogue").json()["batiments"]])
        moulin_id = self.declarer("moulin", "Moulin du Val")
        champs = [self.declarer("champ", f"Champ {i}") for i in range(3)]
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{moulin_id}/sources", json={"sources": champs}).status_code, 400)
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{moulin_id}/sources", json={"sources": champs[:2]}).status_code, 200)

    def test_identifiant_et_champs_verifies(self):
        self.assertEqual(self.admin("post", "batiments", json={"type": "forge", "label": "X", "categorie": "civil"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "Moulin à eau", "label": "X", "categorie": "civil"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "moulin", "label": "Moulin", "categorie": "bonus", "accepte": ["ble"]}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "puits", "label": "Puits", "categorie": "source"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "salle", "label": "Salle", "categorie": "civil", "points": {"UC": -2}}).status_code, 400)

    def test_modifier_et_retablir(self):
        maison = self.declarer("maison", "Maison")
        r = self.admin("put", "batiments/maison", json={"label": "Chaumière", "points": {"UC": 8}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.type_admin(r.json(), "maison")["modifie"])
        score = self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertEqual(score["score"]["UC"], 8)
        self.assertEqual(next(b for b in score["batiments"] if b["id"] == maison)["label"], "Chaumière")
        # La catégorie ne change pas
        self.assertEqual(self.admin("put", "batiments/maison", json={"label": "Maison", "categorie": "militaire"}).status_code, 400)
        r = self.admin("post", "batiments/maison/retablir")
        self.assertEqual(self.type_admin(r.json(), "maison")["label"], "Maison")
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 5)

    def test_supprimer(self):
        self.assertEqual(self.admin("delete", "batiments/port").status_code, 400)       # nécessaire au code
        self.assertEqual(self.admin("delete", "batiments/caserne").status_code, 400)    # renforcée par des items
        self.declarer("tribunal", "Tribunal")
        r = self.admin("delete", "batiments/tribunal")
        self.assertEqual(r.status_code, 400)
        self.assertIn("déclaré 1 fois", r.json()["detail"])
        r = self.admin("delete", "batiments/ambassade")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("ambassade", [b["type"] for b in r.json()["batiments"]])
        self.assertEqual([b["type"] for b in r.json()["retires"]], ["ambassade"])
        self.assertEqual(self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "ambassade"}).status_code, 400)
        r = self.admin("post", "batiments/ambassade/retablir")
        self.assertIn("ambassade", [b["type"] for b in r.json()["batiments"]])
        # Un type ajouté disparaît tout à fait
        self.admin("post", "batiments", json={"type": "salle", "label": "Salle", "categorie": "civil", "points": {"UC": 2}})
        r = self.admin("delete", "batiments/salle")
        self.assertEqual((r.json()["retires"], "salle" in [b["type"] for b in r.json()["batiments"]]), ([], False))

    def test_taux(self):
        mine = self.declarer("mine", "Mine")
        forge = self.declarer("forge", "Forge")
        self.assertEqual(self.admin("put", "reglages", json={"valeurs": {"places_par_source": 0}}).status_code, 400)
        self.assertEqual(self.admin("put", "reglages", json={"valeurs": {"inconnu": 2}}).status_code, 400)
        r = self.admin("put", "reglages", json={"valeurs": {"places_par_source": 5, "items_bruts_max_par_bonus": 4}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({g["cle"]: g["valeur"] for g in r.json()["reglages"]}["places_par_source"], 5)
        constantes = self.en("chef").get("/api/score-rp/catalogue").json()["constantes"]
        self.assertEqual((constantes["places_par_source"], constantes["items_bruts_max_par_bonus"]), (5, 4))
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine] * 4})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == mine)["places_libres"], 1)
        # Taux propre à un type : il passe avant le taux général
        self.admin("put", "batiments/mine", json={"label": "Mine", "produit": ["minerai"], "places": 2})
        batiments = {b["id"]: b for b in self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["batiments"]}
        self.assertEqual((batiments[mine]["places"], batiments[mine]["places_libres"]), (2, 0))
        self.assertTrue(batiments[forge]["anomalies"])  # 4 places branchées pour 2 : signalé, rien de supprimé
        # Revenir à la valeur du code efface le réglage
        r = self.admin("put", "reglages", json={"valeurs": {"places_par_source": 3, "items_bruts_max_par_bonus": 4}})
        self.assertEqual({g["cle"]: g["valeur"] for g in r.json()["reglages"]}["places_par_source"], 3)


if __name__ == "__main__":
    import unittest
    unittest.main()
