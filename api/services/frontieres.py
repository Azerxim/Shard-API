"""Frontières au fil du temps : ce qui était tracé sur la carte à une date RP donnée (vue « frontieres » de Shard-Maps).

`cartographie` ne garde que le tracé en cours. Deux tables conservent le passé :
- `tracesperiodes` : un état d'un tracé, de `debut` à `fin` (dates RP). `debut` vide : depuis la fondation de la ville,
  du quartier ou de la civilisation. `fin` vide : tracé en cours (sa forme reste lue dans `cartographie`).
- `villesrattachements` : civilisation qu'une ville a quittée, et la date RP de son départ.

Règles :
- Seules comptent les frontières (civilisation, ville, quartier) ; textes et repères n'en sont pas.
- Un tracé fait pour la première fois vaut depuis la fondation : on dessine presque toujours une ville après coup.
  Un tracé ajouté plus tard à une fiche déjà dessinée vaut à partir du jour RP où il est ajouté.
- Une retouche dans les DELAI_CORRECTION qui suivent un tracé le corrige, sans laisser d'état passé.
- Un tracé antérieur à cette table (aucune ligne) vaut depuis la fondation.
- Une fiche supprimée emporte son passé ; une fiche privée n'est jamais montrée.
"""
import datetime as dt

from sqlmodel import Session, col, select

from ..db import models
from . import temporalite

TYPES = ("civilisation", "ville", "quartier")
FORMES_IGNOREES = ("Marker", "Text")
DELAI_CORRECTION = dt.timedelta(hours=7)  # un mois RP

#region Enregistrement

def _suivi(trace) -> bool:
    return trace is not None and trace.type in TYPES and trace.shape_type not in FORMES_IGNOREES


def _recent(ligne) -> bool:
    return ligne is not None and dt.datetime.now() - ligne.created_at < DELAI_CORRECTION


def _en_cours(db: Session, cartographie_id: int):
    P = models.TracesPeriodes
    return db.exec(select(P).where(P.cartographie_id == cartographie_id, col(P.fin).is_(None))).first()


def _ouvrir(db: Session, trace, debut: dt.date | None):
    db.add(models.TracesPeriodes(cartographie_id=trace.id, type=trace.type, type_id=trace.type_id, debut=debut))


def _premier_trace(db: Session, trace) -> bool:
    # Aucun état passé, et aucun autre tracé que ceux dessinés dans la même séance
    P, C = models.TracesPeriodes, models.Cartographie
    if db.exec(select(P).where(P.type == trace.type, P.type_id == trace.type_id, col(P.fin).is_not(None))).first():
        return False
    autres = db.exec(select(C).where(C.type == trace.type, C.type_id == trace.type_id, C.id != trace.id)).all()
    return all(_recent(_en_cours(db, autre.id)) for autre in autres if _suivi(autre))


def _fermer(db: Session, trace):
    """Range l'état `trace` dans le passé, jusqu'au jour RP présent ; effacé peu après son dessin, il ne laisse rien."""
    ligne = _en_cours(db, trace.id)
    if _recent(ligne):
        db.delete(ligne)
        return
    ligne = ligne or models.TracesPeriodes(cartographie_id=trace.id, type=trace.type, type_id=trace.type_id)
    ligne.fin = temporalite.date_rp_du_jour()
    ligne.dimension_id, ligne.shape_type = trace.dimension_id, trace.shape_type
    ligne.coordinates, ligne.color = trace.coordinates, trace.color
    db.add(ligne)


def noter(db: Session, avant, apres):
    """Création (avant vide), modification ou suppression (apres vide) d'un tracé, déjà enregistrée. `avant` est une
    copie (crud_historique.copie_trace). Un échec n'empêche jamais la modification de la carte."""
    try:
        meme_fiche = avant is not None and apres is not None and (avant.type, avant.type_id) == (apres.type, apres.type_id)
        if meme_fiche and _suivi(avant) and _suivi(apres):
            if (avant.coordinates, avant.shape_type, avant.dimension_id) == (apres.coordinates, apres.shape_type, apres.dimension_id):
                return
            if _recent(_en_cours(db, avant.id)):
                return  # correction : le tracé garde sa date de début
            _fermer(db, avant)
            _ouvrir(db, apres, temporalite.date_rp_du_jour())
        else:
            if _suivi(avant):
                _fermer(db, avant)
                db.flush()
            if _suivi(apres):
                _ouvrir(db, apres, None if _premier_trace(db, apres) else temporalite.date_rp_du_jour())
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"Frontières au fil du temps : tracé non enregistré : {e}")
    finally:
        if apres is not None:
            db.refresh(apres)


def noter_transfert(db: Session, ville_id: int, ancienne_id: int | None, nouvelle_id: int | None):
    """La ville passe d'une civilisation à une autre ; le commit reste à l'appelant."""
    R = models.VillesRattachements
    ancienne = db.get(models.Civilisations, ancienne_id) if ancienne_id else None
    if not ancienne or ancienne_id == nouvelle_id:
        return
    dernier = db.exec(select(R).where(R.ville_id == ville_id).order_by(col(R.id).desc())).first()
    if _recent(dernier):
        # Passage de quelques heures : il ne compte pas ; un retour au point de départ efface le tout
        if dernier.civilisation_id == nouvelle_id:
            db.delete(dernier)
        return
    db.add(R(ville_id=ville_id, civilisation_id=ancienne.id, civilisation_title=ancienne.title,
             civilisation_color=ancienne.color, fin=temporalite.date_rp_du_jour()))


def oublier(db: Session, type: str, type_id: int):
    """Fiche supprimée : son passé disparaît avec elle ; le commit reste à l'appelant."""
    if type not in TYPES:
        return
    P, R = models.TracesPeriodes, models.VillesRattachements
    for ligne in db.exec(select(P).where(P.type == type, P.type_id == type_id)).all():
        db.delete(ligne)
    if type == "ville":
        for ligne in db.exec(select(R).where(R.ville_id == type_id)).all():
            db.delete(ligne)

#endregion
#region Lecture

def _fondation(date: dt.date | None, repli: dt.date | None, cree_le: dt.datetime | None, aujourdhui: dt.date):
    """(date, estimée) : date saisie ; à défaut celle de la fiche parente, puis le jour RP de l'inscription sur le site.
    Une fondation annoncée pour plus tard compte dès aujourd'hui, comme sur les autres vues de la carte."""
    if date:
        return min(date, aujourdhui), False
    if repli is None and cree_le:
        repli = temporalite.date_rp_du_jour(cree_le.astimezone())
    return min(repli or aujourdhui, aujourdhui), True


def chronologie(db: Session, dimension: str) -> dict:
    """{ aujourdhui, civilisations, villes, quartiers, traces } d'une dimension (son lien : « tetrago ») ; dates RP ISO.

    civilisations : { id: { title, color, icon } } ; villes : { id, title, is_capital, x, z, debut, estimee,
    rattachements: [{ civilisation_id, title, color, debut, fin }] } ; quartiers : { id, title, ville_id, x, z, debut,
    estimee } ; traces : { type, type_id, shape_type, coordinates, color, debut, fin }."""
    aujourdhui = temporalite.date_rp_du_jour()
    reponse = {"aujourdhui": aujourdhui, "civilisations": {}, "villes": [], "quartiers": [], "traces": []}
    dim = next((d for d in db.exec(select(models.Dimensions)).all() if (d.link or "").lower() == dimension.lower()), None)
    if not dim:
        return reponse

    toutes = {c.id: c for c in db.exec(select(models.Civilisations)).all()}
    publiques = {ID: c for ID, c in toutes.items() if c.is_public}
    reponse["civilisations"] = {ID: {"title": c.title, "color": c.color, "icon": c.icon} for ID, c in publiques.items()}
    fondations = {("civilisation", ID): _fondation(c.date_founded, None, c.created_at, aujourdhui)[0] for ID, c in publiques.items()}

    departs = {}
    for r in db.exec(select(models.VillesRattachements).order_by(models.VillesRattachements.id)).all():
        departs.setdefault(r.ville_id, []).append(r)

    villes = {}
    for v in db.exec(select(models.Villes)).all():
        civ = publiques.get(v.civilisation_id)
        if not civ or v.is_public is False:
            continue
        villes[v.id] = v
        debut, estimee = _fondation(v.founded_date, fondations[("civilisation", civ.id)], v.created_at, aujourdhui)
        fondations[("ville", v.id)] = debut
        if v.dimension_id != dim.id:
            continue
        periodes, depuis = [], None
        for r in departs.get(v.id, []):
            ancienne = toutes.get(r.civilisation_id)
            cachee = ancienne is not None and not ancienne.is_public
            periodes.append({"civilisation_id": r.civilisation_id if r.civilisation_id in publiques else None,
                             "title": None if cachee else (ancienne.title if ancienne else r.civilisation_title),
                             "color": None if cachee else (ancienne.color if ancienne else r.civilisation_color),
                             "debut": depuis, "fin": r.fin})
            depuis = r.fin
        periodes.append({"civilisation_id": civ.id, "title": civ.title, "color": civ.color, "debut": depuis, "fin": None})
        reponse["villes"].append({"id": v.id, "title": v.title, "is_capital": bool(v.is_capital), "x": v.x, "z": v.z,
                                  "debut": debut, "estimee": estimee, "rattachements": periodes})

    for q in db.exec(select(models.Quartiers)).all():
        ville = villes.get(q.ville_id)
        if not ville or q.is_public is False:
            continue
        debut, estimee = _fondation(q.founded_date, fondations[("ville", ville.id)], q.created_at, aujourdhui)
        fondations[("quartier", q.id)] = debut
        if ville.dimension_id == dim.id:
            reponse["quartiers"].append({"id": q.id, "title": q.title, "ville_id": ville.id, "x": q.x, "z": q.z,
                                         "debut": debut, "estimee": estimee})

    P, C = models.TracesPeriodes, models.Cartographie
    lignes = db.exec(select(P).order_by(P.id)).all()
    ouvertes = {p.cartographie_id: p for p in lignes if p.fin is None}
    etats = [(p, p.debut, p.fin) for p in lignes if p.fin is not None]
    etats += [(c, ouvertes[c.id].debut if c.id in ouvertes else None, None)
              for c in db.exec(select(C).where(col(C.type).in_(TYPES))).all() if _suivi(c)]
    for etat, debut, fin in etats:
        fondation = fondations.get((etat.type, etat.type_id))
        if fondation is None or etat.dimension_id != dim.id:
            continue
        # Date de fondation avancée ou reculée après coup : le tracé ne précède jamais sa fiche
        debut = max(debut, fondation) if debut else fondation
        if fin and fin <= debut:
            continue
        reponse["traces"].append({"type": etat.type, "type_id": etat.type_id, "shape_type": etat.shape_type,
                                  "coordinates": etat.coordinates, "color": etat.color, "debut": debut, "fin": fin})
    return reponse

#endregion
