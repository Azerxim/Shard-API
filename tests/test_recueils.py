"""
Tests des recueils et des journaux suivis (Discord simulé : aucun message envoyé).

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_recueils -v
"""
import json
import os
import tempfile
from unittest import mock

from sqlmodel import Session, select

from api.db import models
from api.routes import abonnements as r_abonnements, recueils as r_recueils
from api.services import crud, messages_journaux, plan_du_site, suivi_journaux
from tests import test_score_rp_api


class Base(test_score_rp_api.BaseApi):
    def setUp(self):
        super().setUp()
        for module in (r_abonnements, r_recueils):
            self.client.app.include_router(module.router)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.salons = os.path.join(dossier.name, "salons.json")
        patch = mock.patch.dict(os.environ, {"SHARD_FAKE_JOURNAL_MESSAGES": self.salons,
                                             "SHARD_FAKE_DISCORD_ANNOUNCEMENTS": os.path.join(dossier.name, "envois.jsonl")})
        patch.start()
        self.addCleanup(patch.stop)
        messages_journaux._cache.clear()
        with Session(self.engine) as db:
            chef = self.ids["user_chef"]
            ecrits = {
                "livre": models.Livres(user_id=chef, author="Aube", title="Récits", is_public=True, visibilite="public"),
                "secret": models.Livres(user_id=chef, author="Aube", title="Secrets", is_public=False, visibilite="prive"),
                "journal": models.Journaux(user_id=chef, author="Aube", title="Gazette", uid="700", is_public=True, visibilite="public"),
                "muet": models.Journaux(user_id=chef, author="Aube", title="Muet", is_public=True, visibilite="public"),
            }
            db.add_all(ecrits.values())
            db.commit()
            self.ids.update({nom: e.id for nom, e in ecrits.items()})
        self.messages = []

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def notifs(self, nom):
        with Session(self.engine) as db:
            return [n.title for n in db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids[f"user_{nom}"])).all()]

    def ecrire(self, texte, auteur="55", **champs):
        identifiant = suivi_journaux.repere_present() + (1 << 22) * (len(self.messages) + 1)
        message = {"id": str(identifiant), "author": {"id": auteur, "name": "plume"}, "content": texte, "timestamp": "2026-12-27T10:00:00+00:00", **champs}
        self.messages.insert(0, message)
        with open(self.salons, "w", encoding="utf-8") as f:
            json.dump({"700": self.messages}, f)
        return message["id"]

    def relever(self):
        with Session(self.engine) as db:
            return suivi_journaux.relever(db)

    def suivre(self, nom, type_, ID):
        return self.en(nom).put(f"/api/notifications/abonnements/{type_}/{ID}")

    def recueil(self, nom="membre", **champs):
        return self.ok(self.en(nom).post("/api/bibliotheque/recueils/create", json={"title": "Légendes", **champs}))["id"]

    def ajouter(self, ID, support, ecrit, nom="membre", **champs):
        return self.en(nom).post(f"/api/bibliotheque/recueils/{ID}/ecrits", json={"support": support, "ecrit_id": self.ids[ecrit], **champs})

    def lire(self, ID, nom=None):
        return self.en(nom).get(f"/api/bibliotheque/recueils/read/{ID}")


class TestJournauxSuivis(Base):
    def test_nouveaux_messages(self):
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        self.assertEqual(self.relever(), 0)
        premier = self.ecrire("La **porte** s'ouvre ||sur un piège||")
        self.assertEqual((self.relever(), self.relever()), (1, 0))
        self.ecrire("Deux")
        self.ecrire("Trois")
        self.relever()
        self.assertEqual(self.notifs("inconnu"), ["Nouveau message dans « Gazette »", "2 nouveaux messages dans « Gazette »"])
        with Session(self.engine) as db:
            notification = db.exec(select(models.Notifications)).first()
            self.assertEqual(notification.text, "La porte s'ouvre [masqué]")
            self.assertEqual(notification.link, f"/bibliotheque/journal/{self.ids['journal']}#message-{premier}")
        self.assertEqual(self.ok(self.client.get("/api/notifications/abonnements"))[0]["lien"], f"/bibliotheque/journal/{self.ids['journal']}")

    def test_sans_les_anciens_messages(self):
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        self.ok(self.client.delete(f"/api/notifications/abonnements/journal/{self.ids['journal']}"))
        with mock.patch("time.time", return_value=1_700_000_000):
            self.ecrire("Avant")
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        self.assertEqual(self.relever(), 0)

    def test_auteur_non_prevenu_et_annonces_de_discord_ignorees(self):
        with Session(self.engine) as db:
            db.add(models.UserPlatforms(user_id=self.ids["user_chef"], platform="discord", uid="55", username="x"))
            db.commit()
        for nom in ("chef", "inconnu"):
            self.ok(self.suivre(nom, "journal", self.ids["journal"]))
        self.ecrire("", type=6)
        self.assertEqual(self.relever(), 0)
        self.ecrire("Bonjour")
        self.relever()
        self.assertEqual((len(self.notifs("chef")), len(self.notifs("inconnu"))), (0, 1))

    def test_journal_devenu_prive_ou_sans_salon(self):
        self.assertEqual(self.suivre("inconnu", "journal", self.ids["muet"]).status_code, 400)
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        with Session(self.engine) as db:
            journal = db.get(models.Journaux, self.ids["journal"])
            journal.is_public, journal.visibilite = False, "prive"
            db.commit()
        self.ecrire("Secret")
        self.relever()
        self.assertEqual(self.notifs("inconnu"), [])
        self.assertEqual(self.suivre("membre", "journal", self.ids["journal"]).status_code, 404)

    def test_lecture_de_discord(self):
        """Vrai chemin, réseau remplacé : une requête pour tous les salons, puis une seule pour le journal qui a bougé."""
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        neuf = str(suivi_journaux.repere_present() + (1 << 23))
        reponses = [[{"id": "700", "last_message_id": neuf}, {"id": "701", "last_message_id": None}],
                    [{"id": neuf, "type": 0, "author": {"id": "9"}, "content": "Salut <@12>", "mentions": [{"id": "12", "username": "ami"}]}]]
        with mock.patch.dict(os.environ), mock.patch.object(suivi_journaux.utils, "PLATFORMS", {"discord": {"token": "t", "guild_id": 1}}), \
                mock.patch.object(suivi_journaux.requests, "get", side_effect=[mock.Mock(json=lambda r=r: r) for r in reponses]) as get:
            del os.environ["SHARD_FAKE_JOURNAL_MESSAGES"]
            self.assertEqual(self.relever(), 1)
        self.assertEqual([a.args[0].rsplit("/v10", 1)[1] for a in get.call_args_list], ["/guilds/1/channels", "/channels/700/messages"])
        with Session(self.engine) as db:
            self.assertEqual(db.exec(select(models.Notifications)).one().text, "Salut @ami")


class TestRecueils(Base):
    def test_composer(self):
        ID = self.recueil()
        message = self.ecrire("Il était une fois")
        self.ok(self.ajouter(ID, "livre", "livre", note="À lire d'abord"))
        self.ok(self.ajouter(ID, "journal", "journal"))
        self.assertEqual(self.ajouter(ID, "livre", "livre").status_code, 400)
        self.assertEqual(self.ajouter(ID, "message", "journal", message_id="1").status_code, 404)
        ecrits = self.ok(self.ajouter(ID, "message", "journal", message_id=message))["ecrits"]
        self.assertEqual(ecrits[2]["message"]["texte"], "Il était une fois")
        ids = [e["id"] for e in ecrits]
        url = f"/api/bibliotheque/recueils/{ID}/ordre"
        self.assertEqual(self.client.put(url, json={"ids": ids[:2]}).status_code, 400)
        self.ok(self.client.put(url, json={"ids": ids[::-1]}))
        self.ok(self.client.put(f"/api/bibliotheque/recueils/ecrits/{ids[1]}", json={"note": "Chaque semaine"}))
        lu = self.ok(self.lire(ID))
        self.assertEqual([(e["support"], e["note"]) for e in lu["ecrits"]], [("message", None), ("journal", "Chaque semaine"), ("livre", "À lire d'abord")])
        self.assertEqual((lu["nombre"], lu["gere"]), ({"livre": 1, "journal": 1, "message": 1}, False))
        self.assertEqual(len(self.ok(self.client.get(f"/api/bibliotheque/recueils/ecrit/journal/{self.ids['journal']}"))), 1)
        self.assertEqual(len(self.ok(self.en("membre").delete(f"/api/bibliotheque/recueils/ecrits/{ids[0]}"))["ecrits"]), 2)

    def test_droits(self):
        ID = self.recueil()
        self.assertEqual(self.ajouter(ID, "livre", "livre", nom="inconnu").status_code, 403)
        self.assertEqual(self.ajouter(ID, "livre", "livre", nom="modo").status_code, 403)
        self.assertEqual(self.en("inconnu").delete(f"/api/bibliotheque/recueils/delete/{ID}").status_code, 403)
        self.assertEqual(self.en("membre").put(f"/api/bibliotheque/recueils/update/{ID}", json={"officiel": True}).status_code, 403)
        self.assertEqual(self.client.post("/api/bibliotheque/recueils/create", json={"title": "  "}).status_code, 400)
        officiel = self.recueil("modo", officiel=True)
        self.assertEqual(self.ajouter(officiel, "livre", "livre").status_code, 403)
        self.assertEqual([r["id"] for r in self.ok(self.client.get("/api/bibliotheque/recueils/list"))], [officiel, ID])
        self.ok(self.en("membre").put(f"/api/bibliotheque/recueils/update/{ID}", json={"is_public": False}))
        self.assertEqual(self.lire(ID, "inconnu").status_code, 404)
        self.assertEqual(self.lire(ID, "membre").json()["title"], "Légendes")
        with Session(self.engine) as db:
            chemins = [c for c, _ in plan_du_site.adresses(db)]
        self.assertIn(f"/bibliotheque/recueil/{officiel}", chemins)
        self.assertNotIn(f"/bibliotheque/recueil/{ID}", chemins)

    def test_un_recueil_n_ouvre_pas_un_ecrit_prive(self):
        self.assertEqual(self.ajouter(self.recueil(), "livre", "secret").status_code, 404)
        ID = self.recueil("chef")
        self.ok(self.suivre("inconnu", "recueil", ID))
        self.ok(self.ajouter(ID, "livre", "secret", nom="chef"))
        self.assertEqual(self.notifs("inconnu"), [])
        public = self.lire(ID)
        self.assertEqual((public.json()["ecrits"], public.json()["nombre"]["livre"]), ([], 0))
        self.assertNotIn("Secrets", public.text)
        with Session(self.engine) as db:
            db.get(models.Livres, self.ids["secret"]).user_id = self.ids["user_modo"]
            db.commit()
        self.assertTrue(self.ok(self.lire(ID, "chef"))["ecrits"][0]["indisponible"])
        self.assertEqual(self.ok(self.client.get(f"/api/bibliotheque/recueils/ecrit/livre/{self.ids['secret']}")), [])

    def test_suivre(self):
        ID = self.recueil()
        for nom in ("inconnu", "membre"):
            self.ok(self.suivre(nom, "recueil", ID))
        self.ok(self.ajouter(ID, "livre", "livre"))
        self.ok(self.ajouter(ID, "journal", "journal"))
        self.assertEqual(self.notifs("inconnu"), ["Nouvel écrit dans « Légendes »"])
        self.assertEqual(self.notifs("membre"), [])

    def test_suppressions(self):
        public, prive = self.recueil(), self.recueil(is_public=False)
        message = self.ecrire("Un mot")
        self.ok(self.ajouter(public, "message", "journal", message_id=message))
        self.ok(self.ajouter(public, "livre", "livre"))
        self.ok(self.suivre("inconnu", "journal", self.ids["journal"]))
        self.ok(self.suivre("inconnu", "recueil", public))
        with Session(self.engine) as db:
            chef = db.get(models.Users, self.ids["user_chef"])
            self.assertNotIn("erreur", crud.delete_journal(db, chef, self.ids["journal"], supprimer_salon=False))
            self.assertNotIn("erreur", crud.delete_livre(db, chef, self.ids["livre"]))
            self.assertEqual(db.exec(select(models.RecueilsEcrits)).all(), [])
            self.assertEqual(db.exec(select(models.JournauxSuivis)).all(), [])
            self.assertEqual([a.entity_type for a in db.exec(select(models.Abonnements)).all()], ["recueil"])
            crud.delete_user(db, self.ids["user_membre"])
            self.assertEqual([(r.id, r.user_id) for r in db.exec(select(models.Recueils)).all()], [(public, None)])
            self.assertIsNone(db.get(models.Recueils, prive))


del Base
