"""
Tests des routes du score RP (api/routes/score_rp.py, api/services/score_rp/service.py) sur une base en mémoire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_score_rp_api -v
"""
import os
import unittest
from unittest import mock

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
        # Jamais d'annonce dans les vrais salons Discord, même sans la variable
        patch = mock.patch.dict(os.environ, {"SHARD_FAKE_DISCORD_ANNOUNCEMENTS": os.environ.get("SHARD_FAKE_DISCORD_ANNOUNCEMENTS") or os.devnull})
        patch.start()
        self.addCleanup(patch.stop)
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
        self.assertEqual(public["score"]["UM"], 1)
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
        self.assertEqual(client.post("/api/score-rp/batiments", json={**base, "type": "eglise"}).status_code, 400)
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

    def test_production_d_un_atelier(self):
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        caserne, _ = self.declarer("caserne", "Caserne")
        client = self.en("chef")
        r = client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 3}})
        self.assertEqual(r.status_code, 200, r.text)
        donnees = r.json()
        infos = next(b for b in donnees["batiments"] if b["id"] == forge)
        self.assertEqual((infos["quantite"], infos["produits"], infos["statut"], infos["cout_civil"]), (3, 3, "servie", 1))
        armes = next(x for x in infos["recettes"] if x["item"] == "armes")
        self.assertEqual((armes["quantite"], armes["points"], armes["entrees"]), (3, 1, [{"ingredient": "fer", "label": "Fer", "nombre": 2}]))
        self.assertEqual([x["item"] for x in infos["recettes"]], ["armes", "armes_lourdes", "outils", "outils_precis"])
        inventaire = {i["item"]: i for i in donnees["inventaire"]["items"]}
        self.assertEqual((inventaire["fer"]["produit"], inventaire["fer"]["pris"], inventaire["fer"]["libre"]), (6, 6, 0))
        self.assertEqual((inventaire["armes"]["produit"], inventaire["armes"]["libre"]), (3, 3))
        # Plus que ce qu'il y a dans l'inventaire : refusé, avec ce qui manque
        r = client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 4}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("il manque 2 × Fer", r.json()["detail"])
        # Plus que le maximum, toutes recettes confondues, ou un item d'un autre atelier
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 3, "outils": 2}}).status_code, 400)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"pain": 1}}).status_code, 400)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"quantite": 1}).status_code, 400)
        # Deux recettes à la fois
        r = client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 2, "outils": 1}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == forge)["quantite"], 3)
        # Une deuxième forge ne trouve plus de fer libre
        autre, _ = self.declarer("forge", "Forge 2")
        self.assertEqual(client.put(f"/api/score-rp/batiments/{autre}/production", json={"productions": {"armes": 1}}).status_code, 400)
        # Une caserne ne déclare pas de production
        self.assertEqual(client.put(f"/api/score-rp/batiments/{caserne}/production", json={"productions": {"armes": 1}}).status_code, 400)
        r = client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == forge)["quantite"], 0)

    def test_declarer_avec_sa_production_en_une_fois(self):
        client = self.en("chef")
        def declarer(**corps):
            return client.post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], **corps})
        # Refusé : rien n'est enregistré, pas même le bâtiment
        r = declarer(type="forge", productions={"armes": 1})
        self.assertEqual(r.status_code, 400)
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.ScoreBatiments)).all(), [])
        self.assertEqual(declarer(type="mine", item="fer").status_code, 200)
        r = declarer(type="forge", productions={"armes": 3})
        self.assertEqual(r.status_code, 200, r.text)
        r = declarer(type="caserne", items=["armes"])
        self.assertEqual(r.status_code, 200, r.text)
        caserne = next(b for b in r.json()["batiments"] if b["type"] == "caserne")
        self.assertEqual([x["item"] for x in caserne["receptions"]], ["armes"])
        # Modifier : le nom et les items ensemble, ou rien
        r = client.put(f"/api/score-rp/batiments/{caserne['id']}", json={"nom": "Fort", "items": ["vin"]})
        self.assertEqual(r.status_code, 400)
        r = client.put(f"/api/score-rp/batiments/{caserne['id']}", json={"nom": "Fort", "items": []})
        self.assertEqual(r.status_code, 200, r.text)
        caserne = next(b for b in r.json()["batiments"] if b["type"] == "caserne")
        self.assertEqual((caserne["nom"], caserne["receptions"]), ("Fort", []))

    def test_simuler_n_enregistre_rien(self):
        client = self.en("chef")
        def simuler(**corps):
            r = client.post("/api/score-rp/batiments/simuler", json=corps)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()
        ville = self.ids["ville"]
        val = simuler(ville_id=ville, type="forge", productions={"armes": 1})
        self.assertIn("il manque 2 × Fer", val["refus"])
        val = simuler(ville_id=ville, type="mine", item="fer")
        self.assertIsNone(val["refus"])
        self.assertEqual(val["inventaire"], [{"item": "fer", "label": "Fer", "avant": 0, "apres": 6}])
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.ScoreBatiments)).all(), [])
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        client = self.en("chef")
        val = simuler(batiment_id=forge, productions={"armes": 2})
        self.assertIsNone(val["refus"])
        self.assertEqual(val["disponibles"]["fer"], 6)
        client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 3}})
        # Changer l'item de la mine arrête la forge ; ce que l'on simule n'est pas gardé
        val = simuler(batiment_id=mine, item="or")
        self.assertEqual(val["en_manque"], [{"id": forge, "nom": "Forge"}])
        donnees = client.get(f"/api/score-rp/ville/{ville}").json()
        self.assertEqual(next(b for b in donnees["batiments"] if b["id"] == mine)["production"], {"fer": 6})
        # Le simulé annonce le score que l'enregistrement donne
        val = simuler(ville_id=ville, type="immeuble")
        _, donnees = self.declarer("immeuble", "Logis")
        self.assertEqual(val["score"]["UC"]["apres"], donnees["score"]["UC"])
        self.assertEqual(self.en("inconnu").post("/api/score-rp/batiments/simuler", json={"ville_id": ville, "type": "mine"}).status_code, 403)

    def test_inventaire_dit_d_ou_viennent_les_items_et_ce_qui_manque(self):
        mine, _ = self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        client = self.en("chef")
        client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 3}})
        donnees = client.put(f"/api/score-rp/batiments/{mine}/production", json={"item": "or"}).json()
        items = {i["item"]: i for i in donnees["inventaire"]["items"]}
        self.assertEqual([(d["id"], d["nombre"]) for d in items["or"]["de"]], [(mine, 6)])
        self.assertEqual((items["fer"]["produit"], items["fer"]["manque"]), (0, 6))
        self.assertEqual(next(b for b in donnees["batiments"] if b["id"] == forge)["manque"], [{"ingredient": "fer", "label": "Fer", "nombre": 6}])
        donnees = client.put(f"/api/score-rp/batiments/{mine}/production", json={"item": "fer"}).json()
        items = {i["item"]: i for i in donnees["inventaire"]["items"]}
        self.assertEqual([(d["id"], d["nombre"]) for d in items["fer"]["vers"]], [(forge, 6)])
        self.assertEqual(items["fer"]["manque"], 0)

    def test_item_choisi_par_une_source(self):
        mine, donnees = self.declarer("mine", "Mine")
        infos = next(b for b in donnees["batiments"] if b["id"] == mine)
        self.assertEqual(infos["production"], {"fer": 6})   # le premier item possible, par défaut
        self.assertEqual([p["item"] for p in infos["produits_possibles"]], ["fer", "charbon", "or", "pierre"])
        self.assertEqual(donnees["score"]["UC"], 0)         # ses mineurs sans logement : zéro, pas -1
        client = self.en("chef")
        r = client.put(f"/api/score-rp/batiments/{mine}/production", json={"item": "or"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == mine)["production"], {"or": 6})
        r = client.put(f"/api/score-rp/batiments/{mine}/production", json={"item": "ble"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Fer, Charbon, Or, Pierre", r.json()["detail"])
        # Une source dont l'item sert déjà ne change pas d'item : ce qui le prenait manquerait (cession), ou passe en manque
        forge, _ = self.declarer("forge", "Forge")
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}}).status_code, 400)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{mine}/production", json={"item": "fer"}).status_code, 200)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}}).status_code, 200)

    def test_limite_refusee(self):
        self.declarer("bibliotheque", "École 1")
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "bibliotheque", "nom": "École 2"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("un seul par ville", r.json()["detail"])

    def test_chaine_complete(self):
        mine1, _ = self.declarer("mine", "Mine 1")
        self.declarer("mine", "Mine 2")
        forge, _ = self.declarer("forge", "Forge")
        forteresse, _ = self.declarer("forteresse", "Forteresse")
        client = self.en("chef")
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 4}}).status_code, 200)
        r = client.put(f"/api/score-rp/batiments/{forteresse}/receptions", json={"items": ["armes", "armes"]})
        self.assertEqual(r.status_code, 200, r.text)
        donnees = r.json()
        self.assertEqual(donnees["score"]["UM"], 3 + 2 * catalogue.POINTS_PAR_ITEM)
        infos = next(b for b in donnees["batiments"] if b["id"] == forteresse)
        self.assertEqual((infos["items_recus"], infos["emplacements"]), (2, 2))
        self.assertEqual([(x["item"], x["statut"], x["points"]) for x in infos["receptions"]],
                         [("armes", "servie", 1), ("armes", "servie", 1)])
        self.assertEqual(donnees["alertes"], [])
        # Plus d'emplacements que le bâtiment n'en a, ou un item qui ne lui va pas : refusé
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forteresse}/receptions", json={"items": ["armes"] * 3}).status_code, 400)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forteresse}/receptions", json={"items": ["pain"]}).status_code, 400)
        # La forge produit moins : la dernière arme reçue passe en manque (pas de refus), et le site le signale
        r = client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UM"], 4)
        self.assertEqual([(a["genre"], a["batiment_id"], a["statut"]) for a in r.json()["alertes"]], [("reception", forteresse, "manque")])
        # Une mine supprimée : la forge ne trouve plus que 6 fers, elle fait 3 armes sur 4
        self.assertEqual(client.put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 4}}).status_code, 200)
        r = client.delete(f"/api/score-rp/batiments/{mine1}")
        self.assertEqual(r.status_code, 200, r.text)
        forge_infos = next(b for b in r.json()["batiments"] if b["id"] == forge)
        self.assertEqual((forge_infos["produits"], forge_infos["statut"]), (3, "partielle"))
        self.assertEqual(r.json()["score"]["UM"], 5)

    def test_inventaire_d_une_autre_civilisation_inaccessible(self):
        forge, _ = self.declarer("forge")
        r = self.en("modo").post("/api/score-rp/batiments", json={"ville_id": self.ids["etrangere"], "type": "mine", "nom": "Mine étrangère"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("il manque", r.json()["detail"])

    def test_paturage_qui_perd_des_animaux(self):
        paturage, _ = self.declarer("paturage", "Pré", animaux={"moutons": 6, "vaches": 4})
        fromagerie, _ = self.declarer("fromagerie", "Fromagerie")
        maison, _ = self.declarer("maison", "Maison")
        client = self.en("chef")
        r = client.put(f"/api/score-rp/batiments/{paturage}/production", json={"item": "lait"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == paturage)["production"], {"lait": 6})
        self.assertEqual(client.put(f"/api/score-rp/batiments/{paturage}/production", json={"item": "oeuf"}).status_code, 400)
        self.assertEqual(client.put(f"/api/score-rp/batiments/{fromagerie}/production", json={"productions": {"fromage": 1}}).status_code, 200)
        r = client.put(f"/api/score-rp/batiments/{maison}/receptions", json={"items": ["fromage"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UC"], 1 + 1 - 2)
        # Plus de vaches : plus de lait (le pâturage revient à la laine), la fromagerie ne produit plus et la maison
        # perd son fromage (en manque, pas refusé)
        r = client.put(f"/api/score-rp/batiments/{paturage}", json={"animaux": {"moutons": 6}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UC"], 0)   # 1 - 2, ramené à zéro
        infos = {b["id"]: b for b in r.json()["batiments"]}
        self.assertEqual(infos[paturage]["production"], {"laine": 6})
        self.assertEqual(infos[fromagerie]["statut"], "manque")
        self.assertEqual(infos[maison]["receptions"][0]["statut"], "manque")

    def test_commerce_exploitant(self):
        with Session(self.engine) as db:
            public, prive = models.Commerces(title="Comptoir", is_public=True), models.Commerces(title="Ombre", is_public=False)
            db.add_all([public, prive])
            db.commit()
            db.add(models.CommerceMembers(user_id=self.ids["user_inconnu"], commerce_id=public.id, role="Fondateur"))
            autre = models.Commerces(title="Étal", is_public=True)
            db.add(autre)
            db.add(models.CommerceMembers(user_id=self.ids["user_chef"], commerce_id=public.id, role="Admin"))
            db.commit()
            autreID = autre.id
            db.add(models.CommerceMembers(user_id=self.ids["user_chef"], commerce_id=autreID, role="Membre"))
            db.commit()
            publicID, priveID = public.id, prive.id
        infos = lambda r, i: next(b for b in r.json()["batiments"] if b["id"] == i)  # noqa: E731
        # Facultatif ; sans effet sur le score ; ignoré hors des sources
        libre, avant = self.declarer("mine", "Mine libre")
        self.assertIsNone(next(b for b in avant["batiments"] if b["id"] == libre)["commerce"])
        caserne, donnees = self.declarer("caserne", "Caserne", commerce_id=publicID)
        self.assertIsNone(next(b for b in donnees["batiments"] if b["id"] == caserne)["commerce"])
        r = self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": publicID})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(infos(r, libre)["commerce"], {"id": publicID, "title": "Comptoir"})
        self.assertEqual(r.json()["score"], donnees["score"])
        # Un renommage le garde ; un commerce privé ou inexistant ne se choisit pas
        self.assertEqual(infos(self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"nom": "Mine"}), libre)["commerce"]["id"], publicID)
        for commerceID in (priveID, 9999):
            self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": commerceID}).status_code, 400)
        # Il faut diriger le commerce (un simple membre ne suffit pas) ; un modérateur choisit n'importe lequel
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": autreID}).status_code, 403)
        self.assertEqual(self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "mine", "commerce_id": autreID}).status_code, 403)
        r = self.en("modo").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": autreID})
        self.assertEqual(infos(r, libre)["commerce"]["id"], autreID)
        # Déjà choisi par un autre : l'enregistrer tel quel ne le refuse pas
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": autreID}).status_code, 200)
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{libre}", json={"commerce_id": publicID}).status_code, 200)
        cachee, _ = self.declarer("mine", "Mine cachée", ville=self.ids["privee"], commerce_id=publicID)

        # Fiche du commerce : production aux membres, ville privée cachée aux visiteurs
        chemin = f"/api/score-rp/commerce/{publicID}/sources"
        visiteur = self.en(None).get(chemin).json()
        self.assertFalse(visiteur["peut_retirer"])
        self.assertEqual([s["nom"] for s in visiteur["sources"]], ["Mine"])
        self.assertNotIn("production", visiteur["sources"][0])
        patron = self.en("inconnu").get(chemin).json()
        self.assertTrue(patron["peut_retirer"])
        self.assertEqual([(s["nom"], s["ville"]["visible"]) for s in patron["sources"]], [("Mine", True), ("Mine cachée", False)])
        self.assertEqual(patron["sources"][0]["production"][0]["nombre"], 6)
        self.assertEqual(self.en(None).get(f"/api/score-rp/commerce/{priveID}/sources").status_code, 404)

        # Le patron du commerce est prévenu et peut se retirer, pas un membre de la civilisation
        with Session(self.engine) as db:
            recues = db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids["user_inconnu"])).all()
            self.assertEqual(len(recues), 4)  # confiée, retirée par la modération, confiée de nouveau, puis la mine cachée
        self.assertEqual(self.en("membre").delete(f"/api/score-rp/batiments/{libre}/commerce").status_code, 403)
        r = self.en("inconnu").delete(f"/api/score-rp/batiments/{libre}/commerce")
        self.assertEqual([s["id"] for s in r.json()["sources"]], [cachee])
        self.assertEqual(self.en("inconnu").delete(f"/api/score-rp/batiments/{libre}/commerce").status_code, 404)

        # Commerce supprimé : la source reste, sans exploitant
        with Session(self.engine) as db:
            crud.delete_commerce(db, db.get(models.Users, self.ids["user_inconnu"]), publicID)
            self.assertIsNone(db.get(models.ScoreBatiments, cachee).commerce_id)

    def test_type_non_modifiable(self):
        # Le type n'est pas un champ modifiable : il est ignoré
        caserne, _ = self.declarer("caserne")
        r = self.en("chef").put(f"/api/score-rp/batiments/{caserne}", json={"type": "tour"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["batiments"][0]["type"], "caserne")

    def test_religion_et_historique(self):
        temple, donnees = self.declarer("cathedrale", "Temple", religion_id=self.ids["religion"])
        self.assertEqual(donnees["score"]["religions"], [{"religion": {"id": self.ids["religion"], "title": "Aurore", "color": None, "icon": None}, "UR": 3}])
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
        self.assertEqual(public["total"]["UC"], 1)
        # La caserne de la ville privée compte dans le total, plafonnée aux UC de sa ville (aucune) : 0 UM
        self.assertEqual(public["total"]["UM"], 0)
        membre = self.en("membre").get(f"/api/score-rp/civilisation/{self.ids['civ']}").json()
        self.assertEqual(len(membre["villes"]), 2)

    # --- Lot 5 : population, religions, armée, capitale ---

    def test_population_et_religions_suivent_le_score(self):
        self.declarer("immeuble", "Maison")                                  # 3 UC
        temple, _ = self.declarer("cathedrale", "Cathédrale", religion_id=self.ids["religion"])  # 3 UR
        with Session(self.engine) as db:
            self.assertEqual(db.get(models.Villes, self.ids["ville"]).population, 3)
            liens = db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == self.ids["ville"])).all()
            self.assertEqual([(l.religion_id, l.influence) for l in liens], [(self.ids["religion"], 100.0)])
            autre = models.Religions(title="Crépuscule", is_public=True)
            db.add(autre)
            db.commit()
            autre_id = autre.id
        self.declarer("eglise", "Chapelle", religion_id=autre_id)                    # 1 UR → 3/4 et 1/4
        with Session(self.engine) as db:
            influences = {l.religion_id: l.influence for l in db.exec(select(models.VillesReligions).where(models.VillesReligions.ville_id == self.ids["ville"])).all()}
        self.assertEqual(influences, {self.ids["religion"]: 75.0, autre_id: 25.0})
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
        for _ in range(3):
            self.declarer("immeuble", "Maison")   # 9 UC
        self.declarer("forteresse", "Fort 1")
        self.declarer("forteresse", "Fort 2")
        self.declarer("forteresse", "Fort 3")
        self.declarer("forteresse", "Fort 4")     # 12 UM, plafonnées à 9
        with Session(self.engine) as db:
            levee = crud_troupes.levee_ville(db, db.get(models.Villes, self.ids["ville"]))
        self.assertEqual((levee["population"], levee["armee"], levee["disponibles"]), (9, 9, 9))

    def test_armees_publiques_pour_la_carte(self):
        self.declarer("immeuble", "Maison")   # 3 UC
        self.declarer("caserne", "Caserne")           # 1 UM, sous le plafond de 3
        self.declarer("caserne", "Caserne cachée", ville=self.ids["privee"])
        reponse = self.client.get("/api/score-rp/armees")
        self.assertEqual(reponse.status_code, 200)
        armees = reponse.json()
        self.assertEqual(armees.get(str(self.ids["ville"])), 1)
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

    def test_marche_et_zone_commerciale(self):
        """Une zone commerciale demande un marché, que l'on ne retire plus tant qu'elle existe ; port et marché ont un nombre."""
        from fastapi import HTTPException
        from api.services import crud
        def exiger():
            with Session(self.engine) as db:
                crud.check_zone_commerciale(db, "commerciale", self.ids["ville"])
        with self.assertRaises(HTTPException):
            exiger()
        corps = {"ville_id": self.ids["ville"], "type": "marche", "nombre": 4}
        self.assertEqual(self.en("chef").post("/api/score-rp/batiments", json={**corps, "nombre": -1}).status_code, 400)
        r = self.en("chef").post("/api/score-rp/batiments", json=corps)
        self.assertEqual(r.status_code, 200, r.text)
        marche = r.json()["batiments"][-1]
        self.assertEqual(marche["nombre"], 4)
        exiger()
        # Renommer garde le nombre ; vide, il s'efface
        lire = lambda **c: self.client.put(f"/api/score-rp/batiments/{marche['id']}", json=c).json()["batiments"][-1]["nombre"]
        self.assertEqual((lire(nom="Halles"), lire(nombre=None)), (4, None))
        with Session(self.engine) as db:
            zone = models.Cartographie(title="Halles", dimension_id=1, shape_type="Polygon", coordinates="[]", type="commerciale", type_id=self.ids["ville"])
            db.add(zone)
            db.commit()
            zoneID = zone.id
        self.assertEqual(self.client.delete(f"/api/score-rp/batiments/{marche['id']}").status_code, 400)
        with Session(self.engine) as db:
            db.delete(db.get(models.Cartographie, zoneID))
            db.commit()
        self.assertEqual(self.client.delete(f"/api/score-rp/batiments/{marche['id']}").status_code, 200)
        # Un autre bâtiment ne compte rien
        r = self.en("chef").post("/api/score-rp/batiments", json={"ville_id": self.ids["ville"], "type": "maison", "nombre": 3})
        self.assertIsNone(r.json()["batiments"][-1]["nombre"])

    def test_route_interne_reunit_les_villes(self):
        self.declarer("immeuble", "Maison")
        r = self.relier("privee")
        self.assertEqual(r.status_code, 200, r.text)
        c = self.connexion(r, "privee")
        self.assertEqual((c["status"], c["relie"], c["entre_civilisations"]), ("ouverte", True, False))
        self.assertEqual(sorted(v["id"] for v in r.json()["groupe"]["villes"]), sorted([self.ids["ville"], self.ids["privee"]]))
        self.assertEqual(self.relier("privee").status_code, 400)   # déjà reliées
        self.assertEqual(self.relier("privee", qui="membre").status_code, 403)

    def test_connexions_sans_limite_de_distance(self):
        self.assertEqual(self.relier("privee", longueur=20000).status_code, 200)
        self.declarer("port", "Port")
        self.declarer("port", "Port du secret", ville=self.ids["privee"])
        r = self.relier("privee", type="maritime", bateau_a=True, longueur=20000)
        self.assertEqual(r.status_code, 200, r.text)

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
    """Cessions d'items de l'inventaire entre deux civilisations reliées par une liaison commerciale."""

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

    def ceder(self, item, nombre=1, qui="chef", fin=None, **champs):
        return self.en(qui).post("/api/score-rp/cessions", json={"ville_id": self.ids["ville"], "acheteur_id": self.ids["autre"],
                                                                 "item": item, "nombre": nombre, "fin_rp": fin or self.fin, **champs})

    def commerce(self, qui, civ):
        return self.en(qui).get(f"/api/score-rp/civilisation/{self.ids[civ]}/commerce").json()

    def libres(self, commerce, item):
        return [i["libre"] for o in commerce["offres"] for i in o["items"] if i["item"] == item]

    def test_propositions_commerciales(self):
        simple = self.connexion(self.relier("etrangere", caravanier=False), "etrangere")   # sans caravanier : pas commerciale
        self.assertEqual(self.commerce("chef", "civ")["propositions"], [])
        self.en("chef").delete(f"/api/score-rp/connexions/{simple['id']}")   # une seule route entre deux villes
        self.assertIn(self.ids["ville"], [v["id"] for v in self.commerce("chef", "civ")["villes"]])
        c = self.connexion(self.relier("privee", caravanier=True), "privee")      # interne : ouverte, pas une proposition
        self.assertEqual(c["status"], "ouverte")
        self.relier("etrangere", caravanier=True)
        envoyee, = self.commerce("chef", "civ")["propositions"]
        self.assertEqual((envoyee["recue"], envoyee["peut_agir"], envoyee["ville"]["id"], envoyee["autre"]["id"]),
                         (False, True, self.ids["ville"], self.ids["etrangere"]))
        self.assertFalse(self.commerce("membre", "civ")["propositions"][0]["peut_agir"])
        recue, = self.commerce("voisin", "autre")["propositions"]
        self.assertEqual((recue["id"], recue["recue"], recue["ville"]["id"]), (envoyee["id"], True, self.ids["etrangere"]))
        self.assertEqual(self.en("voisin").post(f"/api/score-rp/connexions/{recue['id']}/accepter").status_code, 200)
        commerce = self.commerce("chef", "civ")
        self.assertEqual((commerce["propositions"], commerce["partenaires"][0]["vers"]), ([], "ouverte"))

    def test_items_cedes_puis_utilises(self):
        self.route_commerciale()
        mine, _ = self.declarer("mine", "Mine du Val")
        self.assertEqual(self.libres(self.commerce("chef", "civ"), "fer"), [6])
        r = self.ceder("fer", 2)
        self.assertEqual(r.status_code, 200, r.text)
        commerce = r.json()
        self.assertEqual(commerce["partenaires"][0]["vers"], "ouverte")
        self.assertEqual(commerce["partenaires"][0]["villes"][0], {"id": self.ids["etrangere"], "title": "Nuit", "reliee": True})
        self.assertEqual([(c["nombre"], c["item"], c["servies"]) for c in commerce["donnees"]], [(2, "fer", 2)])
        self.assertEqual(self.libres(commerce, "fer"), [4])
        with Session(self.engine) as db:
            notes = db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids["user_voisin"],
                                                               models.Notifications.type == "commerce")).all()
            self.assertEqual(len(notes), 1)

        # Les fers arrivent dans l'inventaire de Nuit : sa forge s'en sert
        forge = self.declarer_chez_voisin("forge", "Forge de Nuit")
        caserne = self.declarer_chez_voisin("caserne", "Caserne de Nuit")
        r = self.en("voisin").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}})
        self.assertEqual(r.status_code, 200, r.text)
        inventaire = {i["item"]: i for i in r.json()["inventaire"]["items"]}
        self.assertEqual((inventaire["fer"]["achete"], inventaire["fer"]["pris"]), (2, 2))
        self.assertEqual(self.en("voisin").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 2}}).status_code, 400)
        r = self.en("voisin").put(f"/api/score-rp/batiments/{caserne}/receptions", json={"items": ["armes"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"]["UM"], 1 + catalogue.POINTS_PAR_ITEM)
        recue = self.commerce("voisin", "autre")["recues"][0]

        # Le cédant ne supprime pas la mine (la cession manquerait) ; l'acheteur révoque la cession, en disant pourquoi
        r = self.en("chef").delete(f"/api/score-rp/batiments/{mine}")
        self.assertEqual(r.status_code, 400)
        self.assertIn("il manque 2 × Fer", r.json()["detail"])
        self.assertEqual(self.revoquer("membre", recue["id"], "Non").status_code, 403)
        self.assertEqual(self.revoquer("voisin", recue["id"], "  ").status_code, 400)
        self.assertEqual(self.revoquer("voisin", recue["id"], "x" * 501).status_code, 400)
        r = self.revoquer("voisin", recue["id"], "Nos forges ferment")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["recues"], [])
        close = r.json()["closes"][0]
        self.assertEqual((close["status"], close["revoque_par"], close["motif"]), ("annulee", "acheteur", "Nos forges ferment"))
        self.assertIn("Motif : Nos forges ferment", self.derniere_note("user_chef").text)
        self.assertEqual(self.revoquer("voisin", recue["id"], "Encore").status_code, 400)   # déjà terminée
        nuit = {b["id"]: b for b in self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()["batiments"]}
        self.assertEqual((nuit[forge]["produits"], nuit[forge]["statut"]), (0, "manque"))   # plus de fer : elle ne produit plus
        self.assertEqual(nuit[caserne]["points"]["UM"], 1)
        self.assertEqual(self.libres(self.commerce("chef", "civ"), "fer"), [6])

    def revoquer(self, qui, cessionID, motif):
        return self.en(qui).post(f"/api/score-rp/cessions/{cessionID}/revoquer", json={"motif": motif})

    def derniere_note(self, qui):
        with Session(self.engine) as db:
            return db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids[qui], models.Notifications.type == "commerce")
                           .order_by(models.Notifications.id.desc())).first()

    def test_cedant_revoque(self):
        self.route_commerciale()
        self.declarer("mine", "Mine")
        cession = self.ceder("fer", 2).json()["donnees"][0]
        r = self.revoquer("chef", cession["id"], "Traité rompu")
        self.assertEqual(r.status_code, 200, r.text)
        commerce = r.json()
        self.assertEqual((commerce["civilisation"]["id"], commerce["donnees"], self.libres(commerce, "fer")), (self.ids["civ"], [], [6]))
        self.assertEqual((commerce["closes"][0]["revoque_par"], commerce["closes"][0]["motif"]), ("cedant", "Traité rompu"))
        note = self.derniere_note("user_voisin")
        self.assertIn("révoque une cession", note.title)
        self.assertIn("Motif : Traité rompu", note.text)
        self.assertEqual(self.commerce("voisin", "autre")["closes"][0]["motif"], "Traité rompu")

    def test_cession_dans_le_salon_marches(self):
        import datetime as dt
        import json
        import tempfile
        self.route_commerciale()
        self.declarer("mine", "Mine")
        with tempfile.NamedTemporaryFile("r", suffix=".jsonl", encoding="utf-8") as fichier, \
                mock.patch.dict(os.environ, {"SHARD_FAKE_DISCORD_ANNOUNCEMENTS": fichier.name}):
            def salon():
                return [x["content"] for x in map(json.loads, fichier.readlines()) if x["channel"] == "marches"]
            cession = self.ceder("fer", 2, prix_petits=12).json()["donnees"][0]
            texte, = salon()
            for morceau in ("Nouvelle cession", "**Aube** cède **2 × Fer** à **Crépuscule**", "De : Val", "Vers : Nuit", "Prix : 1 tetra et 4 petits tetras"):
                self.assertIn(morceau, texte)
            self.revoquer("voisin", cession["id"], "Nos forges ferment")
            texte, = salon()
            self.assertIn("cession révoquée par Crépuscule", texte)
            self.assertNotIn("forges", texte)                       # le motif reste entre elles
            # Ville privée : pas nommée ; à son terme, la cession est annoncée une fois
            with Session(self.engine) as db:
                db.get(models.Villes, self.ids["ville"]).is_public = False
                db.commit()
            cession = self.ceder("fer").json()["donnees"][0]
            self.assertNotIn("Val", salon()[0])
            with Session(self.engine) as db:
                db.get(models.ScoreCessions, cession["id"]).fin_at = dt.datetime.now() - dt.timedelta(minutes=1)
                db.commit()
            self.commerce("chef", "civ")
            self.commerce("chef", "civ")
            self.assertEqual(["arrivée à son terme" in t for t in salon()], [True])
            # Civilisation privée : rien
            with Session(self.engine) as db:
                db.get(models.Civilisations, self.ids["autre"]).is_public = False
                db.commit()
            self.assertEqual(self.ceder("fer").status_code, 200)
            self.assertEqual(salon(), [])

    def test_item_fini_cede(self):
        self.route_commerciale()
        self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}}).status_code, 200)
        self.assertEqual(self.ceder("armes").status_code, 200)
        caserne = self.declarer_chez_voisin("caserne", "Caserne")
        r = self.en("voisin").put(f"/api/score-rp/batiments/{caserne}/receptions", json={"items": ["armes"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(next(b for b in r.json()["batiments"] if b["id"] == caserne)["points"]["UM"], 1 + catalogue.POINTS_PAR_ITEM)
        # La forge ne peut plus arrêter : elle ne produirait plus ce qu'elle a cédé
        r = self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("il manque 1 × Armes légères", r.json()["detail"])

    def test_sans_caravanier(self):
        self.route_commerciale(caravanier=False)
        self.declarer("mine", "Mine")
        r = self.ceder("fer")
        self.assertEqual(r.status_code, 400)
        self.assertIn("liaison commerciale", r.json()["detail"])

    def test_pas_plus_que_l_inventaire(self):
        self.route_commerciale()
        self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}})
        r = self.ceder("fer", 5)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Il manque 1 × Fer", r.json()["detail"])
        self.assertEqual(self.ceder("fer", 2, qui="membre").status_code, 403)
        self.assertEqual(self.ceder("fer", 2, fin="0001-01-01").status_code, 400)   # date passée
        self.assertEqual(self.ceder("inconnu").status_code, 400)
        self.assertEqual(self.ceder("fer", 0).status_code, 400)
        self.assertEqual(self.ceder("fer", 1, prix_petits=-1).status_code, 400)
        r = self.ceder("fer", 4, prix_petits=12)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["donnees"][0]["prix_petits"], 12)

    def test_cession_echue(self):
        import datetime as dt
        self.route_commerciale()
        self.declarer("mine", "Mine")
        self.assertEqual(self.ceder("fer", 2).status_code, 200)
        forge = self.declarer_chez_voisin("forge", "Forge de Nuit")
        self.assertEqual(self.en("voisin").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}}).status_code, 200)
        cession = self.commerce("voisin", "autre")["recues"][0]
        with Session(self.engine) as db:
            c = db.get(models.ScoreCessions, cession["id"])
            c.fin_at = dt.datetime.now() - dt.timedelta(minutes=1)
            db.add(c)
            db.commit()
        commerce = self.commerce("chef", "civ")
        self.assertEqual(commerce["donnees"], [])
        self.assertEqual(commerce["closes"][0]["status"], "terminee")
        self.assertEqual(self.libres(commerce, "fer"), [6])
        nuit = {b["id"]: b for b in self.en("voisin").get(f"/api/score-rp/ville/{self.ids['etrangere']}").json()["batiments"]}
        self.assertEqual(nuit[forge]["statut"], "manque")
        with Session(self.engine) as db:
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
        self.assertEqual(avant["score"]["UC"], 3)
        self.assertEqual(self.occuper(qui="chef", batiment_id=immeuble).status_code, 403)   # pas pour son propre camp
        r = self.occuper(batiment_id=immeuble)
        self.assertEqual(r.status_code, 200, r.text)
        occupation = r.json()["occupations"][0]
        self.assertEqual(occupation["status"], "active")
        self.assertTrue(occupation["peut_lever"])
        val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()
        self.assertEqual(val["score"]["UC"], 1.5)   # 50 % des points
        self.assertEqual(val["batiments"][0]["occupe_par"]["id"], self.ids["autre"])
        self.assertEqual(self.occuper(batiment_id=immeuble).status_code, 400)   # déjà occupé
        self.assertEqual(self.en("chef").delete(f"/api/score-rp/batiments/{immeuble}").status_code, 400)
        with Session(self.engine) as db:
            evenements = db.exec(select(models.GuerreEvenements).where(models.GuerreEvenements.guerre_id == self.ids["guerre"])).all()
            self.assertEqual([e.type for e in evenements], ["occupation"])
            self.assertEqual(db.get(models.Villes, self.ids["ville"]).population, 1)

        self.assertEqual(self.action(occupation["id"], "reprendre", "voisin").status_code, 403)
        r = self.action(occupation["id"], "reprendre", "chef")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["occupations"][0]["status"], "reprise")
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 3)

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
        self.assertEqual(self.en("chef").get(f"/api/score-rp/ville/{self.ids['ville']}").json()["score"]["UC"], 1.5)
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
    """Une connexion coupée laisse passer les items en alerte quelques jours RP (plus longtemps si la ville qui les reçoit
    a un entrepôt), puis ce qui passait par elle est suspendu."""

    def test_alerte_puis_suspension(self):
        import datetime as dt
        self.declarer("mine", "Mine")
        forge, _ = self.declarer("forge", "Forge")
        caserne, _ = self.declarer("forteresse", "Forteresse", ville=self.ids["privee"])
        self.declarer("entrepot", "Grenier", ville=self.ids["privee"])
        c = self.connexion(self.relier("privee"), "privee")
        self.assertEqual(self.en("chef").put(f"/api/score-rp/batiments/{forge}/production", json={"productions": {"armes": 1}}).status_code, 200)
        r = self.en("chef").put(f"/api/score-rp/batiments/{caserne}/receptions", json={"items": ["armes"]})
        self.assertEqual(r.status_code, 200, r.text)

        def caserne_infos():
            val = self.en("chef").get(f"/api/score-rp/ville/{self.ids['privee']}").json()
            return next(b for b in val["batiments"] if b["id"] == caserne), val

        avant, _ = caserne_infos()
        self.assertEqual(avant["receptions"][0]["statut"], "servie")
        r = self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/couper")
        self.assertEqual(r.status_code, 200, r.text)
        b, val = caserne_infos()
        self.assertEqual(b["points"]["UM"], avant["points"]["UM"])
        self.assertEqual(b["receptions"][0]["statut"], "alerte")
        self.assertEqual([(a["batiment_id"], a["statut"]) for a in val["alertes"]], [(caserne, "alerte")])
        connexion = next(x for x in val["connexions"] if x["id"] == c["id"])
        self.assertIsNotNone(connexion["alerte_jusqu_a"])
        self.assertGreater(connexion["alerte_entrepot_jusqu_a"], connexion["alerte_jusqu_a"])
        # Une nouvelle déclaration qui passerait par la connexion coupée est refusée
        r = self.en("chef").put(f"/api/score-rp/batiments/{caserne}/receptions", json={"items": ["armes", "armes"]})
        self.assertEqual(r.status_code, 400)
        # Passé le délai, l'item ne passe plus
        with Session(self.engine) as db:
            ligne = db.get(models.ScoreConnexions, c["id"])
            ligne.coupe_at = dt.datetime.now() - dt.timedelta(days=30)
            db.add(ligne)
            db.commit()
        b, _ = caserne_infos()
        self.assertEqual(b["points"]["UM"], avant["points"]["UM"] - catalogue.POINTS_PAR_ITEM)
        self.assertEqual(b["receptions"][0]["statut"], "suspendue")
        # Rouverte : l'item repasse
        self.en("chef").post(f"/api/score-rp/connexions/{c['id']}/rouvrir")
        with Session(self.engine) as db:
            self.assertIsNone(db.get(models.ScoreConnexions, c["id"]).coupe_at)
        b, _ = caserne_infos()
        self.assertEqual(b["receptions"][0]["statut"], "servie")

