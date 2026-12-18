"""
Tests des routes du score RP (api/routes/score_rp.py, api/services/score_rp/service.py) sur une base en mémoire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_score_rp_api -v
"""
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from api.db import models, schemas
from api.db.database import get_db
from api.routes.score_rp import router
from api.services import crud


class ScoreRpApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        SQLModel.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            def user(nom, **droits):
                u = models.Users(username=nom, email=f"{nom}@test", hashed_password="x", **droits)
                db.add(u)
                return u
            self.users = {nom: user(nom) for nom in ("chef", "membre", "inconnu")}
            self.users["modo"] = user("modo", is_moderateur=True)
            civ, autre = models.Civilisations(title="Aube", is_public=True), models.Civilisations(title="Crépuscule", is_public=True)
            db.add_all([civ, autre])
            db.commit()
            ville = models.Villes(title="Val", civilisation_id=civ.id, is_public=True)
            privee = models.Villes(title="Secrète", civilisation_id=civ.id, is_public=False)
            etrangere = models.Villes(title="Nuit", civilisation_id=autre.id, is_public=True)
            religion = models.Religions(title="Aurore", is_public=True)
            db.add_all([ville, privee, etrangere, religion])
            db.commit()
            db.add_all([
                models.CivilisationMembers(user_id=self.users["chef"].id, civilisation_id=civ.id, role="Fondateur"),
                models.CivilisationMembers(user_id=self.users["membre"].id, civilisation_id=civ.id, role="Membre"),
            ])
            db.commit()
            self.ids = {"civ": civ.id, "ville": ville.id, "privee": privee.id, "etrangere": etrangere.id, "religion": religion.id}
            self.ids.update({f"user_{nom}": u.id for nom, u in self.users.items()})

        app = FastAPI()
        app.include_router(router)

        def db_test():
            with Session(self.engine) as db:
                yield db
        self.courant = None

        def utilisateur():
            if self.courant is None:
                return None
            with Session(self.engine) as db:
                u = db.get(models.Users, self.ids[f"user_{self.courant}"])
                return schemas.Users(**u.model_dump())
        app.dependency_overrides[get_db] = db_test
        app.dependency_overrides[crud.secu_get_current_active_user] = utilisateur
        app.dependency_overrides[crud.secu_get_current_user_optional] = utilisateur
        self.client = TestClient(app)

    def en(self, nom):
        self.courant = nom
        return self.client

    def declarer(self, type_, nom=None, ville=None, **champs):
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": ville or self.ids["ville"], "type": type_, "nom": nom or type_, **champs})
        self.assertEqual(r.status_code, 200, r.text)
        return next(b for b in reversed(r.json()["batiments"]) if b["nom"] == (nom or type_))["id"], r.json()

    # --- Droits et visibilité ---

    def test_seuls_les_dirigeants_et_les_moderateurs_declarent(self):
        corps = {"ville_id": self.ids["ville"], "type": "caserne", "nom": "Caserne"}
        self.assertEqual(self.en("membre").post("/api/score-rp/batiments", json=corps).status_code, 403)
        self.assertEqual(self.en("inconnu").post("/api/score-rp/batiments", json=corps).status_code, 403)
        self.assertEqual(self.en("modo").post("/api/score-rp/batiments", json=corps).status_code, 200)
        self.assertEqual(self.en("chef").post("/api/score-rp/batiments", json=corps).status_code, 200)

    def test_details_reserves_aux_membres(self):
        self.declarer("caserne")
        public = self.en(None).get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertFalse(public["details"])
        self.assertFalse(public["peut_modifier"])
        self.assertNotIn("inventaire", public)
        self.assertEqual(public["score"]["UM"], 5)
        membre = self.en("membre").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertTrue(membre["details"])
        self.assertFalse(membre["peut_modifier"])
        self.assertTrue(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["peut_modifier"])

    def test_ville_privee(self):
        self.assertEqual(self.en(None).get(f"/api/score-rp/ville/{self.ids['privee']}").status_code, 404)
        self.assertEqual(self.en("membre").get(f"/api/score-rp/ville/{self.ids['privee']}").status_code, 200)

    # --- Déclaration ---

    def test_champs_requis(self):
        client = self.en("chef")
        base = {"ville_id": self.ids["ville"], "nom": "X"}
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "logement"}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "temple"}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "paturage", "animaux": {"vaches": 3}}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "inconnu"}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "caserne", "nom": "  "}).status_code, 400)
        r = client.post("/api/score-rp/batiments", json={**base, "type": "logement", "lits": 6, "religion_id": self.ids["religion"]})
        self.assertEqual(r.status_code, 200)
        immeuble = r.json()["batiments"][0]
        self.assertEqual(immeuble["label"], "Immeuble")
        self.assertIsNone(immeuble["religion"])  # champ sans objet pour un logement : ignoré

    def test_limite_refusee(self):
        self.declarer("forteresse", "Fort 1")
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "forteresse", "nom": "Fort 2"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("un seul par ville", r.json()["detail"])

    def test_chaine_complete(self):
        mine1, _ = self.declarer("mine", "Mine 1")
        mine2, _ = self.declarer("mine", "Mine 2")
        forge, _ = self.declarer("forge", "Forge")
        caserne, _ = self.declarer("caserne", "Caserne")
        client = self.en("chef")
        r = client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine1, mine2]})
        self.assertEqual(r.status_code, 200, r.text)
        r = client.put(f"/api/score-rp/batiments/{forge}/items", json={"receveurs": [{"receveur_id": caserne, "nombre": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        donnees = r.json()
        self.assertEqual(donnees["score"]["UM"], 9)
        forge_infos = next(b for b in donnees["batiments"] if b["id"] == forge)
        self.assertEqual(forge_infos["sources"], [mine1, mine2])
        self.assertEqual(forge_infos["items"], [{"receveur_id": caserne, "nombre": 2, "points": 4}])
        # Trop d'items pour la production : refusé
        r = client.put(f"/api/score-rp/batiments/{forge}/items", json={"receveurs": [{"receveur_id": caserne, "nombre": 3}]})
        self.assertEqual(r.status_code, 400)
        # Une source retirée : le dernier item donné part avec elle
        r = client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UM"], 7)
        # La dernière mine supprimée : plus aucun item
        r = client.delete(f"/api/score-rp/batiments/{mine1}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UM"], 5)

    def test_sources_d_une_autre_civilisation_refusees(self):
        forge, _ = self.declarer("forge")
        r = self.en("modo").post("/api/score-rp/batiments", json={"ville_id": self.ids["etrangere"], "type": "mine", "nom": "Mine étrangère"})
        mine = r.json()["batiments"][0]["id"]
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine]})
        self.assertEqual(r.status_code, 400)

    def test_paturage_qui_perd_des_animaux(self):
        paturage, _ = self.declarer("paturage", "Pré", animaux={"moutons": 6, "vaches": 4})
        tisserand, _ = self.declarer("tisserand", "Tisserand")
        tannerie, _ = self.declarer("tannerie", "Tannerie")
        maison, _ = self.declarer("logement", "Maison", lits=2)
        client = self.en("chef")
        self.assertEqual(client.put(f"/api/score-rp/batiments/{tisserand}/sources", json={"sources": [paturage]}).status_code, 200)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{tannerie}/sources", json={"sources": [paturage]}).status_code, 200)
        r = client.put(f"/api/score-rp/batiments/{tannerie}/items", json={"receveurs": [{"receveur_id": maison, "nombre": 1}]})
        self.assertEqual(r.json()["score"]["UC"], 7)
        # Plus de vaches : la tannerie perd sa source, et la maison son cuir
        r = client.put(f"/api/score-rp/batiments/{paturage}", json={"animaux": {"moutons": 6}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UC"], 5)
        tannerie_infos = next(b for b in r.json()["batiments"] if b["id"] == tannerie)
        self.assertEqual(tannerie_infos["sources"], [])

    def test_type_non_modifiable(self):
        # Le type n'est pas un champ modifiable : il est ignoré
        caserne, _ = self.declarer("caserne")
        r = self.en("chef").put(f"/api/score-rp/batiments/{caserne}", json={"type": "tour"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["batiments"][0]["type"], "caserne")

    def test_religion_et_historique(self):
        temple, donnees = self.declarer("temple", "Temple", religion_id=self.ids["religion"])
        self.assertEqual(donnees["score"]["religions"], [{"religion": {"id": self.ids["religion"], "title": "Aurore", "color": None, "icon": None}, "UR": 7}])
        self.en("chef").put(f"/api/score-rp/batiments/{temple}", json={"nom": "Grand temple"})
        with Session(self.engine) as db:
            entrees = db.exec(select(models.HistoriqueModifications).where(models.HistoriqueModifications.entity_type == "ville")).all()
        self.assertEqual(len(entrees), 1)  # création et renommage du même auteur fusionnés
        self.assertEqual(entrees[0].action, "batiments")
        self.assertIn("Grand temple", entrees[0].champs)

    def test_score_civilisation(self):
        self.declarer("logement", "Maison", lits=2)
        self.declarer("caserne", "Caserne privée", ville=self.ids["privee"])
        public = self.en(None).get(f"/api/score-rp/civilisation/{self.ids['civ']}").json()
        self.assertEqual([v["title"] for v in public["villes"]], ["Val"])
        self.assertEqual(public["total"]["UC"], 5)
        # La caserne de la ville privée compte dans le total, plafonnée à 75 % des UC de sa ville (aucune) : 0 UM
        self.assertEqual(public["total"]["UM"], 0)
        membre = self.en("membre").get(f"/api/score-rp/civilisation/{self.ids['civ']}").json()
        self.assertEqual(len(membre["villes"]), 2)

    # --- Lot 5 : population, religions, armée, capitale ---

    def test_population_et_religions_suivent_le_score(self):
        self.declarer("logement", "Maison", lits=8)                                  # 10 UC
        temple, _ = self.declarer("temple", "Temple", religion_id=self.ids["religion"])  # 7 UR
        with Session(self.engine) as db:
            self.assertEqual(db.get(models.Villes, self.ids["ville"]).population, 10)
            liens = db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == self.ids["ville"])).all()
            self.assertEqual([(l.religion_id, l.influence) for l in liens], [(self.ids["religion"], 100.0)])
            autre = models.Religions(title="Crépuscule", is_public=True)
            db.add(autre)
            db.commit()
            autre_id = autre.id
        self.declarer("chapelle", "Chapelle", religion_id=autre_id)                  # 2 UR → 7/9 et 2/9
        with Session(self.engine) as db:
            influences = {l.religion_id: l.influence for l in db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == self.ids["ville"])).all()}
        self.assertEqual(influences, {self.ids["religion"]: 77.8, autre_id: 22.2})
        self.en("chef").delete(f"/api/score-rp/batiments/{temple}")
        with Session(self.engine) as db:
            influences = {l.religion_id: l.influence for l in db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == self.ids["ville"])).all()}
        self.assertEqual(influences, {autre_id: 100.0})

    def test_synchroniser_tout_remplace_les_anciennes_valeurs(self):
        from api.services.score_rp import service
        with Session(self.engine) as db:
            ville = db.get(models.Villes, self.ids["ville"])
            ville.population = 250  # ancienne population mesurée par les lits
            db.add(ville)
            db.add(models.VillesReligions(ville_id=ville.id, religion_id=self.ids["religion"], influence=40))
            db.commit()
            service.synchroniser_tout(db)
            self.assertEqual(db.get(models.Villes, self.ids["ville"]).population, 0)
            self.assertEqual(db.exec(select(models.VillesReligions)).all(), [])

    def test_armee_d_une_ville(self):
        from api.services import crud_troupes
        self.declarer("logement", "Maison", lits=8)   # 10 UC
        self.declarer("forteresse", "Fort")           # 20 UM, plafonnées à 7,5
        with Session(self.engine) as db:
            levee = crud_troupes.levee_ville(db, db.get(models.Villes, self.ids["ville"]))
        self.assertEqual((levee["population"], levee["armee"], levee["disponibles"]), (10, 7, 7))

    def test_armees_publiques_pour_la_carte(self):
        self.declarer("logement", "Maison", lits=8)   # 10 UC
        self.declarer("caserne", "Caserne")           # 5 UM, sous le plafond de 7,5
        self.declarer("caserne", "Caserne cachée", ville=self.ids["privee"])
        reponse = self.client.get("/api/score-rp/armees")
        self.assertEqual(reponse.status_code, 200)
        armees = reponse.json()
        self.assertEqual(armees.get(str(self.ids["ville"])), 5)
        self.assertNotIn(str(self.ids["privee"]), armees)  # ville privée : jamais sur la carte

    def test_capitale_demande_un_hotel_de_ville(self):
        from fastapi import HTTPException

        class Modification:
            # Corps partiel d'une modification de ville : les champs absents valent None
            def __init__(self, **champs):
                self.__dict__.update(champs)

            def __getattr__(self, nom):
                return None
        with Session(self.engine) as db:
            chef = schemas.Users(**db.get(models.Users, self.ids["user_chef"]).model_dump())
            with self.assertRaises(HTTPException) as refus:
                crud.update_ville(db, chef, self.ids["ville"], Modification(is_capital=True))
            self.assertEqual(refus.exception.status_code, 400)
            with self.assertRaises(HTTPException):
                crud.create_ville(db, chef, schemas.VilleCreate(title="Neuve", civilisation_id=self.ids["civ"], dimension_id=1, x=0, z=0, is_capital=True))
        self.declarer("maison_conseil", "Conseil")
        with Session(self.engine) as db:
            chef = schemas.Users(**db.get(models.Users, self.ids["user_chef"]).model_dump())
            ville = crud.update_ville(db, chef, self.ids["ville"], Modification(is_capital=True))
            self.assertTrue(ville.is_capital)


if __name__ == "__main__":
    unittest.main()
