"""Commerce entre civilisations : cessions d'items et liaisons commerciales."""
import datetime as dt

from fastapi import HTTPException
from sqlmodel import Session, select, col

from ....db import models
from ... import crud, crud_historique, crud_notifications, temporalite
from ...crud_conflits import is_moderateur
from .. import catalogue as cat
from ..calcul import Etat, calculer, etage
from .chargement import cessions_en_cours, charger
from .droits import _require_modifier, _ville_visible, peut_modifier, peut_voir_details
from .commun import _champ, _civilisation_courte, _compte_items, _entier, _noter, _ville_courte, label_item, lire_prix
from .regles import _appliquer, _voisines
from .echeances import _annoncer_cession, _notifier_commerce, cession_texte, cloturer_echues
from .lecture import _inventaire_infos

MOTIF_CESSION_MAX = 500             # explication d'une cession révoquée
CESSION_MAX = 100                   # items d'une cession : garde-fou de saisie


def _cession_infos(db: Session, user, cession: models.ScoreCessions, civilisationID: int, resultat: dict, villes: dict) -> dict:
    calcul = resultat["cessions"].get(cession.id, {})
    return {
        "id": cession.id,
        "sens": "donnee" if cession.cedant_id == civilisationID else "recue",
        "item": cession.item,
        "label": label_item(cession.item),
        "etage": etage(cession.item),
        "nombre": cession.nombre,
        "prix_petits": cession.prix_petits,
        "cedant": _civilisation_courte(db, cession.cedant_id),
        "acheteur": _civilisation_courte(db, cession.acheteur_id),
        "cedant_ville": _ville_courte(db, user, cession.cedant_ville_id, villes),
        "acheteur_ville": _ville_courte(db, user, cession.acheteur_ville_id, villes),
        "servies": calcul.get("servies", 0),
        "statut": calcul.get("statut"),
        "lien": calcul.get("lien"),
        "fin_rp": cession.fin_rp.isoformat() if cession.fin_rp else None,
        "fin_rp_texte": temporalite.date_rp_texte(cession.fin_rp),
        "fin_at": cession.fin_at,
        "status": cession.status,
        "revoque_par": cession.revoque_par,
        "motif": cession.motif,
    }


def _villes_partenaires(db: Session, user, etat: Etat, villes: dict, civilisationID: int, autre: int) -> list[dict]:
    """Villes de `autre` au bout d'une connexion commerciale avec la civilisation (là où arrivent ses items), puis les
    autres : l'acheteur choisit le réseau où les items arrivent."""
    bouts = []
    for c in etat.connexions:
        civs = (etat.villes.get(c.ville_a), etat.villes.get(c.ville_b))
        if civilisationID in civs and autre in civs and c.etat in ("ouverte", "occupee"):
            bouts.append(c.ville_b if civs[1] == autre else c.ville_a)
    toutes = [v.id for v in villes.values() if v.civilisation_id == autre]
    ordre = list(dict.fromkeys(bouts + sorted(toutes, key=lambda v: villes[v].title.lower())))
    return [{"id": v, "title": villes[v].title, "reliee": v in bouts} for v in ordre if _ville_visible(db, user, villes[v])]


def _propositions_commerciales(db: Session, user, civilisationID: int, villes: dict) -> list[dict]:
    """Routes avec caravanier et liaisons maritimes proposées à une autre civilisation, ou par elle, sans réponse."""
    C = models.ScoreConnexions
    siennes = [v.id for v in villes.values() if v.civilisation_id == civilisationID]
    lignes = db.exec(select(C).where(C.status == "proposee", col(C.ville_a).in_(siennes) | col(C.ville_b).in_(siennes)).order_by(C.id)).all()
    propositions = []
    for c in lignes:
        a, b = crud.get_ville_by_id(db, c.ville_a), crud.get_ville_by_id(db, c.ville_b)
        if not a or not b or a.civilisation_id == b.civilisation_id or not (c.type == "maritime" or c.caravanier):
            continue
        recue = b.civilisation_id == civilisationID
        ville, autre = (b, a) if recue else (a, b)
        visible = _ville_visible(db, user, autre)
        propositions.append({
            "id": c.id, "type": c.type, "label": (cat.CONNEXIONS.get(c.type) or {}).get("label", c.type), "nom": c.nom, "longueur": c.longueur,
            "ville": {"id": ville.id, "title": ville.title},
            "autre": {**_ville_courte(db, user, autre.id, {}), "civilisation": _civilisation_courte(db, autre.civilisation_id) if visible else None},
            "recue": recue,
            "peut_agir": peut_modifier(db, user, civilisationID),  # répondre si elle est reçue, la retirer sinon
        })
    return propositions


def commerce_civilisation(db: Session, user, civilisationID: int) -> dict:
    """Section « Commerce » de la fiche d'une civilisation (membres, dirigeants, modérateurs RP) : civilisations
    reliées par une liaison commerciale (et leurs villes), items libres de chaque réseau qu'elle peut céder, cessions
    données, reçues et récemment closes."""
    civilisation = crud.get_civilisation_by_id(db, civilisationID)
    if not civilisation or not crud_historique.peut_voir(db, user, "civilisation", civilisation):
        raise HTTPException(status_code=404, detail="La civilisation n'existe pas")
    if not peut_voir_details(db, user, civilisationID):
        raise HTTPException(status_code=403, detail="Le commerce d'une civilisation n'est visible que de ses membres")
    cloturer_echues(db)
    etat, villes, batiments = charger(db, civilisationID, _voisines(db, civilisationID))
    resultat = calculer(etat)

    partenaires = {}
    for (cedant, acheteur), lien in resultat["commerce"].items():
        if civilisationID not in (cedant, acheteur):
            continue
        autre = acheteur if cedant == civilisationID else cedant
        entree = partenaires.setdefault(autre, {**(_civilisation_courte(db, autre) or {"id": autre, "title": "?"}), "vers": None, "depuis": None})
        entree["vers" if cedant == civilisationID else "depuis"] = lien
    for autre, entree in partenaires.items():
        entree["villes"] = _villes_partenaires(db, user, etat, villes, civilisationID, autre)

    # Items libres de chaque réseau : ce qui peut se céder
    offres = []
    for reseau in resultat["inventaire"]:
        if reseau["civilisation_id"] != civilisationID:
            continue
        infos = _inventaire_infos(reseau, villes)
        items = [i for i in infos["items"] if i["libre"] > 0 and cat.item_actif(i["item"])]
        if items:
            offres.append({"reseau": infos["reseau"], "villes": infos["villes"], "items": items})

    en_cours = [_cession_infos(db, user, c, civilisationID, resultat, villes) for c in cessions_en_cours(db, civilisationID)]
    C = models.ScoreCessions
    closes = db.exec(select(C).where((C.cedant_id == civilisationID) | (C.acheteur_id == civilisationID), C.status != "active",
                                     col(C.item).is_not(None))
                     .order_by(col(C.id).desc()).limit(10)).all()
    return {
        "civilisation": {"id": civilisation.id, "title": civilisation.title},
        "peut_modifier": peut_modifier(db, user, civilisationID),
        "date_rp_du_jour": temporalite.date_rp_du_jour().isoformat(),
        "partenaires": sorted(partenaires.values(), key=lambda p: p["title"].lower()),
        "offres": offres,
        # Villes d'où peut partir une route commerciale, et propositions sans réponse
        "villes": sorted(({"id": v.id, "title": v.title} for v in villes.values() if v.civilisation_id == civilisationID), key=lambda v: v["title"].lower()),
        "propositions": _propositions_commerciales(db, user, civilisationID, villes),
        "donnees": [c for c in en_cours if c["sens"] == "donnee"],
        "recues": [c for c in en_cours if c["sens"] == "recue"],
        "closes": [_cession_infos(db, user, c, civilisationID, resultat, villes) for c in closes],
    }


def liaison_commerciale(db: Session, cedantID: int, acheteurID: int) -> bool:
    """Le premier peut-il céder au second (liaison ouverte ou occupée) ?"""
    return (cedantID, acheteurID) in calculer(charger(db, cedantID, (acheteurID,))[0])["commerce"]


def _date_fin(valeur) -> tuple[dt.date, dt.datetime]:
    try:
        fin_rp = dt.date.fromisoformat(valeur) if isinstance(valeur, str) else None
    except ValueError:
        fin_rp = None
    if fin_rp is None:
        raise HTTPException(status_code=400, detail="Indiquez la date RP de fin de la cession")
    fin_at = temporalite.fin_de_jour_rp(fin_rp)
    if fin_rp < temporalite.date_rp_du_jour() or fin_at <= dt.datetime.now():
        raise HTTPException(status_code=400, detail=f"La cession doit finir au plus tôt aujourd'hui dans le RP ({temporalite.date_rp_texte(temporalite.date_rp_du_jour())})")
    return fin_rp, fin_at


def creer_cession(db: Session, user, body: dict) -> dict:
    """{ ville_id (réseau d'où partent les items), acheteur_id, acheteur_ville_id (réseau où ils arrivent ; par défaut
    une ville au bout d'une liaison commerciale), item, nombre, fin_rp, prix_petits (facultatif : le
    site garde la trace du prix, le paiement se fait en jeu) }."""
    cloturer_echues(db)
    ville = crud.get_ville_by_id(db, body.get("ville_id") or 0)
    if not ville or not ville.civilisation_id:
        raise HTTPException(status_code=404, detail="La ville n'existe pas")
    cedantID = ville.civilisation_id
    _require_modifier(db, user, cedantID)
    acheteur = crud.get_civilisation_by_id(db, body.get("acheteur_id") or 0)
    if not acheteur or acheteur.id == cedantID:
        raise HTTPException(status_code=400, detail="Choisissez une autre civilisation, reliée à la vôtre")
    item = body.get("item")
    if etage(item) is None:
        raise HTTPException(status_code=400, detail="Choisissez un item de l'inventaire")
    if not cat.item_actif(item):
        raise HTTPException(status_code=400, detail=f"{label_item(item)} n'est pas disponible pour le moment")
    nombre = _entier(body, "nombre", 1, CESSION_MAX, "Nombre d'items invalide")
    fin_rp, fin_at = _date_fin(body.get("fin_rp"))
    prix = lire_prix(body)
    etat, villes, _ = charger(db, cedantID, (acheteur.id,))
    resultat = calculer(etat)
    if (cedantID, acheteur.id) not in resultat["commerce"]:
        raise HTTPException(status_code=400, detail=f"Aucune liaison commerciale vers {acheteur.title} : il faut une route avec caravanier, "
                                                    "ou une liaison maritime avec un bateau dans votre port")
    # Seuls les items libres se cèdent : une cession passe avant les productions, elle ne doit priver aucune d'elles
    reseau = next((r for r in resultat["inventaire"] if ville.id in r["villes"]), None)
    libre = reseau["items"].get(item, {}).get("libre", 0) if reseau else 0
    if nombre > libre:
        raise HTTPException(status_code=400, detail=f"Il manque {_compte_items({item: nombre - libre})} libres dans l'inventaire "
                                                    f"de {ville.title} ({libre} libre{'s' if libre > 1 else ''})")
    acheteur_villeID = body.get("acheteur_ville_id")
    if acheteur_villeID is None:
        possibles = _villes_partenaires(db, user, etat, villes, cedantID, acheteur.id)
        acheteur_villeID = possibles[0]["id"] if possibles else None
    arrivee = villes.get(acheteur_villeID)
    if not arrivee or arrivee.civilisation_id != acheteur.id:
        raise HTTPException(status_code=400, detail=f"Choisissez une ville de {acheteur.title} où arrivent les items")
    cession = models.ScoreCessions(cedant_id=cedantID, acheteur_id=acheteur.id, item=item, nombre=nombre, prix_petits=prix,
                                   cedant_ville_id=ville.id, acheteur_ville_id=arrivee.id,
                                   fin_rp=fin_rp, fin_at=fin_at, status="active", created_by=user.id)

    def ajouter():
        db.add(cession)
        db.flush()
        return cession

    _appliquer(db, cedantID, ajouter, avec=(acheteur.id,), declarees=lambda: {("cessions", cession.id)})
    db.refresh(cession)
    texte = cession_texte(db, cession)
    _noter(db, user, ville.id, [_champ(f"cession-{cession.id}", "Cession", None, texte)])
    cedant = crud.get_civilisation_by_id(db, cedantID)
    _notifier_commerce(db, user, acheteur.id, f"{cedant.title if cedant else 'Une civilisation'} vous cède {nombre} × {label_item(item)}",
                       f"{texte}. Les items arrivent dans l'inventaire de {arrivee.title} : vos bâtiments peuvent s'en servir.{' Le prix se paie en jeu.' if prix else ''}")
    _annoncer_cession(db, cession, "⚖️ Nouvelle cession")
    if body.get("annonce_id"):
        from ... import annonces_commerce  # import local : les annonces importent ce module
        annonces_commerce.conclure(db, body["annonce_id"], cedantID, acheteur.id, item)
    return commerce_civilisation(db, user, cedantID)


def _require_cession(db: Session, cessionID: int) -> models.ScoreCessions:
    cession = db.get(models.ScoreCessions, cessionID)
    if not cession or cession.item is None:
        raise HTTPException(status_code=404, detail="La cession n'existe pas")
    return cession


def _cote_cession(db: Session, user, cession: models.ScoreCessions, depuis: int | None) -> str:
    """Au nom de qui l'on révoque : la civilisation que l'on dirige (`depuis` d'abord, pour qui dirige les deux), sinon
    la modération."""
    cotes = [(cession.acheteur_id, "acheteur"), (cession.cedant_id, "cedant")]
    for civilisationID, cote in sorted(cotes, key=lambda c: c[0] != depuis):
        if user.id in crud_notifications.gestionnaires(db, "civilisation", civilisationID):
            return cote
    if is_moderateur(user):
        return "moderation"
    raise HTTPException(status_code=403, detail="Seuls les dirigeants des deux civilisations et les modérateurs RP révoquent cette cession")


def revoquer_cession(db: Session, user, cessionID: int, motif: str | None, depuis: int | None = None) -> dict:
    """L'une des deux civilisations met fin à une cession avant son terme, en disant pourquoi : les items reviennent dans
    l'inventaire du cédant ; ce que l'acheteur en faisait passe en manque. L'autre civilisation reçoit le motif."""
    cession = _require_cession(db, cessionID)
    cote = _cote_cession(db, user, cession, depuis)
    if cession.status != "active":
        raise HTTPException(status_code=400, detail="Cette cession est déjà terminée")
    motif = (motif or "").strip()
    if not motif:
        raise HTTPException(status_code=400, detail="Expliquez pourquoi vous révoquez cette cession")
    if len(motif) > MOTIF_CESSION_MAX:
        raise HTTPException(status_code=400, detail=f"L'explication ne doit pas dépasser {MOTIF_CESSION_MAX} caractères")
    texte = cession_texte(db, cession)

    def revoquer():
        cession.status, cession.revoque_par, cession.motif = "annulee", cote, motif
        db.add(cession)

    _appliquer(db, cession.acheteur_id, revoquer, avec=(cession.cedant_id,), cessions=False)
    # L'historique de la ville est public : il ne donne pas le motif
    _noter(db, user, cession.cedant_ville_id, [_champ(f"cession-{cession.id}", "Cession", texte, cession_texte(db, cession))])
    par = {"cedant": cession.cedant_id, "acheteur": cession.acheteur_id}.get(cote)
    _annoncer_cession(db, cession, "⚖️ Cession révoquée", f"cession révoquée par {_civilisation_courte(db, par)['title'] if par else 'la modération'}")
    detail = f"{texte}. Motif : {motif}"
    if cote == "moderation":
        for civilisationID in (cession.cedant_id, cession.acheteur_id):
            _notifier_commerce(db, user, civilisationID, "Cession révoquée par la modération", detail)
    else:
        auteurID, autreID = (cession.cedant_id, cession.acheteur_id) if cote == "cedant" else (cession.acheteur_id, cession.cedant_id)
        auteur = crud.get_civilisation_by_id(db, auteurID)
        _notifier_commerce(db, user, autreID, f"{auteur.title if auteur else 'Une civilisation'} révoque une cession", detail)
    retour = depuis if depuis in (cession.cedant_id, cession.acheteur_id) else cession.cedant_id if cote == "cedant" else cession.acheteur_id
    return commerce_civilisation(db, user, retour)


def detacher_ville_du_commerce(db: Session, villeID: int):
    """Une ville qui change de civilisation : les cessions qui partaient de son réseau ou y arrivaient sont annulées."""
    C = models.ScoreCessions
    for cession in db.exec(select(C).where(C.status == "active", (C.cedant_ville_id == villeID) | (C.acheteur_ville_id == villeID))).all():
        cession.status = "annulee"
        db.add(cession)
    db.commit()
