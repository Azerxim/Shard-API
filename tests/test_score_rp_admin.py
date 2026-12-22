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
            "type": "moulin", "label": "Moulin", "categorie": "bonus", "recettes": {"pain": {"ble|patate": 1}}, "production_max": 2})
        self.assertEqual(r.status_code, 200, r.text)
        moulin = self.type_admin(r.json(), "moulin")
        self.assertEqual((moulin["origine"], moulin["production_max"], moulin["recettes"]), ("ajoute", 2, {"pain": {"ble|patate": 1}}))
        # Visible de tous, déclarable, et limité à 2 items produits
        self.assertIn("moulin", [b["type"] for b in self.en("chef").get("/api/score-rp/catalogue").json()["batiments"]])
        moulin_id = self.declarer("moulin", "Moulin du Val")
        self.declarer("champ", "Champ")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{moulin_id}/production", json={"productions": {"pain": 3}}).status_code, 400)
        r = self.en("chef").put(f"/api/score-rp/batiments/{moulin_id}/production", json={"productions": {"pain": 2}})
        self.assertEqual(r.status_code, 200, r.text)
        moulin = next(b for b in r.json()["batiments"] if b["id"] == moulin_id)
        self.assertEqual(moulin["produits"], 2)
        self.assertEqual(moulin["recettes"][0]["entrees"], [{"ingredient": "ble|patate", "label": "Blé ou Pomme de terre", "nombre": 1}])

    def test_identifiant_et_champs_verifies(self):
        self.assertEqual(self.admin("post", "batiments", json={"type": "forge", "label": "X", "categorie": "civil"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "Moulin à eau", "label": "X", "categorie": "civil"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "moulin", "label": "Moulin", "categorie": "bonus"}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "moulin", "label": "Moulin", "categorie": "bonus",
                                                               "recettes": {"pain": {"inconnu": 1}}}).status_code, 400)
        self.assertEqual(self.admin("post", "batiments", json={"type": "moulin", "label": "Moulin", "categorie": "bonus",
                                                               "recettes": {"savoir": {"ble": 1}}}).status_code, 400)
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
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 1)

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
        r = self.admin("put", "reglages", json={"valeurs": {"places_par_source": 8, "production_max": 4, "cout_civil": 0}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({g["cle"]: g["valeur"] for g in r.json()["reglages"]}["places_par_source"], 8)
        constantes = self.en("chef").get("/api/score-rp/catalogue").json()["constantes"]
        self.assertEqual((constantes["places_par_source"], constantes["production_max"], constantes["cout_civil"]), (8, 4, 0))
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 4}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == mine)["production"], {"fer": 8})
        self.assertEqual({i["item"]: i["libre"] for i in r.json()["inventaire"]["items"]}["fer"], 0)
        self.assertEqual(r.json()["score"]["UC"], 0)   # sources et ateliers ne prennent plus d'habitants
        # Taux propre à un type : il passe avant le taux général ; la forge produit ce qu'elle peut, rien n'est supprimé
        self.admin("put", "batiments/mine", json={"label": "Mine", "produit": ["fer", "or"], "places": 4})
        batiments = {b["id"]: b for b in self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["batiments"]}
        self.assertEqual(batiments[mine]["production"], {"fer": 4})
        self.assertEqual((batiments[forge]["quantite"], batiments[forge]["produits"], batiments[forge]["statut"]), (4, 2, "partielle"))
        # Revenir à la valeur du code efface le réglage
        r = self.admin("put", "reglages", json={"valeurs": {"places_par_source": 6, "production_max": 4, "cout_civil": 1}})
        self.assertEqual({g["cle"]: g["valeur"] for g in r.json()["reglages"]}["places_par_source"], 6)

    def test_emplacements_propres(self):
        maison = self.declarer("maison", "Maison")
        self.declarer("bibliotheque", "École")
        self.declarer("hopital", "Hospice")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{maison}/receptions", json={"items": ["savoir", "soins"]}).status_code, 400)
        r = self.admin("put", "batiments/maison", json={"label": "Maison", "points": {"UC": 1}, "emplacements": 2})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.en("chef").put(f"/api/score-rp/batiments/{maison}/receptions", json={"items": ["savoir", "soins"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == maison)["points"]["UC"], 1 + 2 * 2)

    def test_items_complexes(self):
        festin = {"item": "festin", "label": "Festin", "donne_a": ["maison", "immeuble"], "unite": "UC"}
        # Vérifications : identifiant libre, bâtiments receveurs, unité
        self.assertEqual(self.admin("post", "items", json={**festin, "item": "pain"}).status_code, 400)
        self.assertEqual(self.admin("post", "items", json={**festin, "donne_a": ["forge"]}).status_code, 400)
        self.assertEqual(self.admin("post", "items", json={**festin, "unite": "XX"}).status_code, 400)
        self.assertEqual(self.en("modo").post("/api/score-rp/admin/items", json=festin).status_code, 403)
        r = self.admin("post", "items", json=festin)
        self.assertEqual(r.status_code, 200, r.text)
        complexe = next(i for i in r.json()["items_complexes"] if i["item"] == "festin")
        self.assertEqual((complexe["origine"], complexe["produit_par"], complexe["utilise"]), ("ajoute", [], 0))
        self.assertEqual(self.admin("post", "items", json=festin).status_code, 400)   # déjà pris
        # Un atelier le produit avec sa recette (pain et rôti) ; l'immeuble le reçoit à +2
        r = self.admin("post", "batiments", json={"type": "cuisine", "label": "Cuisine", "categorie": "bonus",
                                                  "recettes": {"festin": {"pain": 1, "roti": 1}}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(i for i in r.json()["items_complexes"] if i["item"] == "festin")["produit_par"], ["cuisine"])
        catalogue_public = self.en("chef").get("/api/score-rp/catalogue").json()
        self.assertIn("festin", [i["item"] for i in catalogue_public["items_complexes"]])
        self.declarer("champ", "Champ")
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "paturage", "animaux": {"cochons": 4}})
        self.assertEqual(r.status_code, 200, r.text)
        ids = {t: self.declarer(t, t.capitalize()) for t in ("boulangerie", "boucherie")}
        cuisine = self.declarer("cuisine", "Cuisine")
        immeuble = self.declarer("immeuble", "Immeuble")
        for t, item in (("boulangerie", "pain"), ("boucherie", "roti")):
            self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{ids[t]}/production", json={"productions": {item: 1}}).status_code, 200)
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{cuisine}/production", json={"productions": {"festin": 1}}).status_code, 200)
        r = self.en("chef").put(f"/api/score-rp/batiments/{immeuble}/receptions", json={"items": ["festin"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == immeuble)["points"]["UC"], 3 + catalogue.POINTS_PAR_ITEM_COMPLEXE)
        # Produit et utilisé : il ne se supprime pas ; un item complexe des règles non plus
        r = self.admin("delete", "items/festin")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Cuisine", r.json()["detail"])
        self.assertEqual(self.admin("delete", "items/inconnu").status_code, 404)
        self.assertEqual(self.admin("delete", "items/bijoux").status_code, 400)
        # Modifié : le nom change pour tous
        r = self.admin("put", "items/festin", json={**festin, "label": "Grand festin"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(i for i in r.json()["items_complexes"] if i["item"] == "festin")["label"], "Grand festin")

    def item_admin(self, donnees, cle):
        return next(i for g in ("bruts", "finis", "complexes") for i in donnees[f"items_{g}"] if i["item"] == cle)

    def test_items_bruts_et_finis(self):
        # Un brut n'a qu'un nom ; un fini a ses receveurs et son unité
        self.assertEqual(self.admin("post", "items", json={"item": "olive", "label": "Olive", "genre": "autre"}).status_code, 400)
        self.assertEqual(self.admin("post", "items", json={"item": "ble", "label": "Blé", "genre": "brut"}).status_code, 400)
        self.assertEqual(self.admin("post", "items", json={"item": "huile", "label": "Huile", "genre": "fini"}).status_code, 400)
        r = self.admin("post", "items", json={"item": "olive", "label": "Olive", "genre": "brut"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin("post", "items", json={"item": "huile", "label": "Huile", "genre": "fini", "donne_a": ["maison"], "unite": "UC"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((self.item_admin(r.json(), "olive")["produit_par"], self.item_admin(r.json(), "huile")["points"]), ([], 1))
        # Produits par une source et un atelier ajoutés, reçus par une maison
        r = self.admin("post", "batiments", json={"type": "oliveraie", "label": "Oliveraie", "categorie": "source", "produit": ["olive"]})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin("post", "batiments", json={"type": "pressoir", "label": "Pressoir", "categorie": "bonus", "recettes": {"huile": {"olive": 2}}})
        self.assertEqual(r.status_code, 200, r.text)
        olive = self.item_admin(r.json(), "olive")
        self.assertEqual((olive["produit_par"], olive["ingredient_de"]), (["oliveraie"], ["pressoir"]))
        self.declarer("oliveraie")
        pressoir, maison = self.declarer("pressoir"), self.declarer("maison")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{pressoir}/production", json={"productions": {"huile": 1}}).status_code, 200)
        r = self.en("chef").put(f"/api/score-rp/batiments/{maison}/receptions", json={"items": ["huile"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == maison)["points"]["UC"], 2)
        # Tant qu'ils servent, ils ne se suppriment pas ; le genre ne change pas
        self.assertIn("Oliveraie", self.admin("delete", "items/olive").json()["detail"])
        self.assertIn("Pressoir", self.admin("delete", "items/huile").json()["detail"])
        self.assertEqual(self.admin("put", "items/olive", json={"label": "Olive", "genre": "fini"}).status_code, 400)

    def test_ingredient_non_supprimable(self):
        self.admin("post", "items", json={"item": "olive", "label": "Olive", "genre": "brut"})
        self.admin("post", "batiments", json={"type": "pressoir", "label": "Pressoir", "categorie": "bonus", "recettes": {"pain": {"ble|olive": 2}}})
        r = self.admin("delete", "items/olive")
        self.assertEqual(r.status_code, 400)
        self.assertIn("ingrédient de : Pressoir", r.json()["detail"])
        self.assertEqual(self.admin("delete", "batiments/pressoir").status_code, 200)
        r = self.admin("delete", "items/olive")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("olive", [i["item"] for i in r.json()["items_bruts"]])

    def test_modifier_et_retablir_un_item(self):
        maison = self.declarer("maison")
        self.declarer("bibliotheque")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{maison}/receptions", json={"items": ["savoir"]}).status_code, 200)
        uc = lambda: self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"]
        self.assertEqual(uc(), 3)
        # Le savoir reste sans source (+2) ; la maison ne le reçoit plus
        r = self.admin("put", "items/savoir", json={"label": "Érudition", "donne_a": ["immeuble"], "unite": "UC"})
        self.assertEqual(r.status_code, 200, r.text)
        savoir = self.item_admin(r.json(), "savoir")
        self.assertEqual((savoir["label"], savoir["sans_source"], savoir["modifie"], savoir["points"]), ("Érudition", True, True, 2))
        self.assertEqual(uc(), 1)
        self.assertEqual(self.admin("delete", "items/savoir").status_code, 400)
        r = self.admin("post", "items/savoir/retablir")
        self.assertEqual((self.item_admin(r.json(), "savoir")["label"], self.item_admin(r.json(), "savoir")["modifie"]), ("Savoir", False))
        self.assertEqual(uc(), 3)
        self.assertEqual(self.admin("post", "items/inconnu/retablir").status_code, 400)
        r = self.admin("put", "items/ble", json={"label": "Froment"})
        self.assertEqual(self.item_admin(r.json(), "ble")["label"], "Froment")

    def test_productions_du_paturage(self):
        corps = {"label": "Pâturage"}
        self.assertEqual(self.admin("put", "batiments/paturage", json={**corps, "especes": {"poules": []}}).status_code, 400)
        self.assertEqual(self.admin("put", "batiments/paturage", json={**corps, "especes": {"lamas": ["laine"]}}).status_code, 400)
        r = self.admin("put", "batiments/paturage", json={**corps, "especes": {"cochons": ["viande", "cuir"]}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.type_admin(r.json(), "paturage")["especes"]["cochons"], ["viande", "cuir"])
        self.assertIn("paturage", self.item_admin(r.json(), "cuir")["produit_par"])
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "paturage", "animaux": {"cochons": 4}})
        paturage = r.json()["batiments"][-1]["id"]
        r = self.en("chef").put(f"/api/score-rp/batiments/{paturage}/production", json={"item": "cuir"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.admin("post", "batiments/paturage/retablir")
        self.assertEqual(self.type_admin(r.json(), "paturage")["especes"]["cochons"], ["viande"])


if __name__ == "__main__":
    import unittest
    unittest.main()
