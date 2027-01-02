"""Dates du RP, années négatives comprises.

`datetime.date` commence à l'an 1. Une date plus ancienne (« 12 mars de l'an -42 ») est une `DateAvantAn1`, écrite
« -0042-03-12 » ; les autres restent des `datetime.date`. Les deux se comparent et se trient ensemble.
Il n'y a pas d'an 0 : l'an -1 précède l'an 1. Les jours valides sont ceux de la même année positive.

- `DateRp` : type des champs des schémas (api/db/schemas.py) ;
- `DateRpSQL` : type des colonnes (api/db/models.py), DATE comme avant : rien à migrer.
  En SQL, deux dates négatives d'années différentes ne se trient pas dans l'ordre (texte) : trier en Python.
"""
import datetime as dt
import re
from typing import Annotated, Any

from pydantic import PlainSerializer, PlainValidator, WithJsonSchema
from pydantic_core import core_schema
from sqlalchemy.types import UserDefinedType

_NEGATIVE = re.compile(r"-(\d{4})-(\d{2})-(\d{2})(?:T.*)?")


class DateAvantAn1(str):
    """Date d'une année négative. C'est aussi son texte ISO : elle part telle quelle en JSON."""
    __slots__ = ()

    def __new__(cls, year: int, month: int, day: int):
        if year >= 0:
            raise ValueError("L'année doit être négative")
        return super().__new__(cls, f"-{dt.date(-year, month, day).isoformat()}")  # refuse un 31 février

    def __getnewargs__(self):
        return self.year, self.month, self.day

    @property
    def year(self) -> int:
        return -int(self[1:5])

    @property
    def month(self) -> int:
        return int(self[6:8])

    @property
    def day(self) -> int:
        return int(self[9:11])

    def isoformat(self) -> str:
        return str.__str__(self)

    def __eq__(self, autre):
        return str.__eq__(self, autre) if isinstance(autre, str) else NotImplemented

    __hash__ = str.__hash__

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        return core_schema.is_instance_schema(cls, serialization=core_schema.to_string_ser_schema(when_used="json"))

    def __lt__(self, autre):
        if isinstance(autre, dt.date):
            return True
        if isinstance(autre, DateAvantAn1):
            return (self.year, self.month, self.day) < (autre.year, autre.month, autre.day)
        return NotImplemented

    # Écrits ici : str a déjà ces opérateurs, dans l'ordre alphabétique
    def __gt__(self, autre):
        if isinstance(autre, dt.date):
            return False
        return autre < self if isinstance(autre, DateAvantAn1) else NotImplemented

    def __le__(self, autre):
        return self == autre or self < autre

    def __ge__(self, autre):
        return self == autre or self > autre


def lire_date_rp(valeur: Any) -> dt.date | DateAvantAn1:
    """Date RP d'un texte ISO (une heure éventuelle est ignorée) ; ValueError si ce n'en est pas une."""
    if isinstance(valeur, DateAvantAn1):
        return valeur
    if isinstance(valeur, dt.datetime):
        return valeur.date()
    if isinstance(valeur, dt.date):
        return valeur
    if not isinstance(valeur, str):
        raise ValueError("Date RP invalide")
    negative = _NEGATIVE.fullmatch(valeur.strip())
    if negative:
        an, mois, jour = map(int, negative.groups())
        return DateAvantAn1(-an, mois, jour)
    return dt.datetime.fromisoformat(valeur.strip()).date()


DateRp = Annotated[
    dt.date | DateAvantAn1,
    PlainValidator(lire_date_rp),
    PlainSerializer(lambda date: date.isoformat(), when_used="json"),
    WithJsonSchema({"type": "string", "examples": ["0012-03-01", "-0042-03-12"]}),
]


class DateRpSQL(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **_):
        return "DATE"

    def bind_processor(self, dialect):
        return lambda valeur: None if valeur is None else lire_date_rp(valeur).isoformat()

    def result_processor(self, dialect, coltype):
        return lambda valeur: None if valeur is None else lire_date_rp(valeur)
