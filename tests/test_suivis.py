"""
Tests des relevés, abonnements, canaux des notifications, petites annonces, registre des ventes, contrats et conseils.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_suivis -v
"""
import base64
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

from sqlmodel import Session, select

from api.db import models, schemas
from api.routes import abonnements as r_abonnements, annonces as r_annonces, contrats as r_contrats, ventes as r_ventes
from api.services import abonnements, crud, crud_conflits, releves
from tests.test_score_rp_api import BaseApi

APPAREIL = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "p256dh": base64.urlsafe_b64encode(b"\x04" + b"a" * 64).decode().rstrip("="),
            "auth": base64.urlsafe_b64encode(b"b" * 16).decode().rstrip("="), "nom": "Firefox"}


class Base(BaseApi):
    def setUp(self):
        super().setUp()
        for module in (r_abonnements, r_annonces, r_contrats, r_ventes):
            self.client.app.include_router(module.router)
        self.fichier = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False).name
        self.addCleanup(os.unlink, self.fichier)
        patch = mock.patch.dict(os.environ, {"SHARD_FAKE_DISCORD_ANNOUNCEMENTS": self.fichier})
        patch.start()
        self.addCleanup(patch.stop)
        with Session(self.engine) as db:
            autre = db.exec(select(models.Civilisations).where(models.Civilisations.title == "Crépuscule")).one()
            db.add(models.CivilisationMembers(user_id=self.ids["user_inconnu"], civilisation_id=autre.id, role="Fondateur"))
            db.commit()
            self.ids["autre"] = autre.id

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def notifs(self, nom):
        with Session(self.engine) as db:
            return [n.title for n in db.exec(select(models.Notifications).where(models.Notifications.user_id == self.ids[f"user_{nom}"])).all()]

    def envois(self):
        with open(self.fichier, encoding="utf-8") as f:
            return [json.loads(ligne) for ligne in f]


class TestReleves(Base):
    def test_un_releve_par_jour(self):
        self.declarer("maison")
        with Session(self.engine) as db:
            releves.relever(db, dt.date(2026, 12, 21))
            self.assertEqual(releves.relever(db), 2)
        self.declarer("immeuble")
        with Session(self.engine) as db:
            releves.relever(db)
        lignes = self.ok(self.en(None).get(f"/api/score-rp/civilisation/{self.ids['civ']}/evolution"))
        self.assertEqual([(x["habitants"], x["batiments"], x["villes"]) for x in lignes], [(1, 1, 2), (4, 2, 2)])

    def test_civilisation_privee(self):
        with Session(self.engine) as db:
            db.get(models.Civilisations, self.ids["civ"]).is_public = False
            db.commit()
        url = f"/api/score-rp/civilisation/{self.ids['civ']}/evolution"
        self.assertEqual(self.en("inconnu").get(url).status_code, 404)
        self.assertEqual(self.en("membre").get(url).status_code, 200)


class TestNotifications(Base):
    def suivre(self, nom="inconnu"):
        return self.en(nom).put(f"/api/notifications/abonnements/civilisation/{self.ids['civ']}")

    def prevenir(self, **options):
        with Session(self.engine) as db:
            abonnements.prevenir(db, [("civilisation", self.ids["civ"])], "Fait", "Texte", "/x", **options)

    def test_suivre_et_etre_prevenu(self):
        self.ok(self.suivre())
        self.ok(self.suivre())
        self.assertEqual(len(self.ok(self.client.get("/api/notifications/abonnements"))), 1)
        self.prevenir()
        self.prevenir(deja={self.ids["user_inconnu"]})
        self.assertEqual(self.notifs("inconnu"), ["Fait"])
        self.ok(self.client.delete(f"/api/notifications/abonnements/civilisation/{self.ids['civ']}"))
        self.prevenir()
        self.assertEqual(self.notifs("inconnu"), ["Fait"])

    def test_fiche_devenue_privee(self):
        self.ok(self.suivre())
        with Session(self.engine) as db:
            db.get(models.Civilisations, self.ids["civ"]).is_public = False
            db.commit()
        self.prevenir()
        self.assertEqual(self.notifs("inconnu"), [])
        self.assertEqual(self.suivre().status_code, 404)

    def test_faits_publics(self):
        """Ville fondée, puis guerre : ceux qui suivent la civilisation sont prévenus, pas celui qui agit."""
        with Session(self.engine) as db:
            db.add(models.Dimensions(title="Monde", link="monde"))
            db.commit()
        self.ok(self.suivre())
        self.ok(self.suivre("chef"))
        with Session(self.engine) as db:
            chef, modo = (schemas.Users(**db.get(models.Users, self.ids[f"user_{n}"]).model_dump()) for n in ("chef", "modo"))
            crud.create_ville(db, chef, schemas.VilleCreate(title="Neuve", civilisation_id=self.ids["civ"], dimension_id=1, x=0, z=0, is_public=True))
            crud.create_ville(db, chef, schemas.VilleCreate(title="Cachée", civilisation_id=self.ids["civ"], dimension_id=1, x=0, z=0, is_public=False))
            self.assertEqual(self.notifs("inconnu"), ["Nouvelle ville : Neuve"])
            self.assertEqual(self.notifs("chef"), [])
            guerre = models.Guerres(title="La Querelle", declared_by=chef.id)
            db.add(guerre)
            db.commit()
            db.add_all([models.GuerreBelligerants(guerre_id=guerre.id, camp="attaquant", entity_id=self.ids["civ"], is_leader=True),
                        models.GuerreBelligerants(guerre_id=guerre.id, camp="defenseur", entity_id=self.ids["autre"], is_leader=True)])
            db.commit()
            crud_conflits.valider_guerre(db, modo, guerre.id, schemas.GuerreValidation())
            crud_conflits.terminer_guerre(db, modo, guerre.id, schemas.GuerreFin(issue="Traité de paix"))
        # Dirigeant du camp adverse et abonné : une seule notification par fait
        self.assertEqual(len(self.notifs("inconnu")), 3)

    def test_canaux(self):
        with Session(self.engine) as db:
            db.add(models.UserPlatforms(user_id=self.ids["user_inconnu"], platform="discord", uid="42", username="x"))
            db.commit()
        self.ok(self.suivre())
        appareils = self.ok(self.client.post("/api/notifications/appareils", json=APPAREIL))
        prefs = self.ok(self.client.put("/api/notifications/preferences/suivis", json={"site": False, "discord": True}))
        self.assertTrue(prefs["discord_lie"])
        self.assertEqual(len(base64.urlsafe_b64decode(prefs["cle_publique"] + "==")), 65)
        self.prevenir()
        self.assertEqual(self.notifs("inconnu"), [])
        self.assertEqual({e["channel"] for e in self.envois()}, {"mp:42", f"push:{appareils[0]['id']}"})
        self.ok(self.client.delete(f"/api/notifications/appareils/{appareils[0]['id']}"))
        self.ok(self.client.put("/api/notifications/preferences/suivis", json={"discord": False}))
        self.prevenir()
        self.assertEqual(len(self.envois()), 2)

    def test_adresse_push_inconnue_refusee(self):
        for endpoint in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.exemple.fr/x",
                         "https://fcm.googleapis.com:8443/x", "https://moi@fcm.googleapis.com/x"):
            self.assertEqual(self.en("chef").post("/api/notifications/appareils", json={**APPAREIL, "endpoint": endpoint}).status_code, 400, endpoint)

    def test_vraie_charge_chiffree(self):
        """Clés créées par le site : pywebpush sait signer et chiffrer avec (l'envoi seul est remplacé)."""
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from api.services import envoi_notifications
        point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        appareil = {**APPAREIL, "id": 1, "p256dh": base64.urlsafe_b64encode(point).decode().rstrip("=")}
        with Session(self.engine) as db:
            privee = envoi_notifications.cles(db).privee
        with mock.patch.dict(os.environ), mock.patch("requests.post") as post:
            del os.environ["SHARD_FAKE_DISCORD_ANNOUNCEMENTS"]
            post.return_value = mock.Mock(status_code=201)
            self.assertTrue(envoi_notifications._envoyer_push(appareil, "{}", privee))
            self.assertIn("vapid", post.call_args.kwargs["headers"]["Authorization"])
            post.return_value = mock.Mock(status_code=410, reason="Gone", text="")
            self.assertFalse(envoi_notifications._envoyer_push(appareil, "{}", privee))


class TestAnnonces(Base):
    def publier(self, nom="chef", civ=None, **champs):
        return self.en(nom).post("/api/annonces/create", json={"civilisation_id": civ or self.ids["civ"], "sens": "cherche", "item": "ble", "nombre": 4, **champs})

    def test_prix_de_depart(self):
        self.assertEqual(self.publier(item=self.item(), prix_petits=-1).status_code, 400)
        annonce = self.ok(self.publier(item=self.item(), prix_petits=12))
        self.assertEqual(annonce["prix_petits"], 12)
        corps = {"sens": "cherche", "item": annonce["item"], "nombre": 4, "prix_petits": 0}
        self.assertIsNone(self.ok(self.en("chef").put(f"/api/annonces/{annonce['id']}", json=corps))["prix_petits"])

    def item(self):
        from api.services.score_rp import catalogue
        return next(iter(catalogue.ITEMS_BRUTS))

    def test_droits_et_saisie(self):
        item = self.item()
        self.assertEqual(self.publier("membre", item=item).status_code, 403)
        self.assertEqual(self.publier(item="inexistant").status_code, 400)
        self.assertEqual(self.publier(item=item, nombre=0).status_code, 400)
        self.ok(self.publier(item=item))
        self.assertEqual(len(self.ok(self.en(None).get("/api/annonces/list"))), 1)

    def test_repondre_puis_fermer(self):
        annonce = self.ok(self.publier(item=self.item()))
        url = f"/api/annonces/{annonce['id']}"
        self.assertEqual(self.client.post(f"{url}/repondre", json={"civilisation_id": self.ids["civ"]}).status_code, 400)
        reponse = self.ok(self.en("inconnu").post(f"{url}/repondre", json={"civilisation_id": self.ids["autre"]}))
        self.assertFalse(reponse["liaison"])
        self.assertEqual(reponse["annonce"]["reponses"][0]["cedant_id"], self.ids["autre"])
        self.assertTrue(reponse["annonce"]["reponses"][0]["peut_ceder"])
        self.assertEqual(self.notifs("chef"), ["Crépuscule répond à votre annonce"])
        self.assertEqual(self.ok(self.en("membre").get("/api/annonces/list"))[0]["reponses"], [])
        self.assertEqual(self.en("inconnu").delete(url).status_code, 403)
        self.ok(self.en("modo").delete(url))
        self.assertEqual(self.ok(self.client.get("/api/annonces/list")), [])

    def test_repondre_en_son_nom(self):
        annonce = self.ok(self.publier(item=self.item()))
        url = f"/api/annonces/{annonce['id']}"
        self.assertEqual(self.en("membre").post(f"{url}/repondre", json={}).status_code, 400)               # sans message
        self.assertEqual(self.en("chef").post(f"{url}/repondre", json={"message": "Moi"}).status_code, 400)  # sa propre annonce
        self.assertEqual(self.en("membre").post(f"{url}/repondre", json={"message": "x" * 301}).status_code, 400)
        self.assertFalse(self.ok(self.en("membre").post(f"{url}/repondre", json={"message": "J'en ai deux"}))["liaison"])
        self.ok(self.client.post(f"{url}/repondre", json={"message": "J'en ai trois"}))                     # remplace
        vues = {nom: self.ok(self.en(nom).get("/api/annonces/list"))[0] for nom in (None, "chef", "membre", "inconnu")}
        self.assertEqual({nom: [r["message"] for r in a["reponses"]] for nom, a in vues.items()},
                         {None: [], "chef": ["J'en ai trois"], "membre": ["J'en ai trois"], "inconnu": []})
        self.assertEqual([vues[nom]["peut_repondre_soi"] for nom in (None, "chef", "membre")], [True, False, True])
        reponse = vues["chef"]["reponses"][0]
        self.assertEqual((reponse["civilisation"], reponse["joueur"]["id"], reponse["peut_ceder"]), (None, self.ids["user_membre"], False))
        self.assertEqual(self.en("inconnu").delete(f"{url}/reponses/{reponse['id']}").status_code, 403)
        self.assertEqual(self.ok(self.en("membre").delete(f"{url}/reponses/{reponse['id']}"))["reponses"], [])
        self.ok(self.client.post(f"{url}/repondre", json={"message": "Finalement si"}))
        with Session(self.engine) as db:
            crud.delete_user(db, self.ids["user_membre"])
            self.assertEqual(db.exec(select(models.AnnoncesReponses)).all(), [])

    def test_repondre_avec_sa_deuxieme_civilisation(self):
        with Session(self.engine) as db:
            db.add(models.CivilisationMembers(user_id=self.ids["user_chef"], civilisation_id=self.ids["autre"], role="Admin"))
            db.commit()
        annonce = self.ok(self.publier(item=self.item()))
        url = f"/api/annonces/{annonce['id']}/repondre"
        self.assertEqual(self.client.post(url, json={"civilisation_id": self.ids["civ"]}).status_code, 400)
        self.assertEqual(self.client.post(url, json={"message": "Moi"}).status_code, 400)
        reponse, = self.ok(self.client.post(url, json={"civilisation_id": self.ids["autre"]}))["annonce"]["reponses"]
        self.assertEqual((reponse["civilisation"]["id"], reponse["sienne"], reponse["peut_ceder"]), (self.ids["autre"], True, True))
        self.assertEqual(self.notifs("chef"), [])   # on ne se prévient pas soi-même

    def test_modifier(self):
        from api.services.score_rp import catalogue
        item, autre_item = list(catalogue.ITEMS_BRUTS)[:2]
        annonce = self.ok(self.publier(item=item))
        url = f"/api/annonces/{annonce['id']}"
        corps = {"sens": "offre", "item": autre_item, "nombre": 7, "message": "Pressé"}
        self.assertEqual(self.en("membre").put(url, json=corps).status_code, 403)
        self.assertEqual(self.en("chef").put(url, json={**corps, "nombre": 0}).status_code, 400)
        modifiee = self.ok(self.client.put(url, json=corps))
        self.assertEqual([modifiee[c] for c in corps], list(corps.values()))
        self.assertEqual(modifiee["expire_at"], annonce["expire_at"])
        # On y a répondu : l'item et le sens ne changent plus, le reste si, et le joueur est prévenu
        self.ok(self.en("membre").post(f"{url}/repondre", json={"message": "Je prends"}))
        for change in ({"item": item}, {"sens": "cherche"}):
            self.assertEqual(self.en("chef").put(url, json={**corps, **change}).status_code, 400)
        self.ok(self.client.put(url, json=corps))                       # rien de changé : personne n'est prévenu
        self.assertEqual(self.notifs("membre"), [])
        self.assertEqual(self.ok(self.client.put(url, json={**corps, "nombre": 3}))["nombre"], 3)
        self.assertEqual(len(self.notifs("membre")), 1)
        self.ok(self.client.delete(url))
        self.assertEqual(self.client.put(url, json=corps).status_code, 400)

    def test_conclue_par_la_cession(self):
        from api.services import annonces_commerce
        item = self.item()
        annonce = self.ok(self.publier(item=item))
        with Session(self.engine) as db:
            annonces_commerce.conclure(db, annonce["id"], self.ids["civ"], self.ids["autre"], item)  # sens inverse : rien
            self.assertEqual(db.get(models.AnnoncesCommerce, annonce["id"]).status, "ouverte")
            annonces_commerce.conclure(db, annonce["id"], self.ids["autre"], self.ids["civ"], item)
            self.assertEqual(db.get(models.AnnoncesCommerce, annonce["id"]).status, "conclue")


class TestVentes(Base):
    def setUp(self):
        super().setUp()
        with Session(self.engine) as db:
            commerce = models.Commerces(title="Comptoir", is_public=True)
            db.add(commerce)
            db.commit()
            db.add(models.CommerceMembers(user_id=self.ids["user_chef"], commerce_id=commerce.id, role="Fondateur"))
            db.add(models.CommerceMembers(user_id=self.ids["user_membre"], commerce_id=commerce.id, role="Membre"))
            db.commit()
            self.ids["commerce"] = commerce.id

    def noter(self, nom="chef", **champs):
        return self.en(nom).post("/api/ventes/create", json={"commerce_id": self.ids["commerce"], "article": "Pain", "prix_petits": 10, **champs})

    def test_registre(self):
        url = f"/api/ventes/commerce/{self.ids['commerce']}"
        self.assertEqual(self.noter("membre").status_code, 403)
        self.assertEqual(self.en("membre").get(url).status_code, 403)
        an = self.ok(self.en("chef").get(url))["an"]
        self.ok(self.noter(date_rp=f"{an - 1:04d}-02-03"))
        registre = self.ok(self.noter(date_rp=f"{an - 1:04d}-02-20", prix_petits=5, quantite=2))
        self.assertEqual((registre["an"], registre["total_an"], registre["bilan"][0]["ventes"]), (an - 1, 15, 2))
        self.assertEqual(self.noter(date_rp=f"{an + 5:04d}-01-01").status_code, 400)
        self.assertEqual(self.noter(prix_petits=-1).status_code, 400)
        registre = self.ok(self.client.delete(f"/api/ventes/{registre['ventes'][0]['id']}"))
        self.assertEqual(registre["total"], 10)


class TestContrats(Base):
    CONTRAT = {"title": "Escorter le convoi", "description": "Du port au château", "type": "escorte", "recompense_petits": 50}

    def proposer(self, **champs):
        return self.en("chef").post("/api/contrats/create", json={**self.CONTRAT, **champs})

    def agir(self, nom, action, attendu=200, **champs):
        r = self.en(nom).post(f"/api/contrats/{self.contrat['id']}/{action}", json=champs)
        self.assertEqual(r.status_code, attendu, r.text)
        return r.json()

    def test_auteur_qui_livre(self):
        """Le surplus d'une ville : l'auteur livre, celui qui accepte paie et confirme ; modifier n'y change rien."""
        self.contrat = self.ok(self.proposer(auteur_execute=True))
        corps = {**self.CONTRAT, "title": "Vendre du fer"}
        self.assertTrue(self.ok(self.en("chef").put(f"/api/contrats/{self.contrat['id']}", json=corps))["auteur_execute"])
        self.agir("membre", "accepter")
        self.agir("membre", "terminer", 400)
        self.agir("chef", "terminer")
        self.assertEqual(self.agir("membre", "confirmer")["status"], "rempli")
        self.assertIn("Contrat rempli : réclamez votre récompense en jeu", self.notifs("chef"))

    def test_parcours(self):
        self.contrat = self.ok(self.proposer(ville_id=self.ids["ville"]))
        self.agir("chef", "accepter", 400)
        self.agir("membre", "accepter")
        self.agir("inconnu", "accepter", 400)
        self.agir("inconnu", "terminer", 400)
        self.agir("membre", "terminer")
        self.agir("chef", "renvoyer", 400)
        self.assertEqual(self.agir("chef", "renvoyer", motif="Il manque un chariot")["note"], "Il manque un chariot")
        self.agir("membre", "terminer")
        self.assertEqual(self.agir("chef", "confirmer")["status"], "rempli")
        self.agir("chef", "annuler", 400, motif="Trop tard")
        self.assertIn("Contrat rempli : réclamez votre récompense en jeu", self.notifs("membre"))
        self.assertEqual(len(self.notifs("chef")), 3)

    def test_abandon_annulation_et_date(self):
        self.contrat = self.ok(self.proposer())
        self.agir("membre", "accepter")
        self.assertEqual(self.agir("membre", "abandonner")["status"], "ouvert")
        self.agir("inconnu", "accepter")
        self.agir("chef", "annuler", 400)
        self.agir("modo", "annuler", motif="Hors sujet")
        self.assertEqual(len([t for t in self.notifs("chef") if t == "Contrat annulé"]), 1)
        self.assertEqual(self.proposer(fin_rp="0001-01-01").status_code, 400)
        self.assertEqual(self.proposer(recompense_petits=0).status_code, 400)
        self.contrat = self.ok(self.proposer())
        with Session(self.engine) as db:
            db.get(models.Contrats, self.contrat["id"]).fin_rp = dt.date(1, 1, 1)
            db.commit()
        self.agir("membre", "accepter", 400)

    def test_compte_supprime(self):
        self.contrat = self.ok(self.proposer())
        self.agir("membre", "accepter")
        with Session(self.engine) as db:
            crud.delete_user(db, self.ids["user_membre"])
            contrat = db.get(models.Contrats, self.contrat["id"])
            self.assertEqual((contrat.status, contrat.preneur_id), ("ouvert", None))


class TestContratsAnnonces(TestAnnonces):
    """Répondre à une petite annonce en proposant un contrat."""
    # Seulement les tests propres à cette classe
    test_droits_et_saisie = test_prix_de_depart = test_repondre_puis_fermer = test_modifier = test_repondre_en_son_nom = test_repondre_avec_sa_deuxieme_civilisation = test_conclue_par_la_cession = None

    def proposer(self, nom, annonce, **champs):
        return self.en(nom).post("/api/contrats/create", json={**TestContrats.CONTRAT, "type": "livraison", "annonce_id": annonce["id"], **champs})

    def agir(self, nom, contrat, action, attendu=200, **champs):
        r = self.en(nom).post(f"/api/contrats/{contrat['id']}/{action}", json=champs)
        self.assertEqual(r.status_code, attendu, r.text)
        return r.json()

    def liste(self, nom):
        return [c["id"] for c in self.ok(self.en(nom).get("/api/contrats/list"))]

    def test_annonce_qui_cherche(self):
        """L'auteur livre, le dirigeant qui accepte paie et confirme."""
        annonce = self.ok(self.publier(item=self.item()))
        self.assertEqual(self.proposer("chef", annonce).status_code, 400)
        contrat = self.ok(self.proposer("inconnu", annonce))
        self.assertTrue(contrat["auteur_execute"])
        self.assertEqual(contrat["annonce"]["id"], annonce["id"])
        self.assertEqual(self.proposer("inconnu", annonce).status_code, 400)   # une seule à la fois
        autre = self.ok(self.proposer("membre", annonce))
        self.assertEqual(len(self.notifs("chef")), 2)
        # Entre les deux côtés seulement
        self.assertEqual((self.liste(None), self.liste("membre")), ([], [autre["id"]]))
        self.assertCountEqual(self.liste("chef"), [contrat["id"], autre["id"]])
        vues = {nom: self.ok(self.en(nom).get("/api/annonces/list"))[0] for nom in (None, "chef", "membre")}
        self.assertEqual({nom: (len(a["contrats"]), a["peut_proposer_contrat"]) for nom, a in vues.items()}, {None: (0, True), "chef": (2, False), "membre": (1, False)})
        self.agir("membre", contrat, "accepter", 400)
        self.agir("chef", contrat, "accepter")
        # L'annonce est conclue, l'autre proposition close
        self.assertEqual(self.ok(self.en("chef").get("/api/annonces/list")), [])
        self.assertIn("Contrat clos sans suite", self.notifs("membre"))
        self.agir("chef", autre, "accepter", 400)
        self.assertEqual(self.liste(None), [contrat["id"]])
        self.agir("chef", contrat, "terminer", 400)
        self.agir("inconnu", contrat, "terminer")
        self.agir("inconnu", contrat, "confirmer", 400)
        self.assertEqual(self.agir("chef", contrat, "confirmer")["status"], "rempli")
        self.assertIn("Contrat rempli : réclamez votre récompense en jeu", self.notifs("inconnu"))

    def test_annonce_qui_offre_puis_abandon(self):
        """L'auteur paie, le dirigeant livre ; abandonné, le contrat est clos."""
        annonce = self.ok(self.publier(item=self.item(), sens="offre"))
        contrat = self.ok(self.proposer("inconnu", annonce))
        self.assertFalse(contrat["auteur_execute"])
        self.agir("chef", contrat, "accepter")
        self.assertIn("terminer", self.ok(self.en("chef").get("/api/contrats/list"))[0]["actions"])
        self.assertEqual(self.agir("chef", contrat, "abandonner", motif="Plus de fer")["status"], "annule")

    def test_refus_et_annonce_retiree(self):
        annonce = self.ok(self.publier(item=self.item()))
        contrat = self.ok(self.proposer("inconnu", annonce))
        self.assertEqual(self.agir("chef", contrat, "refuser", motif="Trop cher")["note"], "Trop cher")
        self.assertEqual(self.liste(None), [])
        contrat = self.ok(self.proposer("inconnu", annonce))
        self.ok(self.en("chef").delete(f"/api/annonces/{annonce['id']}"))
        self.agir("chef", contrat, "accepter", 400)
        self.assertEqual(self.proposer("membre", annonce).status_code, 400)

    def test_nettoyage(self):
        accepte, attente = (self.ok(self.publier(item=self.item())) for _ in range(2))
        contrats = [self.ok(self.proposer("inconnu", a)) for a in (accepte, attente)]
        self.agir("chef", contrats[0], "accepter")
        with Session(self.engine) as db:
            crud.delete_civilisation(db, schemas.Users(**db.get(models.Users, self.ids["user_chef"]).model_dump()), self.ids["civ"])
            etats = [db.get(models.Contrats, c["id"]) for c in contrats]
            self.assertEqual([(c.status, c.annonce_id) for c in etats], [("en_cours", None), ("annule", None)])


class TestSalonMarches(Base):
    """Annonces et contrats dans le salon Discord « marches » : seulement ce qui est public."""

    def salon(self):
        textes = [x["content"] for x in self.envois() if x["channel"] == "marches"]
        nouveaux, self.lus = textes[getattr(self, "lus", 0):], len(textes)
        return nouveaux

    def publier(self, **champs):
        from api.services.score_rp import catalogue
        return self.ok(self.en("chef").post("/api/annonces/create", json={
            "civilisation_id": self.ids["civ"], "sens": "cherche", "item": next(iter(catalogue.ITEMS_BRUTS)), "nombre": 4, **champs}))

    def contrat(self, nom, **champs):
        return self.ok(self.en(nom).post("/api/contrats/create", json={**TestContrats.CONTRAT, **champs}))

    def agir(self, nom, contrat, action, **champs):
        self.ok(self.en(nom).post(f"/api/contrats/{contrat['id']}/{action}", json=champs))
        return self.salon()

    def test_annonce(self):
        annonce = self.publier(prix_petits=8, message="Avant l'hiver")
        texte, = self.salon()
        for morceau in ("Nouvelle annonce", "**Aube** cherche **4 × ", "Prix de départ : 1 tetra", "Avant l'hiver"):
            self.assertIn(morceau, texte)
        url = f"/api/annonces/{annonce['id']}"
        self.ok(self.en("membre").post(f"{url}/repondre", json={"message": "J'en ai"}))
        self.assertEqual(self.salon(), [])                              # réponse privée
        corps = {"sens": "cherche", "item": annonce["item"], "nombre": 2}
        self.ok(self.en("chef").put(url, json=corps))
        self.ok(self.client.put(url, json=corps))                       # rien de changé
        self.assertEqual([t.split("\n")[0] for t in self.salon()], ["📢 Annonce modifiée"])
        self.ok(self.client.delete(url))
        self.ok(self.client.delete(url))
        self.assertEqual([t.split("\n")[0] for t in self.salon()], ["📢 Annonce retirée"])

    def test_contrat(self):
        contrat = self.contrat("chef", ville_id=self.ids["privee"])
        texte, = self.salon()
        for morceau in ("Nouveau contrat", "**chef** propose un contrat : **Escorter le convoi**", "Paiement : 6 tetras et 2 petits tetras"):
            self.assertIn(morceau, texte)
        self.assertNotIn("Secrète", texte)                              # ville privée
        self.assertIn("**membre** accepte", self.agir("membre", contrat, "accepter")[0])
        texte, = self.agir("membre", contrat, "abandonner", motif="Malade")
        self.assertIn("**membre** abandonne le contrat **Escorter le convoi** : il est de nouveau ouvert", texte)
        self.assertNotIn("Malade", texte)
        self.agir("membre", contrat, "accepter")
        self.assertEqual(self.agir("membre", contrat, "terminer"), [])
        self.assertIn("Contrat rempli", self.agir("chef", contrat, "confirmer")[0])
        self.assertIn("Contrat annulé", self.agir("chef", (self.contrat("chef"), self.salon())[0], "annuler")[0])

    def test_contrat_en_reponse(self):
        annonce = self.publier()
        self.salon()
        refuse, garde = (self.contrat(nom, annonce_id=annonce["id"]) for nom in ("membre", "inconnu"))
        self.assertEqual(self.agir("chef", refuse, "refuser"), [])      # entre les deux côtés jusqu'à l'accord
        texte, = self.agir("chef", garde, "accepter")
        self.assertIn("En réponse à : Aube cherche 4 × ", texte)


class TestConseils(Base):
    def conseils(self, nom="chef"):
        return {c["cle"]: c for c in self.ok(self.en(nom).get(f"/api/score-rp/ville/{self.ids['ville']}"))["conseils"]}

    def test_logement_et_soldats(self):
        self.declarer("caserne")
        self.assertEqual(self.conseils()["plafond"]["action"]["genre"], "declarer")
        self.declarer("mine", production={"fer": 6})
        self.assertIn("logement", self.conseils())
        self.assertNotIn("conseils", self.ok(self.en("inconnu").get(f"/api/score-rp/ville/{self.ids['ville']}")))

    def test_atelier_sans_source_puis_a_l_arret(self):
        for _ in range(3):
            self.declarer("immeuble")
        forge = self.declarer("forge")
        cle = next(c for c in self.conseils() if c.startswith("arret-"))
        self.assertEqual(self.conseils()[cle]["action"], {"genre": "declarer", "type": "mine"})
        self.declarer("mine", production={"fer": 3, "charbon": 3})
        self.declarer("foret")
        self.assertEqual(self.conseils()[cle]["action"]["genre"], "production", forge)

    def test_ville_vide(self):
        self.assertEqual(self.conseils(), {})


class TestNettoyage(Base):
    def test_civilisation_supprimee(self):
        self.ok(self.en("inconnu").put(f"/api/notifications/abonnements/civilisation/{self.ids['civ']}"))
        with Session(self.engine) as db:
            releves.relever(db)
            annonce = models.AnnoncesCommerce(civilisation_id=self.ids["civ"], sens="offre", item="ble", nombre=1, expire_at=dt.datetime.now() + dt.timedelta(days=1))
            db.add(annonce)
            db.commit()
            db.add(models.AnnoncesReponses(annonce_id=annonce.id, civilisation_id=self.ids["autre"]))
            db.commit()
            chef = schemas.Users(**db.get(models.Users, self.ids["user_chef"]).model_dump())
            crud.delete_civilisation(db, chef, self.ids["civ"])
            for table in (models.Abonnements, models.AnnoncesCommerce, models.AnnoncesReponses):
                self.assertEqual(db.exec(select(table)).all(), [])
            self.assertEqual({r.civilisation_id for r in db.exec(select(models.CivilisationReleves)).all()}, {self.ids["autre"]})


del Base, BaseApi  # classes de base : rien à lancer ici
