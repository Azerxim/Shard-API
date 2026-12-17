"""
Recherche dans le texte des livres (titres et contenu des chapitres, table livrescontenus).

- Sans accents ni casse : « eglise » trouve « Église ». Plusieurs mots : un chapitre doit les contenir tous.
- Le Markdown est retiré avant la recherche (liens, emphase, titres), pour que l'extrait se lise comme le texte affiché.
- Un livre privé n'est cherché que pour son auteur, ses co-auteurs et les administrateurs du site (comme sur le site).
- Réponse : par livre, ses passages (un par chapitre trouvé) avec un extrait et la position des mots dans l'extrait,
  pour les surligner ; le numéro du chapitre suit l'ordre de lecture du livre.
"""
import re
import unicodedata

from sqlmodel import Session, select

from ..db import models
from . import coauteurs

LONGUEUR_MIN = 2
AVANT, APRES = 70, 150          # caractères d'extrait autour du premier mot trouvé
MAX_LIVRES = 30
MAX_PASSAGES_PAR_LIVRE = 5

_LIEN = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_BALISES = re.compile(r"<[^>]+>")
_SYMBOLES = re.compile(r"(^|\s)#{1,6}\s|[*_`~>|]+")
_ESPACES = re.compile(r"\s+")


def texte_brut(markdown: str | None) -> str:
    texte = _LIEN.sub(r"\1", markdown or "")
    texte = _BALISES.sub(" ", texte)
    texte = _SYMBOLES.sub(" ", texte)
    return _ESPACES.sub(" ", texte).strip()


def _plier(caractere: str) -> str:
    # Un caractère sans accent ni casse (« É » → « e », « œ » → « oe ») ; peut donner plusieurs lettres
    decompose = unicodedata.normalize("NFKD", caractere.lower())
    return "".join(c for c in decompose if not unicodedata.combining(c)).replace("œ", "oe").replace("æ", "ae")


def _indexer(texte: str):
    # Texte plié et, pour chacune de ses lettres, la position du caractère d'origine
    plie, positions = [], []
    for i, caractere in enumerate(texte):
        for lettre in _plier(caractere):
            plie.append(lettre)
            positions.append(i)
    return "".join(plie), positions


def mots_recherches(q: str) -> list[str]:
    mots = []
    for mot in (q or "").split():
        plie = "".join(_plier(c) for c in mot)
        if plie and plie not in mots:
            mots.append(plie)
    return mots


def _occurrences(plie: str, positions: list[int], mot: str):
    # [(début, fin)] dans le texte d'origine
    resultats, debut = [], plie.find(mot)
    while debut != -1:
        resultats.append((positions[debut], positions[debut + len(mot) - 1] + 1))
        debut = plie.find(mot, debut + len(mot))
    return resultats


def _extrait(texte: str, trouvailles: list[tuple[int, int]]):
    premier = min(trouvailles)[0]
    debut, fin = max(0, premier - AVANT), min(len(texte), premier + APRES)
    # Couper aux espaces pour ne pas tronquer un mot
    if debut > 0:
        espace = texte.find(" ", debut)
        debut = espace + 1 if 0 <= espace < premier else debut
    if fin < len(texte):
        espace = texte.rfind(" ", premier, fin)
        fin = espace if espace > premier else fin
    prefixe, suffixe = ("…" if debut > 0 else ""), ("…" if fin < len(texte) else "")
    decalage = len(prefixe) - debut
    surlignes = sorted({(a + decalage, b + decalage) for a, b in trouvailles if a >= debut and b <= fin})
    return prefixe + texte[debut:fin] + suffixe, [list(s) for s in surlignes]


def _visible(db: Session, livre: models.Livres, user) -> bool:
    if livre.is_public is not False:
        return True
    if not user:
        return False
    return bool(user.is_admin or livre.user_id == user.id or coauteurs.est_coauteur(db, "livre", livre.id, user.id))


def rechercher(db: Session, q: str, user=None):
    mots = mots_recherches(q)
    if not mots or sum(len(m) for m in mots) < LONGUEUR_MIN:
        return {"q": q, "mots": mots, "livres": [], "total": 0}

    livres = {livre.id: livre for livre in db.exec(select(models.Livres)).all() if _visible(db, livre, user)}
    contenus = db.exec(
        select(models.LivresContenus).where(models.LivresContenus.livre_id.in_(list(livres) or [0]))
        .order_by(models.LivresContenus.livre_id, models.LivresContenus.ordre, models.LivresContenus.id)
    ).all()

    par_livre, numeros = {}, {}
    for contenu in contenus:
        numeros[contenu.livre_id] = numeros.get(contenu.livre_id, 0) + 1
        numero = numeros[contenu.livre_id]
        texte = texte_brut(contenu.content)
        titre = contenu.chapitre or ""
        plie, positions = _indexer(texte)
        titre_plie, _ = _indexer(titre)
        trouvailles, complet, occurrences = [], True, 0
        for mot in mots:
            dans_texte = _occurrences(plie, positions, mot)
            if not dans_texte and mot not in titre_plie:
                complet = False
                break
            trouvailles += dans_texte
            occurrences += len(dans_texte) + titre_plie.count(mot)
        if not complet:
            continue
        if trouvailles:
            extrait, surlignes = _extrait(texte, trouvailles)
        else:
            # Trouvé dans le titre seulement : début du chapitre
            extrait, surlignes = (texte[:APRES] + ("…" if len(texte) > APRES else "")), []
        par_livre.setdefault(contenu.livre_id, []).append({
            "contenu_id": contenu.id, "numero": numero, "chapitre": titre,
            "extrait": extrait, "surlignes": surlignes, "occurrences": occurrences,
        })

    resultats = []
    for livre_id, passages in par_livre.items():
        livre = livres[livre_id]
        resultats.append({
            "livre": {
                "id": livre.id, "title": livre.title, "author": livre.author, "categorie": livre.categorie,
                "cover_color": livre.cover_color, "cover_icon": livre.cover_icon, "is_public": livre.is_public,
            },
            "occurrences": sum(p["occurrences"] for p in passages),
            "nombre_passages": len(passages),
            "passages": passages[:MAX_PASSAGES_PAR_LIVRE],
        })
    resultats.sort(key=lambda r: (-r["occurrences"], r["livre"]["title"].lower()))
    return {"q": q, "mots": mots, "livres": resultats[:MAX_LIVRES], "total": len(resultats)}
