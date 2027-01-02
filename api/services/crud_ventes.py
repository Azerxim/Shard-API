"""
Registre des ventes d'un commerce : ce que ses dirigeants (Fondateur, Admins, et ceux de son commerce dirigeant) notent
de leurs ventes en jeu, et le bilan par mois RP. Réservé à eux et aux administrateurs du site : ce sont leurs comptes.
"""
from fastapi import HTTPException
from sqlmodel import Session, col, func, select

from ..db import models
from . import crud, temporalite

VENTES_MAX = 200        # renvoyées pour une année
PRIX_MAX = 10_000_000


def _commerce(db: Session, user, ID: int) -> models.Commerces:
    commerce = crud.get_commerce_by_id(db, ID)
    if not commerce:
        raise HTTPException(status_code=404, detail="Le commerce n'existe pas")
    crud._check_commerce_rights(db, user, commerce)
    return commerce

def _texte(valeur, nom: str, maximum: int, requis: bool = False) -> str | None:
    texte = (valeur or "").strip()
    if requis and not texte:
        raise HTTPException(status_code=400, detail=f"Indiquez {nom}")
    if len(texte) > maximum:
        raise HTTPException(status_code=400, detail=f"{maximum} caractères au plus pour {nom}")
    return texte or None

def _annee(an: int) -> tuple:
    """Conditions SQL : ventes d'une année RP, négative comprise (an 0 ou hors calendrier : erreur 400)."""
    try:
        debut, fin = (temporalite.lire_date_rp(f"{'-' if an < 0 else ''}{abs(an):04d}-{jour}") for jour in ("01-01", "12-31"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Année RP invalide")
    return models.CommerceVentes.date_rp >= debut, models.CommerceVentes.date_rp <= fin

def registre(db: Session, user, commerceID: int, an: int | None = None) -> dict:
    _commerce(db, user, commerceID)
    V = models.CommerceVentes
    toutes = db.exec(select(V.date_rp, V.prix_petits).where(V.commerce_id == commerceID)).all()
    ans = sorted({date.year for date, _ in toutes}, reverse=True)
    aujourdhui = temporalite.date_rp_du_jour()
    an = an or (ans[0] if ans else aujourdhui.year)
    mois: dict[int, dict] = {}
    for date, prix in toutes:
        if date.year == an:
            ligne = mois.setdefault(date.month, {"mois": date.month, "label": temporalite.MOIS[date.month - 1], "ventes": 0, "total": 0})
            ligne["ventes"] += 1
            ligne["total"] += prix
    ventes = db.exec(select(V).where(V.commerce_id == commerceID, *_annee(an))
                     .order_by(col(V.date_rp).desc(), col(V.id).desc()).limit(VENTES_MAX)).all()
    return {
        "date_rp_du_jour": aujourdhui.isoformat(), "an": an, "ans": ans,
        "total": sum(prix for _, prix in toutes), "nombre": len(toutes),
        "total_an": sum(m["total"] for m in mois.values()), "nombre_an": sum(m["ventes"] for m in mois.values()),
        "bilan": [mois[m] for m in sorted(mois, reverse=True)],
        "ventes": [{"id": v.id, "article": v.article, "quantite": v.quantite, "prix_petits": v.prix_petits, "acheteur": v.acheteur,
                    "note": v.note, "date_rp": v.date_rp.isoformat(), "date_rp_texte": temporalite.date_rp_texte(v.date_rp)} for v in ventes],
    }

def noter(db: Session, user, body: dict) -> dict:
    commerce = _commerce(db, user, body.get("commerce_id") or 0)
    quantite, prix = body.get("quantite"), body.get("prix_petits")
    if not isinstance(quantite, int) or not 1 <= quantite <= 100_000:
        raise HTTPException(status_code=400, detail="Quantité invalide")
    if not isinstance(prix, int) or not 0 <= prix <= PRIX_MAX:
        raise HTTPException(status_code=400, detail="Prix invalide")
    date = temporalite.date_rp_du_jour()
    if body.get("date_rp"):
        try:
            date = temporalite.lire_date_rp(body["date_rp"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Date RP invalide")
        if date > temporalite.date_rp_du_jour():
            raise HTTPException(status_code=400, detail="Une vente ne se note pas à l'avance")
    db.add(models.CommerceVentes(
        commerce_id=commerce.id, article=_texte(body.get("article"), "l'article vendu", 120, requis=True), quantite=quantite, prix_petits=prix,
        acheteur=_texte(body.get("acheteur"), "l'acheteur", 100), note=_texte(body.get("note"), "la note", 300), date_rp=date, created_by=user.id))
    db.commit()
    return registre(db, user, commerce.id, date.year)

def supprimer(db: Session, user, ID: int) -> dict:
    vente = db.get(models.CommerceVentes, ID)
    if not vente:
        raise HTTPException(status_code=404, detail="La vente n'existe pas")
    _commerce(db, user, vente.commerce_id)
    commerceID, an = vente.commerce_id, vente.date_rp.year
    db.delete(vente)
    db.commit()
    reste = db.exec(select(func.count()).select_from(models.CommerceVentes).where(
        models.CommerceVentes.commerce_id == commerceID, *_annee(an))).one()
    return registre(db, user, commerceID, an if reste else None)
