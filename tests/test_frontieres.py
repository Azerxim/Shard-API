"""
Tests des frontières au fil du temps (services/frontieres.py), sans réseau.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_frontieres -v
"""
import datetime as dt
from unittest import mock

from sqlmodel import Session, select

from api.db import models
from api.routes import cartographie as r_cartographie
from api.services import crud, frontieres, temporalite
from tests import test_score_rp_api

CARRE = "[[0,0],[0,10],[10,10],[10,0]]"
GRAND = "[[0,0],[0,50],[50,50],[50,0]]"


class FrontieresTest(test_score_rp_api.BaseApi):
    def setUp(self):
        super().setUp()
        self.client.app.include_router(r_cartographie.router)
        with Session(self.engine) as db:
            dim = models.Dimensions(title="Surface", link="tetrago")
            db.add(dim)
            db.commit()
            self.dim = dim.id
            ville = db.get(models.Villes, self.ids["ville"])
            self.civ = ville.civilisation_id
            civ = db.get(models.Civilisations, self.civ)
            civ.is_public, civ.date_founded, civ.color = True, dt.date(2, 1, 1), "#112233"
            ville.is_public, ville.founded_date, ville.dimension_id, ville.x, ville.z = True, dt.date(3, 1, 1), dim.id, 5, 6
            db.add_all([civ, ville])
            db.commit()
        self.jour(dt.date(10, 1, 1))

    def jour(self, date):
        if hasattr(self, "patch"):
            self.patch.stop()
        self.patch = mock.patch.object(temporalite, "date_rp_du_jour", lambda maintenant=None: date)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def vieillir(self):
        # Les tracés et rattachements notés jusqu'ici ne sont plus des corrections en cours
        with Session(self.engine) as db:
            for modele in (models.TracesPeriodes, models.VillesRattachements):
                for ligne in db.exec(select(modele)).all():
                    ligne.created_at -= frontieres.DELAI_CORRECTION * 2
                    db.add(ligne)
            db.commit()

    def tracer(self, coords=CARRE, **champs):
        r = self.en("chef").post("/api/cartographie/create", json={
            "title": "", "type": "ville", "type_id": self.ids["ville"], "dimension_id": self.dim,
            "shape_type": "Polygon", "coordinates": coords, **champs})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["cartographie"]["id"]

    def modifier(self, ID, **champs):
        r = self.en("chef").put(f"/api/cartographie/update/{ID}", json=champs)
        self.assertEqual(r.status_code, 200, r.text)

    def lire(self, dimension="tetrago"):
        r = self.en(None).get(f"/api/cartographie/frontieres/{dimension}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def periodes(self):
        return [(t["coordinates"], t["debut"], t["fin"]) for t in self.lire()["traces"]]

    def test_premier_trace_depuis_la_fondation(self):
        self.tracer()
        self.tracer(GRAND)  # même séance
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", None), (GRAND, "0003-01-01", None)])

    def test_trace_ajoute_plus_tard(self):
        self.tracer()
        self.vieillir()
        self.tracer(GRAND)
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", None), (GRAND, "0010-01-01", None)])

    def test_modification_garde_l_ancien_trace(self):
        ID = self.tracer()
        self.vieillir()
        self.modifier(ID, coordinates=GRAND)
        attendu = [(CARRE, "0003-01-01", "0010-01-01"), (GRAND, "0010-01-01", None)]
        self.assertEqual(self.periodes(), attendu)
        # Retouche dans la foulée : une correction, pas un nouvel état
        retouche = "[[0,0],[0,51],[51,51],[51,0]]"
        self.modifier(ID, coordinates=retouche)
        self.assertEqual(self.periodes(), [attendu[0], (retouche, "0010-01-01", None)])
        # Plus tard, de nouveau modifiée : trois états qui se suivent
        self.vieillir()
        self.jour(dt.date(12, 1, 1))
        self.modifier(ID, coordinates=CARRE)
        self.assertEqual(self.periodes(), [attendu[0], (retouche, "0010-01-01", "0012-01-01"), (CARRE, "0012-01-01", None)])

    def test_trace_anterieur_a_la_table(self):
        with Session(self.engine) as db:
            carto = models.Cartographie(title="", type="ville", type_id=self.ids["ville"], dimension_id=self.dim, shape_type="Polygon", coordinates=CARRE)
            db.add(carto)
            db.commit()
            ID = carto.id
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", None)])
        self.modifier(ID, coordinates=GRAND)
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", "0010-01-01"), (GRAND, "0010-01-01", None)])

    def test_couleur_et_textes_ne_creent_pas_d_etat(self):
        ID = self.tracer()
        self.vieillir()
        self.modifier(ID, color="#ff0000")
        self.tracer("[1,1]", shape_type="Text", text="Ici")
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", None)])

    def test_suppression(self):
        ID = self.tracer()
        self.vieillir()
        neuf = self.tracer(GRAND)
        for trace in (ID, neuf):
            self.assertEqual(self.en("chef").delete(f"/api/cartographie/delete/{trace}").status_code, 200)
        # L'ancien reste dans le passé ; celui effacé dans la foulée ne laisse rien
        self.assertEqual(self.periodes(), [(CARRE, "0003-01-01", "0010-01-01")])

    def test_changement_de_civilisation(self):
        with Session(self.engine) as db:
            autre = models.Civilisations(title="Conquérants", color="#445566", is_public=True, date_founded=dt.date(4, 1, 1))
            db.add(autre)
            db.commit()
            autre_id = autre.id
            frontieres.noter_transfert(db, self.ids["ville"], self.civ, autre_id)
            ville = db.get(models.Villes, self.ids["ville"])
            ville.civilisation_id = autre_id
            db.add(ville)
            db.commit()
        r = next(v for v in self.lire()["villes"] if v["id"] == self.ids["ville"])["rattachements"]
        self.assertEqual([(p["civilisation_id"], p["color"], p["debut"], p["fin"]) for p in r],
                         [(self.civ, "#112233", None, "0010-01-01"), (autre_id, "#445566", "0010-01-01", None)])
        # Retour aussitôt au point de départ : comme si rien ne s'était passé
        with Session(self.engine) as db:
            frontieres.noter_transfert(db, self.ids["ville"], autre_id, self.civ)
            db.commit()
            self.assertEqual(db.exec(select(models.VillesRattachements)).all(), [])

    def test_transfert_par_la_fiche_de_la_ville(self):
        with Session(self.engine) as db:
            autre = models.Civilisations(title="Conquérants", is_public=True)
            db.add(autre)
            db.commit()
            db.add(models.CivilisationMembers(user_id=self.ids["user_chef"], civilisation_id=autre.id, role="Fondateur"))
            db.commit()
            champs = {**db.get(models.Villes, self.ids["ville"]).model_dump(), "civilisation_id": autre.id}
            crud.update_ville(db, db.get(models.Users, self.ids["user_chef"]), self.ids["ville"], mock.Mock(**champs))
            self.assertEqual([r.civilisation_id for r in db.exec(select(models.VillesRattachements)).all()], [self.civ])

    def test_fiches_privees_et_suppression_de_la_ville(self):
        self.tracer()
        with Session(self.engine) as db:
            ville = db.get(models.Villes, self.ids["ville"])
            ville.is_public = False
            db.add(ville)
            db.commit()
        donnees = self.lire()
        self.assertEqual(donnees["traces"], [])
        self.assertNotIn(self.ids["ville"], [v["id"] for v in donnees["villes"]])
        with Session(self.engine) as db:
            crud.delete_cartographies_by_types(db, "ville", self.ids["ville"])
            db.commit()
            self.assertEqual(db.exec(select(models.TracesPeriodes)).all(), [])

    def test_fondation_inconnue_ou_future(self):
        with Session(self.engine) as db:
            ville = db.get(models.Villes, self.ids["ville"])
            ville.founded_date = None
            db.add(ville)
            db.commit()
        v = next(v for v in self.lire()["villes"] if v["id"] == self.ids["ville"])
        self.assertEqual((v["debut"], v["estimee"]), ("0002-01-01", True))  # celle de la civilisation
        self.jour(dt.date(1, 6, 1))
        self.assertEqual(next(v for v in self.lire()["villes"] if v["id"] == self.ids["ville"])["debut"], "0001-06-01")

    def test_dimension_inconnue(self):
        donnees = self.lire("lune")
        self.assertEqual((donnees["villes"], donnees["traces"]), ([], []))


if __name__ == "__main__":
    import unittest
    unittest.main()
