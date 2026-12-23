"""
Tests du plan du site des fiches (api/services/plan_du_site.py) sur une base en mémoire.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_plan_du_site -v
"""
import datetime as dt
import unittest
import xml.etree.ElementTree as ET

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from api.db import models as m
from api.db.database import get_db
from api.routes.plan_du_site import router
from api.services import temporalite
from api.services.envoi_notifications import _site

NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


class PlanDuSite(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        SQLModel.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def ajouter(self, fiche):
        self.db.add(fiche)
        self.db.commit()
        return fiche.id

    def plan(self):
        reponse = self.client.get("/api/sitemap.xml")
        self.assertEqual(reponse.status_code, 200)
        self.assertTrue(reponse.headers["content-type"].startswith("application/xml"))
        site, plan = _site(), {}
        for url in ET.fromstring(reponse.content).findall("s:url", NS):
            loc = url.find("s:loc", NS).text
            self.assertTrue(loc.startswith(site + "/"))
            plan[loc[len(site):]] = url.findtext("s:lastmod", None, NS)
        return plan

    def test_vide(self):
        self.assertEqual(self.plan(), {})
        self.assertEqual(self.client.head("/api/sitemap.xml").status_code, 200)

    def test_lieux_et_entites(self):
        civ = self.ajouter(m.Civilisations(title="Aube & Cie", is_public=True))
        cachee = self.ajouter(m.Civilisations(title="Cachée", is_public=False))
        val = self.ajouter(m.Villes(title="Val", civilisation_id=civ, is_public=True))
        secrete = self.ajouter(m.Villes(title="Secrète", civilisation_id=civ, is_public=False))
        self.ajouter(m.Villes(title="Chez la cachée", civilisation_id=cachee, is_public=True))
        port = self.ajouter(m.Quartiers(title="Port", ville_id=val, is_public=True))
        self.ajouter(m.Quartiers(title="Caves", ville_id=secrete, is_public=True))
        religion = self.ajouter(m.Religions(title="Aurore", is_public=True))
        self.ajouter(m.Religions(title="Culte caché", is_public=False))
        commerce = self.ajouter(m.Commerces(title="Forge", is_public=True))
        self.ajouter(m.Commerces(title="Marché noir", is_public=False))
        alliance = self.ajouter(m.Alliances(title="Pacte", is_public=True))
        self.ajouter(m.Alliances(title="Pacte secret", is_public=False))
        self.ajouter(m.HistoriqueModifications(entity_type="ville", entity_id=val, created_at=dt.datetime(2026, 12, 1)))
        self.ajouter(m.HistoriqueModifications(entity_type="ville", entity_id=val, created_at=dt.datetime(2026, 12, 20)))
        self.assertEqual(self.plan(), {
            f"/civilisation/{civ}": None, f"/civilisation/{civ}/ville/{val}": "2026-12-20", f"/quartier/{port}": None,
            f"/religion/{religion}": None, f"/commerce/{commerce}": None, f"/alliance/{alliance}": None,
        })

    def test_ecrits(self):
        demain = temporalite.date_rp_du_jour() + dt.timedelta(days=30)
        livre = self.ajouter(m.Livres(author="A", title="Ouvert", visibilite="public"))
        self.ajouter(m.Livres(author="A", title="Réservé", visibilite="reserve", is_public=True))
        self.ajouter(m.Livres(author="A", title="Privé", visibilite="prive", is_public=False))
        self.ajouter(m.Livres(author="A", title="À paraître", visibilite="public", published_date=demain))
        journal = self.ajouter(m.Journaux(author="A", title="Gazette", is_public=True))
        self.ajouter(m.Journaux(author="A", title="Intime", is_public=False))
        self.assertEqual(set(self.plan()), {f"/bibliotheque/livre/{livre}", f"/bibliotheque/journal/{journal}"})

    def test_guerres_elections_personnages(self):
        civ = self.ajouter(m.Civilisations(title="Aube", is_public=True))
        cachee = self.ajouter(m.Civilisations(title="Cachée", is_public=False))
        guerres = {s: self.ajouter(m.Guerres(title=s, status=s)) for s in ("en_attente", "en_cours", "terminee", "refusee")}

        def scrutin(entite, status):
            return self.ajouter(m.Scrutins(title="Vote", entity_type="civilisation", entity_id=entite, corps="villes", status=status,
                                           vote_debut=dt.datetime(2026, 12, 1), vote_fin=dt.datetime(2026, 12, 2)))
        election = scrutin(civ, "clos")
        scrutin(civ, "annule")
        scrutin(cachee, "clos")
        perso = self.ajouter(m.Personnages(name="Ysé", updated_at=dt.datetime(2026, 11, 5)))
        maison = self.ajouter(m.Maisons(title="Val"))
        self.assertEqual(self.plan(), {
            f"/civilisation/{civ}": None, f"/guerre/{guerres['en_cours']}": None, f"/guerre/{guerres['terminee']}": None,
            f"/election/{election}": None, f"/personnage/{perso}": "2026-11-05", f"/maison/{maison}": None,
        })


if __name__ == "__main__":
    unittest.main()
