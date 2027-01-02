"""
Tests des dates RP à année négative (api/core/date_rp.py) : lecture, ordre, base, JSON, chroniques.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_dates_rp -v
"""
import copy
import datetime as dt
import json
import pickle
import unittest

from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select

from api.core.date_rp import DateAvantAn1, lire_date_rp
from api.db import models, schemas
from api.services import crud_chroniques, temporalite


class TestDateRp(unittest.TestCase):
    def test_lecture(self):
        date = lire_date_rp("-0042-03-12")
        self.assertEqual((date.year, date.month, date.day), (-42, 3, 12))
        self.assertEqual(date.isoformat(), "-0042-03-12")
        self.assertEqual(lire_date_rp("-0042-03-12T00:00:00"), date)
        self.assertEqual(lire_date_rp("0012-03-01T00:00:00"), dt.date(12, 3, 1))
        for faux in ("0000-01-01", "-0000-01-01", "-0042-02-31", "-42-03-12", "-0042-13-01", "hier", 12):
            with self.subTest(faux), self.assertRaises(ValueError):
                lire_date_rp(faux)

    def test_ordre(self):
        ordre = [lire_date_rp(d) for d in ("-0100-06-01", "-0042-03-12", "-0042-11-01", "-0001-12-31", "0001-01-01", "0412-01-01")]
        self.assertEqual(sorted(reversed(ordre)), ordre)
        for avant, apres in zip(ordre, ordre[1:]):
            self.assertTrue(avant < apres and avant <= apres and apres > avant and apres >= avant and avant != apres)
            self.assertFalse(avant > apres or avant >= apres or apres < avant or apres <= avant or avant == apres)
        self.assertEqual(min(ordre[1], dt.date(3, 1, 1)), ordre[1])
        self.assertEqual(copy.deepcopy(ordre[0]), ordre[0])
        self.assertEqual(pickle.loads(pickle.dumps(ordre[0])), ordre[0])

    def test_texte(self):
        self.assertEqual(temporalite.date_rp_texte(DateAvantAn1(-42, 3, 1)), "1er mars de l'an -42")

    def test_schemas(self):
        corps = schemas.ChroniqueFait(title="Le Déluge", date_rp="-0300-01-02")
        self.assertEqual(json.loads(corps.model_dump_json())["date_rp"], "-0300-01-02")
        self.assertEqual(jsonable_encoder({"d": corps.date_rp, "e": corps})["d"], "-0300-01-02")
        self.assertIsNone(schemas.CommerceCreate(title="a", date_founded="").date_founded)
        for faux in ("0000-01-01", "", None):
            with self.subTest(faux), self.assertRaises(ValidationError):
                schemas.ChroniqueFait(title="Le Déluge", date_rp=faux)

    def test_base_et_chroniques(self):
        moteur = create_engine("sqlite://")
        SQLModel.metadata.create_all(moteur)
        with Session(moteur) as db:
            for titre, date in (("b", "-0042-03-12"), ("d", "0003-01-01"), ("a", "-0300-01-02"), ("c", "-0001-12-31")):
                db.add(models.ChroniquesFaits(title=titre, date=dt.date.today(), date_rp=lire_date_rp(date), created_by=1))
            db.commit()
            brut = db.connection().execute(text("SELECT date_rp FROM chroniquesfaits WHERE title = 'b'")).scalar()
            self.assertEqual(brut, "-0042-03-12")
            fait = db.exec(select(models.ChroniquesFaits).where(models.ChroniquesFaits.title == "b")).one()
            self.assertEqual(fait.date_rp, DateAvantAn1(-42, 3, 12))
            self.assertEqual(jsonable_encoder(fait)["date_rp"], "-0042-03-12")
            frise = crud_chroniques.chroniques(db)
            self.assertEqual([e["title"] for e in frise], ["d", "c", "b", "a"])


if __name__ == "__main__":
    unittest.main()
