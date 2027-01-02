"""
Comptes actifs et désactivés (api/services/crud/securite.py, utilisateurs.py) : vrais jetons, sur une base en mémoire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_activation_comptes -v
"""
import datetime as dt
import os
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from api.db import models
from api.db.database import get_db
from api.main import app as application
from api.routes import civilisations, moderation, notifications, users
from api.services import crud


class ActivationTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"SHARD_FAKE_DISCORD_ANNOUNCEMENTS": os.devnull})
        patch.start()
        self.addCleanup(patch.stop)
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        SQLModel.metadata.create_all(self.engine)
        self.ids = {}
        with Session(self.engine) as db:
            for nom, droits in {"joueur": {}, "modo": {"is_moderateur": True}, "modo2": {"is_moderateur": True}, "admin": {"is_admin": True}, "admin2": {"is_admin": True}}.items():
                u = models.Users(username=nom, email=f"{nom}@test", hashed_password="x", **droits)
                db.add(u)
                db.flush()
                self.ids[nom] = u.id
                db.add(models.ActiveSession(username=nom, access_token=nom, expiry_time=dt.datetime.now() + dt.timedelta(hours=1)))
            db.commit()
        app = FastAPI()
        for module in (users, civilisations, moderation, notifications):
            app.include_router(module.router)

        def db_test():
            with Session(self.engine) as db:
                yield db
        app.dependency_overrides[get_db] = db_test
        self.client = TestClient(app)

    def appel(self, nom, methode, chemin, **options):
        return self.client.request(methode, chemin, headers={"Authorization": f"Bearer {nom}"}, **options)

    def activer(self, par, cible, actif):
        return self.appel(par, "PUT", f"/api/users/{self.ids[cible]}/activation", json={"actif": actif})

    def test_inscription_desactivee_puis_activee(self):
        r = self.client.post("/api/users/create", json={"username": "neuf", "email": "neuf@test", "password": "Secret123"})
        self.assertTrue(r.json()["is_disabled"])
        self.ids["neuf"] = r.json()["id"]
        jeton = self.client.post("/api/users/token", data={"username": "neuf", "password": "Secret123"}).json()["access_token"]
        # Connecté, il lit ; il n'écrit pas
        self.assertTrue(self.appel(jeton, "GET", "/api/users/verify").json()["user"]["is_disabled"])
        self.assertEqual(self.appel(jeton, "GET", "/api/notifications/mine").status_code, 200)
        r = self.appel(jeton, "POST", "/api/civilisations/create", json={"title": "Aube"})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, crud.COMPTE_INACTIF))
        url = f"/api/users/update/{self.ids['neuf']}"
        self.assertEqual(self.appel(jeton, "PUT", url, json={"is_disabled": False}).status_code, 403)
        self.assertEqual(self.appel(jeton, "DELETE", f"/api/users/delete/{self.ids['neuf']}").status_code, 403)
        self.assertEqual(self.appel(jeton, "GET", "/api/users/oauth/discord/link").status_code, 403)
        # Un modérateur l'active
        r = self.activer("modo", "neuf", True)
        self.assertEqual((r.status_code, r.json()["is_disabled"], r.json()["email"]), (200, False, None))
        self.assertEqual(self.appel(jeton, "POST", "/api/civilisations/create", json={"title": "Aube"}).status_code, 200)
        self.assertEqual(self.appel(jeton, "PUT", url, json={"full_name": "Neuf"}).status_code, 200)

    def non_lues(self, nom):
        return [n["title"] for n in self.appel(nom, "GET", "/api/notifications/mine").json()["notifications"] if not n["lue"]]

    def test_les_moderateurs_sont_prevenus_d_une_inscription(self):
        self.activer("admin", "modo2", False)
        for nom in ("neuf", "autre"):
            r = self.client.post("/api/users/create", json={"username": nom, "full_name": nom.title(), "email": f"{nom}@test", "password": "Secret123"})
            self.ids[nom] = r.json()["id"]
        attendues = ["Nouveau compte à activer : Autre", "Nouveau compte à activer : Neuf"]
        for nom, titres in (("modo", attendues), ("admin", attendues), ("joueur", []), ("modo2", [])):
            self.assertEqual(self.non_lues(nom), titres, nom)
        notification = self.appel("modo", "GET", "/api/notifications/mine").json()["notifications"][0]
        self.assertEqual((notification["link"], notification["type"]), (f"/users/{self.ids['autre']}", "moderation"))
        # Traité par l'un, le compte n'est plus à faire pour les autres
        self.activer("modo", "neuf", True)
        self.assertEqual(self.non_lues("admin"), attendues[:1])
        self.assertEqual(self.appel("admin", "DELETE", f"/api/users/delete/{self.ids['autre']}").status_code, 200)
        self.assertEqual(self.non_lues("modo"), [])

    def test_le_joueur_est_prevenu_de_son_activation(self):
        self.activer("modo", "joueur", False)
        self.assertEqual(self.non_lues("joueur"), [])
        self.activer("modo", "joueur", True)
        self.assertEqual(self.non_lues("joueur"), ["Votre compte est actif"])
        # Déjà actif : pas de seconde annonce
        self.activer("admin", "joueur", True)
        self.assertEqual(self.non_lues("joueur"), ["Votre compte est actif"])

    def test_qui_peut_activer(self):
        for par, cible, attendu in (("joueur", "modo", 403), ("modo", "modo", 403), ("admin", "admin", 403), ("modo", "admin", 403),
                                    ("modo", "joueur", 200), ("modo", "modo2", 200), ("admin", "admin2", 200)):
            self.assertEqual(self.activer(par, cible, False).status_code, attendu, (par, cible))
        # Désactivés, ils perdent leurs pouvoirs, mais restent connectés
        for par in ("modo2", "admin2"):
            self.assertEqual(self.activer(par, "joueur", True).status_code, 403)
            self.assertEqual(self.appel(par, "GET", "/api/users/list").status_code, 403)
            self.assertEqual(self.appel(par, "GET", "/api/moderation/tableau").status_code, 403)
            self.assertEqual(self.appel(par, "GET", "/api/users/verify").status_code, 200)
        self.assertEqual(self.appel("modo", "PUT", "/api/users/99999/activation", json={"actif": True}).status_code, 404)

    def test_mise_a_jour_du_profil_suit_les_memes_regles(self):
        url = lambda nom: f"/api/users/update/{self.ids[nom]}"
        self.assertEqual(self.appel("joueur", "PUT", url("joueur"), json={"is_disabled": True}).status_code, 403)
        self.assertEqual(self.appel("joueur", "PUT", url("joueur"), json={"is_disabled": False}).status_code, 200)
        self.assertEqual(self.appel("admin", "PUT", url("joueur"), json={"is_disabled": True}).json()["is_disabled"], True)

    def test_liste_sans_emails_pour_un_moderateur(self):
        self.assertEqual(self.appel("joueur", "GET", "/api/users/list").status_code, 403)
        self.assertEqual({u["email"] for u in self.appel("modo", "GET", "/api/users/list").json()}, {None})
        self.assertIn("joueur@test", {u["email"] for u in self.appel("admin", "GET", "/api/users/list").json()})

    def test_toutes_les_ecritures_exigent_un_compte_actif(self):
        """Chaque route qui écrit dépend d'un compte actif, sauf celles listées ici."""
        libres = {"/api/users/create", "/api/users/login", "/api/users/token", "/api/monde/releves",
                  "/api/notifications/lue/{NotificationID}", "/api/notifications/lues"}
        gardes = {crud.secu_get_current_active_user, crud.secu_get_current_active_admin}

        def dependances(d):
            return {d.call}.union(*(dependances(x) for x in d.dependencies))
        ouvertes = {route.path for route in application.routes if getattr(route, "dependant", None) and route.methods - {"GET", "HEAD"}
                    and not gardes & dependances(route.dependant)}
        self.assertEqual(ouvertes - libres, set())


if __name__ == "__main__":
    unittest.main()
