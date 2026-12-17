"""
Écrits reliés aux chroniques (table chroniquescitations).

- Un fait marquant des chroniques cite un passage d'un livre (un chapitre, et le passage recopié) ou un message d'un
  journal (son identifiant Discord, et son texte recopié). Les faits restant l'affaire des modérateurs RP, eux seuls
  citent et retirent une citation (crud_conflits._require_moderateur).
- On cite depuis un fait existant, ou on inscrit un nouveau fait à partir du passage ou du message (un journal
  « Monde » propose ainsi ses messages comme faits marquants).
- Inversement, le chapitre ou le message cité affiche les faits qui le citent.
- Une citation n'est montrée qu'à qui peut lire l'écrit (services/acces_ecrits.py).
- Les citations disparaissent avec leur fait ou leur écrit ; un chapitre supprimé laisse la citation au livre.
"""
from fastapi import HTTPException
from sqlmodel import Session, select

from ..db import models, schemas
from . import acces_ecrits, crud_chroniques, crud_conflits

EXTRAIT_MAX = 1500
SUPPORTS = {"livre": models.Livres, "journal": models.Journaux}


def _infos(db: Session, citation: models.ChroniquesCitations, lecteur: acces_ecrits.Lecteur):
    ecrit = db.get(SUPPORTS.get(citation.support), citation.ecrit_id) if citation.support in SUPPORTS else None
    if not ecrit or not lecteur.peut_lire(citation.support, ecrit):
        return None
    fait = db.get(models.ChroniquesFaits, citation.fait_id)
    if not fait:
        return None
    chapitre = None
    if citation.contenu_id:
        contenu = db.get(models.LivresContenus, citation.contenu_id)
        if contenu and contenu.livre_id == ecrit.id:
            numero = 1 + sum(1 for c in db.exec(select(models.LivresContenus).where(models.LivresContenus.livre_id == ecrit.id)).all()
                             if (c.ordre, c.id) < (contenu.ordre, contenu.id))
            chapitre = {"id": contenu.id, "titre": contenu.chapitre, "numero": numero}
    return {
        "id": citation.id, "support": citation.support, "extrait": citation.extrait, "message_id": citation.message_id,
        "ecrit": {"id": ecrit.id, "title": ecrit.title, "author": ecrit.author, "categorie": ecrit.categorie,
                  "mode_lecture": getattr(ecrit, "mode_lecture", None) or "continu"},
        "chapitre": chapitre,
        "fait": {"id": fait.id, "title": fait.title, "date_rp": fait.date_rp},
    }


def _lister(db: Session, lecteur, *conditions):
    lignes = db.exec(select(models.ChroniquesCitations).where(*conditions).order_by(models.ChroniquesCitations.id)).all()
    return [info for info in (_infos(db, ligne, lecteur) for ligne in lignes) if info]


def citations_par_fait(db: Session, user=None) -> dict[int, list]:
    lecteur = acces_ecrits.Lecteur(db, user)
    resultat = {}
    for info in _lister(db, lecteur):
        resultat.setdefault(info["fait"]["id"], []).append(info)
    return resultat


def citations_de_ecrit(db: Session, support: str, ecrit_id: int, user=None):
    if support not in SUPPORTS:
        raise HTTPException(status_code=400, detail="On cite un livre ou un journal")
    lecteur = acces_ecrits.Lecteur(db, user)
    return _lister(db, lecteur, models.ChroniquesCitations.support == support, models.ChroniquesCitations.ecrit_id == ecrit_id)


def citer(db: Session, user, body: schemas.ChroniqueCitation):
    crud_conflits._require_moderateur(user)
    if body.support not in SUPPORTS:
        raise HTTPException(status_code=400, detail="On cite un livre ou un journal")
    ecrit = db.get(SUPPORTS[body.support], body.ecrit_id)
    if not ecrit:
        raise HTTPException(status_code=404, detail="Cet écrit n'existe pas")
    contenu_id = message_id = None
    if body.support == "livre":
        if body.contenu_id:
            contenu = db.get(models.LivresContenus, body.contenu_id)
            if not contenu or contenu.livre_id != ecrit.id:
                raise HTTPException(status_code=400, detail="Ce chapitre n'appartient pas au livre")
            contenu_id = contenu.id
    else:
        message_id = (body.message_id or "").strip()
        if not message_id.isdigit():
            raise HTTPException(status_code=400, detail="Indiquez le message du journal à citer")
    extrait = (body.extrait or "").strip() or None
    if extrait and len(extrait) > EXTRAIT_MAX:
        raise HTTPException(status_code=400, detail=f"Le passage cité ne dépasse pas {EXTRAIT_MAX} caractères")
    if body.fait_id:
        fait = db.get(models.ChroniquesFaits, body.fait_id)
        if not fait:
            raise HTTPException(status_code=404, detail="Ce fait marquant n'existe pas")
        fait_id = fait.id
    elif body.fait:
        fait_id = crud_chroniques.create_fait(db, user, body.fait)["fait_id"]
    else:
        raise HTTPException(status_code=400, detail="Choisissez le fait qui cite l'écrit, ou décrivez-en un nouveau")
    citation = models.ChroniquesCitations(fait_id=fait_id, support=body.support, ecrit_id=ecrit.id, contenu_id=contenu_id,
                                          message_id=message_id, extrait=extrait, created_by=user.id)
    db.add(citation)
    db.commit()
    db.refresh(citation)
    return _infos(db, citation, acces_ecrits.Lecteur(db, user))


def retirer(db: Session, user, citation_id: int):
    crud_conflits._require_moderateur(user)
    citation = db.get(models.ChroniquesCitations, citation_id)
    if not citation:
        raise HTTPException(status_code=404, detail="Cette citation n'existe pas")
    db.delete(citation)
    db.commit()
    return True


#region Nettoyage (sans commit)

def supprimer_du_fait(db: Session, fait_id: int):
    for citation in db.exec(select(models.ChroniquesCitations).where(models.ChroniquesCitations.fait_id == fait_id)).all():
        db.delete(citation)


def supprimer_de_ecrit(db: Session, support: str, ecrit_id: int):
    for citation in db.exec(select(models.ChroniquesCitations).where(models.ChroniquesCitations.support == support, models.ChroniquesCitations.ecrit_id == ecrit_id)).all():
        db.delete(citation)


def detacher_chapitre(db: Session, contenu_id: int):
    for citation in db.exec(select(models.ChroniquesCitations).where(models.ChroniquesCitations.contenu_id == contenu_id)).all():
        citation.contenu_id = None
        db.add(citation)

#endregion
