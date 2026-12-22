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
from api.services.score_rp import catalogue
from api.services import crud


class BaseApi(unittest.TestCase):
    """Base en mémoire : deux civilisations, trois villes, un dirigeant, un membre, un modérateur RP."""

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

class ScoreRpApiTest(BaseApi):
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
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "temple"}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "paturage", "animaux": {"vaches": 3}}).status_code, 400)
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "inconnu"}).status_code, 400)
        r = client.post("/api/score-rp/batiments", json={**base, "type": "immeuble", "religion_id": self.ids["religion"]})
        self.assertEqual(r.status_code, 200)
        immeuble = r.json()["batiments"][0]
        self.assertEqual(immeuble["label"], "Immeuble")
        self.assertIsNone(immeuble["religion"])  # champ sans objet pour un logement : ignoré

    def test_nom_facultatif(self):
        client = self.en("chef")
        for nom in ("  ", None):
            r = client.post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "caserne", "nom": nom})
            self.assertEqual(r.status_code, 200)
        self.assertEqual([b["nom"] for b in r.json()["batiments"]], ["Caserne", "Caserne"])  # le libellé du type
        caserne = r.json()["batiments"][0]["id"]
        r = client.put(f"/api/score-rp/batiments/{caserne}", json={"nom": ""})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["batiments"][0]["nom"], "Caserne")

    def test_meme_source_plusieurs_fois(self):
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        client = self.en("chef")
        r = client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine, mine]})
        self.assertEqual(r.status_code, 200, r.text)
        par_id = {b["id"]: b for b in r.json()["batiments"]}
        self.assertEqual(par_id[forge]["sources"], [mine, mine])
        self.assertEqual(par_id[mine]["places_libres"], 1)
        # Une place de moins : il en reste une
        r = client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine]})
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == forge)["sources"], [mine])
        # Pas plus que les places de la source
        autre, _ = self.declarer("forge", "Forge 2")
        client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine, mine]})
        self.assertEqual(client.put(f"/api/score-rp/batiments/{autre}/sources", json={"sources": [mine, mine]}).status_code, 400)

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
        self.assertEqual(donnees["score"]["UM"], 7)
        forge_infos = next(b for b in donnees["batiments"] if b["id"] == forge)
        self.assertEqual(forge_infos["sources"], [mine1, mine2])
        self.assertEqual(forge_infos["items"], [{"receveur_id": caserne, "nombre": 2, "points": 2}])
        # Trop d'items pour la production : refusé
        r = client.put(f"/api/score-rp/batiments/{forge}/items", json={"receveurs": [{"receveur_id": caserne, "nombre": 3}]})
        self.assertEqual(r.status_code, 400)
        # Une source retirée : le dernier item donné part avec elle
        r = client.put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UM"], 6)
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
        maison, _ = self.declarer("maison", "Maison")
        client = self.en("chef")
        self.assertEqual(client.put(f"/api/score-rp/batiments/{tisserand}/sources", json={"sources": [paturage]}).status_code, 200)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{tannerie}/sources", json={"sources": [paturage]}).status_code, 200)
        r = client.put(f"/api/score-rp/batiments/{tannerie}/items", json={"receveurs": [{"receveur_id": maison, "nombre": 1}]})
        self.assertEqual(r.json()["score"]["UC"], 6)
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
        self.declarer("maison", "Maison")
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
        self.declarer("immeuble", "Maison")                                  # 10 UC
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
        self.declarer("immeuble", "Maison")   # 10 UC
        self.declarer("forteresse", "Fort")           # 20 UM, plafonnées à 7,5
        with Session(self.engine) as db:
            levee = crud_troupes.levee_ville(db, db.get(models.Villes, self.ids["ville"]))
        self.assertEqual((levee["population"], levee["armee"], levee["disponibles"]), (10, 7, 7))

    def test_armees_publiques_pour_la_carte(self):
        self.declarer("immeuble", "Maison")   # 10 UC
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


class ConnexionsApiTest(BaseApi):
    """Lot 6 : déclaration des routes et liaisons maritimes, proposition entre civilisations, coupure."""

    def setUp(self):
        super().setUp()
        with Session(self.engine) as db:
            voisin = models.Users(username="voisin", email="voisin@test", hashed_password="x")
            db.add(voisin)
            db.commit()
            nuit = db.get(models.Villes, self.ids["etrangere"])
            db.add(models.CivilisationMembers(user_id=voisin.id, civilisation_id=nuit.civilisation_id, role="Fondateur"))
            for cle, x in (("ville", 0), ("privee", 300), ("etrangere", 800)):
                v = db.get(models.Villes, self.ids[cle])
                v.x, v.z = x, 0
                db.add(v)
            db.commit()
            self.ids["user_voisin"] = voisin.id
            self.ids["autre"] = nuit.civilisation_id

    def relier(self, autre, qui="chef", depuis=None, **champs):
        corps = {"ville_id": depuis or self.ids["ville"], "autre_ville_id": self.ids[autre], "type": "route", "longueur": 300, **champs}
        return self.en(qui).post("/api/score-rp/connexions", json=corps)

    def connexion(self, reponse, autre):
        return next(c for c in reponse.json()["connexions"] if c["autre"]["id"] == self.ids[autre])

    def test_route_interne_reunit_les_villes(self):
        self.declarer("immeuble", "Maison")
        r = self.relier("privee")
        self.assertEqual(r.status_code, 200, r.text)
        c = self.connexion(r, "privee")
        self.assertEqual((c["status"], c["relie"], c["entre_civilisations"]), ("ouverte", True, False))
        self.assertEqual(sorted(v["id"] for v in r.json()["groupe"]["villes"]), sorted([self.ids["ville"], self.ids["privee"]]))
        self.assertEqual(self.relier("privee").status_code, 400)   # déjà reliées
        self.assertEqual(self.relier("privee", qui="membre").status_code, 403)

    def test_route_longue_demande_un_cartographe(self):
        r = self.relier("privee", longueur=900)
        self.assertEqual(r.status_code, 400)
        self.assertIn("cartographe", r.json()["detail"])
        self.assertEqual(self.relier("privee", longueur=900, relais=1).status_code, 200)

    def test_cartographe_necessaire_ne_se_supprime_pas(self):
        cartographe, _ = self.declarer("cartographe", "Cartes")
        self.assertEqual(self.relier("privee", longueur=900).status_code, 200)
        r = self.en("chef").delete(f"/api/score-rp/batiments/{cartographe}")
        self.assertEqual(r.status_code, 400)
        self.assertIn("cartographe", r.json()["detail"])

    def test_liaison_maritime_et_ports(self):
        corps = {"type": "maritime", "bateau_a": True}
        r = self.relier("privee", **corps)
        self.assertEqual(r.status_code, 400)
        self.assertIn("port", r.json()["detail"])
        port, _ = self.declarer("port", "Port")
        self.declarer("port", "Port du secret", ville=self.ids["privee"])
        self.assertEqual(self.relier("privee", type="maritime").status_code, 400)   # sans bateau
        self.assertEqual(self.relier("privee", **corps).status_code, 200)
        self.assertEqual(self.en("chef").delete(f"/api/score-rp/batiments/{port}").status_code, 400)

    def test_proposition_entre_civilisations(self):
        r = self.relier("etrangere")
        self.assertEqual(r.status_code, 200, r.text)
        c = self.connexion(r, "etrangere")
        self.assertEqual((c["status"], c["propose_par_nous"], c["peut_accepter"]), ("proposee", True, False))
        with Session(self.engine) as db:
            notes = db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids["user_voisin"])).all()
            self.assertEqual(len(notes), 1)
            self.assertIn("propose une connexion", notes[0].title)
        nuit = self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()
        self.assertTrue(nuit["connexions"][0]["peut_accepter"])
        self.assertEqual(self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/accepter").status_code, 403)
        r = self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/accepter?depuis={self.ids['etrangere']}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["connexions"][0]["status"], "ouverte")
        # Une connexion entre civilisations ne réunit pas leurs points
        self.assertEqual(len(r.json()["groupe"]["villes"]), 1)

    def test_proposition_refusee(self):
        c = self.connexion(self.relier("etrangere"), "etrangere")
        r = self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/refuser?depuis={self.ids['etrangere']}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["connexions"], [])

    def test_la_proposition_ne_se_voit_pas_de_l_exterieur(self):
        self.relier("etrangere")
        self.assertEqual(self.en("inconnu").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["connexions"], [])

    def test_seul_celui_qui_coupe_rouvre(self):
        c = self.connexion(self.relier("etrangere"), "etrangere")
        self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/accepter")
        r = self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/couper?depuis={self.ids['etrangere']}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["connexions"][0]["coupe_par_nous"])
        self.assertEqual(self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/rouvrir").status_code, 403)
        self.assertEqual(self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/rouvrir").status_code, 200)

    def test_coupure_interne_separe_les_villes(self):
        self.declarer("immeuble", "Maison")
        c = self.connexion(self.relier("privee"), "privee")
        r = self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/couper")
        self.assertEqual(r.json()["connexions"][0]["status"], "coupee")
        self.assertEqual(len(r.json()["groupe"]["villes"]), 1)
        r = self.en("chef").delete(f"/api/score-rp/connexions/{c['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["connexions"], [])

    def test_destinations(self):
        r = self.en("chef").get(f"/api/score-rp/connexions/destinations/{self.ids['ville']}")
        self.assertEqual(r.status_code, 200, r.text)
        villes = {v["id"]: v for v in r.json()["villes"]}
        self.assertEqual(villes[self.ids["privee"]]["distance"], 300)
        self.assertTrue(villes[self.ids["privee"]]["meme_civilisation"])
        self.assertEqual(villes[self.ids["etrangere"]]["distance"], 800)
        self.assertNotIn(self.ids["ville"], villes)
        self.assertEqual(self.en("membre").get(f"/api/score-rp/connexions/destinations/{self.ids['ville']}").status_code, 403)


class CommerceApiTest(ConnexionsApiTest):
    """Lot 7 : cessions de places de source et de bonus entre deux civilisations reliées par une route commerciale."""

    def setUp(self):
        super().setUp()
        import datetime as dt
        from api.services import temporalite
        aujourdhui = temporalite.date_rp_du_jour()
        self.fin = dt.date(aujourdhui.year + 5, 1, 1).isoformat()

    def route_commerciale(self, caravanier=True):
        c = self.connexion(self.relier("etrangere", caravanier=caravanier), "etrangere")
        self.assertEqual(self.en("voisin").post(f"/api/score-rp/connexions/{c['id']}/accepter").status_code, 200)
        return c

    def declarer_chez_voisin(self, type_, nom):
        r = self.en("voisin").post("/api/score-rp/batiments", json={"ville_id": self.ids["etrangere"], "type": type_, "nom": nom})
        self.assertEqual(r.status_code, 200, r.text)
        return next(b for b in r.json()["batiments"] if b["nom"] == nom)["id"]

    def ceder(self, batiment, nombre=1, qui="chef", fin=None):
        return self.en(qui).post("/api/score-rp/cessions", json={"batiment_id": batiment, "acheteur_id": self.ids["autre"],
                                                                 "nombre": nombre, "fin_rp": fin or self.fin})

    def test_place_de_source_cedee_puis_utilisee(self):
        self.route_commerciale()
        mine, _ = self.declarer("mine", "Mine du Val")
        r = self.ceder(mine, 2)
        self.assertEqual(r.status_code, 200, r.text)
        commerce = r.json()
        self.assertEqual(commerce["partenaires"][0]["vers"], "ouverte")
        self.assertEqual([(c["nombre"], c["nature"]) for c in commerce["donnees"]], [(2, "place")])
        self.assertEqual([o["nombre"] for o in commerce["offres"] if o["id"] == mine], [1])   # 1 place encore libre
        with Session(self.engine) as db:
            notes = db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids["user_voisin"],
                                                               models.Notifications.type == "commerce")).all()
            self.assertEqual(len(notes), 1)

        forge = self.declarer_chez_voisin("forge", "Forge de Nuit")
        caserne = self.declarer_chez_voisin("caserne", "Caserne de Nuit")
        cession = self.en("voisin").get(f"/api/score-rp/civilisation/{self.ids['autre']}/commerce").json()["recues"][0]
        self.assertIn(forge, [c["id"] for c in self.en("voisin").get(f"/api/score-rp/civilisation/{self.ids['autre']}/commerce").json()["candidats"]])
        r = self.en("voisin").put(f"/api/score-rp/cessions/{cession['id']}/usage", json={"cibles": [{"batiment_id": forge, "nombre": 2}]})
        self.assertEqual(r.status_code, 200, r.text)   # deux places de la même source sur un même bâtiment à bonus
        self.assertEqual(r.json()["recues"][0]["servies"], 2)
        r = self.en("voisin").put(f"/api/score-rp/cessions/{cession['id']}/usage", json={"cibles": [{"batiment_id": forge, "nombre": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["recues"][0]["servies"], 1)
        r = self.en("voisin").put(f"/api/score-rp/batiments/{forge}/items", json={"receveurs": [{"receveur_id": caserne, "nombre": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        nuit = {b["id"]: b for b in r.json()["batiments"]}
        self.assertEqual(nuit[forge]["sources_achetees"], 1)
        self.assertEqual(nuit[forge]["sources"], [])

        # Le cédant ne supprime pas la mine, ne renonce pas à sa place ; l'acheteur, si
        r = self.en("chef").delete(f"/api/score-rp/batiments/{mine}")
        self.assertEqual(r.status_code, 400)
        self.assertIn("cédé", r.json()["detail"])
        self.assertEqual(self.en("chef").post(f"/api/score-rp/cessions/{cession['id']}/annuler").status_code, 403)
        r = self.en("voisin").post(f"/api/score-rp/cessions/{cession['id']}/annuler")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["recues"], [])
        self.assertEqual(r.json()["closes"][0]["status"], "annulee")
        nuit = {b["id"]: b for b in self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()["batiments"]}
        self.assertEqual(nuit[forge]["sources_achetees"], 0)
        self.assertEqual(nuit[forge]["items"], [])   # la forge ne produit plus : son item est retiré

    def test_bonus_cede(self):
        self.route_commerciale()
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine]})
        self.assertEqual(self.ceder(forge).status_code, 200)
        caserne = self.declarer_chez_voisin("caserne", "Caserne")
        avant = next(b for b in self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()["batiments"] if b["id"] == caserne)
        cession = self.en("voisin").get(f"/api/score-rp/civilisation/{self.ids['autre']}/commerce").json()["recues"][0]
        r = self.en("voisin").put(f"/api/score-rp/cessions/{cession['id']}/usage", json={"cibles": [{"batiment_id": caserne, "nombre": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        apres = next(b for b in self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()["batiments"] if b["id"] == caserne)
        self.assertEqual(apres["points"]["UM"], avant["points"].get("UM", 0) + catalogue.POINTS_PAR_ITEM)
        self.assertEqual(apres["items_achetes"], 1)
        # La forge ne peut plus perdre sa mine : elle ne produirait plus ce qu'elle a cédé
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": []})
        self.assertEqual(r.status_code, 400)

    def test_sans_caravanier(self):
        self.route_commerciale(caravanier=False)
        mine, _ = self.declarer("mine", "Mine")
        r = self.ceder(mine)
        self.assertEqual(r.status_code, 400)
        self.assertIn("liaison commerciale", r.json()["detail"])

    def test_pas_plus_que_les_places_libres(self):
        self.route_commerciale()
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine]})
        r = self.ceder(mine, 3)
        self.assertEqual(r.status_code, 400)
        self.assertIn("2 places libres", r.json()["detail"])
        self.assertEqual(self.ceder(mine, 2, qui="membre").status_code, 403)
        self.assertEqual(self.ceder(mine, 2, fin="0001-01-01").status_code, 400)   # date passée

    def test_cession_echue(self):
        import datetime as dt
        self.route_commerciale()
        mine, _ = self.declarer("mine", "Mine")
        self.assertEqual(self.ceder(mine).status_code, 200)
        forge = self.declarer_chez_voisin("forge", "Forge de Nuit")
        cession = self.en("voisin").get(f"/api/score-rp/civilisation/{self.ids['autre']}/commerce").json()["recues"][0]
        self.en("voisin").put(f"/api/score-rp/cessions/{cession['id']}/usage", json={"cibles": [{"batiment_id": forge, "nombre": 1}]})
        with Session(self.engine) as db:
            c = db.get(models.ScoreCessions, cession["id"])
            c.fin_at = dt.datetime.now() - dt.timedelta(minutes=1)
            db.add(c)
            db.commit()
        commerce = self.en("chef").get(f"/api/score-rp/civilisation/{self.ids['civ']}/commerce").json()
        self.assertEqual(commerce["donnees"], [])
        self.assertEqual(commerce["closes"][0]["status"], "terminee")
        self.assertEqual([o["nombre"] for o in commerce["offres"] if o["id"] == mine], [3])
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.ScoreAlimentations)).all(), [])
            notes = db.exec(select(models.Notifications).where(models.Notifications.title == "Cession terminée")).all()
            self.assertEqual({n.user_id for n in notes}, {self.ids["user_chef"], self.ids["user_voisin"]})

    def test_commerce_reserve_aux_membres(self):
        self.assertEqual(self.en("inconnu").get(f"/api/score-rp/civilisation/{self.ids['civ']}/commerce").status_code, 403)
        self.assertEqual(self.en("membre").get(f"/api/score-rp/civilisation/{self.ids['civ']}/commerce").status_code, 200)


class OccupationsApiTest(ConnexionsApiTest):
    """Lot 8 : occupation d'un bâtiment ou d'une connexion pendant une guerre, reprise, contestation, fin de guerre."""

    def setUp(self):
        super().setUp()
        with Session(self.engine) as db:
            guerre = models.Guerres(title="Guerre de l'Aube", status="en_cours")
            db.add(guerre)
            db.commit()
            db.add_all([
                models.GuerreBelligerants(guerre_id=guerre.id, camp="attaquant", entity_type="civilisation", entity_id=self.ids["autre"], is_leader=True),
                models.GuerreBelligerants(guerre_id=guerre.id, camp="defenseur", entity_type="civilisation", entity_id=self.ids["civ"], is_leader=True),
            ])
            db.commit()
            self.ids["guerre"] = guerre.id

    def occuper(self, qui="voisin", **cible):
        return self.en(qui).post("/api/score-rp/occupations", json={"guerre_id": self.ids["guerre"], "occupant_id": self.ids["autre"], **cible})

    def action(self, occupation, action, qui, **corps):
        return self.en(qui).post(f"/api/score-rp/occupations/{occupation}/{action}", json=corps)

    def test_occupation_puis_reprise(self):
        immeuble, avant = self.declarer("immeuble", "Grand logis")
        self.assertEqual(avant["score"]["UC"], 10)
        self.assertEqual(self.occuper(qui="chef", batiment_id=immeuble).status_code, 403)   # pas pour son propre camp
        r = self.occuper(batiment_id=immeuble)
        self.assertEqual(r.status_code, 200, r.text)
        occupation = r.json()["occupations"][0]
        self.assertEqual(occupation["status"], "active")
        self.assertTrue(occupation["peut_lever"])
        val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertEqual(val["score"]["UC"], 5)   # 50 % des points
        self.assertEqual(val["batiments"][0]["occupe_par"]["id"], self.ids["autre"])
        self.assertEqual(self.occuper(batiment_id=immeuble).status_code, 400)   # déjà occupé
        self.assertEqual(self.en("chef").delete(f"/api/score-rp/batiments/{immeuble}").status_code, 400)
        with Session(self.engine) as db:
            evenements = db.exec(select(models.GuerreEvenements).where(models.GuerreEvenements.guerre_id == self.ids["guerre"])).all()
            self.assertEqual([e.type for e in evenements], ["occupation"])
            self.assertEqual(db.get(models.Villes, self.ids["ville"]).population, 5)

        self.assertEqual(self.action(occupation["id"], "reprendre", "voisin").status_code, 403)
        r = self.action(occupation["id"], "reprendre", "chef")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["occupations"][0]["status"], "reprise")
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 10)

    def test_contestation_tranchee(self):
        immeuble, _ = self.declarer("immeuble", "Grand logis")
        occupation = self.occuper(batiment_id=immeuble).json()["occupations"][0]["id"]
        self.action(occupation, "reprendre", "chef")
        self.assertEqual(self.action(occupation, "contester", "voisin").status_code, 400)   # sans motif
        r = self.action(occupation, "contester", "voisin", motif="Nos troupes tiennent toujours la place")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["occupations"][0]["status"], "contestee")
        self.assertEqual(self.action(occupation, "trancher", "chef", decision="proprietaire").status_code, 403)
        r = self.action(occupation, "trancher", "modo", decision="occupant", note="Siège attesté par les captures")
        self.assertEqual(r.status_code, 200, r.text)
        o = r.json()["occupations"][0]
        self.assertEqual((o["status"], o["decision"]), ("active", "occupant"))
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 5)
        # Une seule contestation : la reprise suivante ne se conteste plus
        self.action(occupation, "reprendre", "chef")
        self.assertEqual(self.action(occupation, "contester", "voisin", motif="Encore").status_code, 400)

    def test_remparts_protegent(self):
        self.declarer("remparts", "Murailles")
        palais, _ = self.declarer("caserne", "Caserne intérieure", interieur_remparts=True)
        murailles = next(b["id"] for b in self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["batiments"] if b["nom"] == "Murailles")
        r = self.occuper(batiment_id=palais)
        self.assertEqual(r.status_code, 400)
        self.assertIn("remparts", r.json()["detail"])
        self.assertEqual(self.occuper(batiment_id=murailles).status_code, 200)
        self.assertEqual(self.occuper(batiment_id=palais).status_code, 200)

    def test_connexion_occupee_puis_fin_de_guerre(self):
        self.declarer("immeuble", "Logis")
        route = self.connexion(self.relier("privee"), "privee")
        r = self.occuper(connexion_id=route["id"])
        self.assertEqual(r.status_code, 200, r.text)
        val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertEqual(val["connexions"][0]["status"], "occupee")
        self.assertEqual(self.en("chef").post(f"/api/score-rp/connexions/{route['id']}/couper").status_code, 400)
        from api.services import crud_conflits
        with Session(self.engine) as db:
            modo = schemas.Users(**db.get(models.Users, self.ids["user_modo"]).model_dump())
            crud_conflits.terminer_guerre(db, modo, self.ids["guerre"], schemas.GuerreFin(issue="Paix blanche"))
        val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertEqual(val["connexions"][0]["status"], "ouverte")
        occupations = self.en("chef").get(f"/api/score-rp/guerres/{self.ids['guerre']}/occupations").json()["occupations"]
        self.assertEqual((occupations[0]["status"], occupations[0]["levee_raison"]), ("levee", "fin de la guerre"))

    def test_cibles(self):
        self.declarer("immeuble", "Logis")
        r = self.en("voisin").get(f"/api/score-rp/guerres/{self.ids['guerre']}/cibles/{self.ids['autre']}")
        self.assertEqual(r.status_code, 200, r.text)
        adversaire = r.json()["adversaires"][0]
        self.assertEqual(adversaire["civilisation"]["id"], self.ids["civ"])
        self.assertEqual([v["title"] for v in adversaire["villes"]], ["Val"])   # la ville privée ne se voit pas
        self.assertEqual(self.en("membre").get(f"/api/score-rp/guerres/{self.ids['guerre']}/cibles/{self.ids['autre']}").status_code, 403)
        occupants = self.en("voisin").get(f"/api/score-rp/guerres/{self.ids['guerre']}/occupations").json()["occupants"]
        self.assertEqual([o["id"] for o in occupants], [self.ids["autre"]])


class MonumentsApiTest(BaseApi):
    """Lot 9 : monuments proposés par les joueurs, retenus ou refusés par un modérateur RP."""

    def tearDown(self):
        catalogue.enregistrer_monuments([])

    def proposer(self, qui="chef", **champs):
        corps = {"civilisation_id": self.ids["civ"], "title": "Grand phare d'Aube", "description": "Une tour de feu sur la falaise.",
                 "points": {"UC": 20, "UM": 20}, **champs}
        return self.en(qui).post("/api/score-rp/monuments", json=corps)

    def test_proposition_retenue(self):
        self.assertEqual(self.proposer(qui="membre").status_code, 403)
        self.assertEqual(self.proposer(points={"UC": 50, "UR": 20}).status_code, 400)   # 70 points
        self.assertEqual(self.proposer(title="Palais, château").status_code, 400)       # nom déjà pris
        r = self.proposer()
        self.assertEqual(r.status_code, 200, r.text)
        proposition = r.json()["propositions"][0]
        self.assertEqual((proposition["status"], proposition["points"]), ("proposee", {"UC": 20, "UM": 20}))
        self.assertEqual(self.en("chef").post(f"/api/score-rp/monuments/{proposition['id']}/trancher", json={"decision": "retenir"}).status_code, 403)
        r = self.en("modo").post(f"/api/score-rp/monuments/{proposition['id']}/trancher",
                                 json={"decision": "retenir", "points": {"UC": 30, "UM": 15}})
        self.assertEqual(r.status_code, 200, r.text)
        type_ = r.json()["type"]
        self.assertEqual(type_, f"monument_{proposition['id']}")
        catalogue_public = self.client.get("/api/score-rp/catalogue").json()
        monument = next(b for b in catalogue_public["batiments"] if b["type"] == type_)
        self.assertEqual((monument["categorie"], monument["points"], monument["propose"]), ("monument", {"UC": 30, "UM": 15}, True))
        _, score = self.declarer(type_, "Phare de la falaise")
        self.assertEqual((score["score"]["UC"], score["score"]["UM"]), (30, 15))
        # Une fois par civilisation, comme les autres monuments
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["privee"], "type": type_, "nom": "Second phare"})
        self.assertEqual(r.status_code, 400)
        # Les chroniques racontent sa fondation (ville et civilisation publiques)
        from api.services import crud_chroniques
        with Session(self.engine) as db:
            entrees = [e for e in crud_chroniques.chroniques(db) if e["id"].startswith("monument-")]
        self.assertEqual([e["title"] for e in entrees], ["Monument : Phare de la falaise"])

    def test_proposition_refusee(self):
        proposition = self.proposer().json()["propositions"][0]["id"]
        url = f"/api/score-rp/monuments/{proposition}/trancher"
        self.assertEqual(self.en("modo").post(url, json={"decision": "refuser"}).status_code, 400)   # sans motif
        r = self.en("modo").post(url, json={"decision": "refuser", "motif": "Trop proche du palais"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "refuse")
        self.assertEqual(self.en("modo").post(url, json={"decision": "retenir"}).status_code, 400)   # déjà tranchée
        liste = self.en("chef").get(f"/api/score-rp/civilisation/{self.ids['civ']}/monuments").json()
        self.assertFalse(any(m["propose"] for m in liste["liste"]))
        self.assertEqual(liste["propositions"][0]["motif"], "Trop proche du palais")
        # Les propositions ne se lisent que par les dirigeants et les modérateurs
        self.assertEqual(self.en("membre").get(f"/api/score-rp/civilisation/{self.ids['civ']}/monuments").json()["propositions"], [])

    def test_trois_propositions_en_attente(self):
        for n in range(3):
            self.assertEqual(self.proposer(title=f"Merveille {n}").status_code, 200)
        self.assertEqual(self.proposer(title="Merveille 4").status_code, 400)


class EntrepotApiTest(ConnexionsApiTest):
    """Lot 9 : une connexion coupée garde ses items quelques jours RP si la ville qui les reçoit a un entrepôt."""

    def test_entrepot_garde_les_items(self):
        import datetime as dt
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        caserne, _ = self.declarer("caserne", "Caserne", ville=self.ids["privee"])
        self.declarer("entrepot", "Grenier", ville=self.ids["privee"])
        c = self.connexion(self.relier("privee"), "privee")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{forge}/sources", json={"sources": [mine]}).status_code, 200)
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/items", json={"receveurs": [{"receveur_id": caserne, "nombre": 1}]})
        self.assertEqual(r.status_code, 200, r.text)

        def um_caserne():
            val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['privee']}").json()
            return next(b for b in val["batiments"] if b["id"] == caserne), val

        avant, _ = um_caserne()
        r = self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/couper")
        self.assertEqual(r.status_code, 200, r.text)
        b, val = um_caserne()
        self.assertEqual(b["points"]["UM"], avant["points"]["UM"])
        self.assertEqual(b["items_gardes"], 1)
        self.assertIsNotNone(next(x for x in val["connexions"] if x["id"] == c["id"])["garde_jusqu_a"])
        # Passé le délai, l'item ne passe plus
        with Session(self.engine) as db:
            ligne = db.get(models.ScoreConnexions, c["id"])
            ligne.coupe_at = dt.datetime.now() - dt.timedelta(days=30)
            db.add(ligne)
            db.commit()
        b, _ = um_caserne()
        self.assertEqual(b["points"]["UM"], avant["points"]["UM"] - catalogue.POINTS_PAR_ITEM)
        self.assertEqual(b["items_gardes"], 0)
        # Rouverte : la garde s'efface
        self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/rouvrir")
        with Session(self.engine) as db:
            self.assertIsNone(db.get(models.ScoreConnexions, c["id"]).coupe_at)

