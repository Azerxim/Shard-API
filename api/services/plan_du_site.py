"""
Plan du site des fiches (GET /api/sitemap.xml) : les adresses du site (ShardUI-2) lisibles sans compte.

- Les pages fixes sont dans ShardUI-2/public/sitemap.xml ; robots.txt annonce les deux plans.
- Une fiche privée n'y est jamais, ni une ville ou un quartier dont la civilisation (ou la ville) est privée, un écrit
  privé, réservé ou à paraître (services/acces_ecrits.py), une guerre non validée, une élection annulée ou celle d'une
  entité privée. Les profils des joueurs n'y sont pas.
- lastmod n'est donné que si la date de modification est connue (historique, ou updated_at d'un personnage).
"""
from xml.sax.saxutils import escape

from sqlmodel import Session, func, select

from ..db import models
from .acces_ecrits import Lecteur
from .crud_conflits import GUERRE_STATUTS_PUBLICS
from .envoi_notifications import _site

# Limite du protocole sitemaps.org pour un fichier
MAX_ADRESSES = 50000


def _publiques(db: Session, model) -> dict:
    return {f.id: f for f in db.exec(select(model).order_by(model.id)).all() if f.is_public is not False}


def adresses(db: Session) -> list[tuple]:
    """[(chemin, date de modification ou None)]"""
    historique = models.HistoriqueModifications
    dates = {
        (type_, id_): date for type_, id_, date in db.exec(
            select(historique.entity_type, historique.entity_id, func.max(historique.created_at))
            .group_by(historique.entity_type, historique.entity_id)
        ).all()
    }
    civilisations = _publiques(db, models.Civilisations)
    religions = _publiques(db, models.Religions)
    alliances = _publiques(db, models.Alliances)
    villes = {i: v for i, v in _publiques(db, models.Villes).items() if v.civilisation_id in civilisations}
    quartiers = {i: q for i, q in _publiques(db, models.Quartiers).items() if q.ville_id in villes}

    plan = [(f"/civilisation/{i}", dates.get(("civilisation", i))) for i in civilisations]
    plan += [(f"/civilisation/{v.civilisation_id}/ville/{i}", dates.get(("ville", i))) for i, v in villes.items()]
    plan += [(f"/quartier/{i}", dates.get(("quartier", i))) for i in quartiers]
    plan += [(f"/religion/{i}", dates.get(("religion", i))) for i in religions]
    plan += [(f"/commerce/{i}", dates.get(("commerce", i))) for i in _publiques(db, models.Commerces)]
    plan += [(f"/alliance/{i}", dates.get(("alliance", i))) for i in alliances]

    guerres = select(models.Guerres.id).where(models.Guerres.status.in_(GUERRE_STATUTS_PUBLICS)).order_by(models.Guerres.id)
    plan += [(f"/guerre/{i}", None) for i in db.exec(guerres).all()]

    for personnage in db.exec(select(models.Personnages).order_by(models.Personnages.id)).all():
        connues = [d for d in (personnage.updated_at, dates.get(("personnage", personnage.id))) if d]
        plan.append((f"/personnage/{personnage.id}", max(connues) if connues else None))
    plan += [(f"/maison/{i}", None) for i in db.exec(select(models.Maisons.id).order_by(models.Maisons.id)).all()]

    entites = {"civilisation": civilisations, "religion": religions, "alliance": alliances}
    scrutins = select(models.Scrutins).where(models.Scrutins.status != "annule").order_by(models.Scrutins.id)
    plan += [(f"/election/{s.id}", None) for s in db.exec(scrutins).all() if s.entity_id in entites.get(s.entity_type, {})]

    lecteur = Lecteur(db)  # visiteur sans compte
    for support, model in (("livre", models.Livres), ("journal", models.Journaux)):
        ecrits = db.exec(select(model).order_by(model.id)).all()
        plan += [(f"/bibliotheque/{support}/{e.id}", None) for e in ecrits if lecteur.peut_lire(support, e)]
    recueils = select(models.Recueils).where(models.Recueils.is_public == True).order_by(models.Recueils.id)  # noqa: E712
    plan += [(f"/bibliotheque/recueil/{r.id}", r.updated_at) for r in db.exec(recueils).all()]
    return plan[:MAX_ADRESSES]


def xml(db: Session) -> str:
    site = _site()
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for chemin, date in adresses(db):
        lastmod = f"<lastmod>{date.date().isoformat()}</lastmod>" if date else ""
        lignes.append(f"  <url><loc>{escape(site + chemin)}</loc>{lastmod}</url>")
    lignes.append("</urlset>")
    return "\n".join(lignes) + "\n"
