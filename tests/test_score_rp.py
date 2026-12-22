"""
Tests du calcul du score RP avec le système de production (api/services/score_rp/calcul.py) : règles de
docs/SCORE_RP.md, un cas par règle, et les villes types de docs/PLAN_PRODUCTION.md.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_score_rp -v
"""
import unittest

from api.services.score_rp import catalogue as cat
from api.services.score_rp.calcul import (Batiment, Cession, Connexion, Etat, Production, Reception, calculer, manques,
                                          nouvelles_anomalies)


class Monde:
    """Construit un état pas à pas : m = Monde({1: 10}) ; forge = m.bat(1, "forge") ; m.produire(forge, "armes", 2)…"""

    def __init__(self, villes: dict[int, int] | None = None):
        self.etat = Etat(villes=dict(villes or {1: 10}))
        self._id = 0

    def _suivant(self):
        self._id += 1
        return self._id

    def bat(self, ville, type_, **champs):
        b = Batiment(id=self._suivant(), ville_id=ville, type=type_, **champs)
        self.etat.batiments.append(b)
        return b.id

    def produire(self, batiment, item, quantite=1):
        p = Production(id=self._suivant(), batiment_id=batiment, item=item, quantite=quantite)
        self.etat.productions.append(p)
        return p.id

    def recevoir(self, receveur, item, fois=1):
        ids = []
        for _ in range(fois):
            r = Reception(id=self._suivant(), receveur_id=receveur, item=item)
            self.etat.receptions.append(r)
            ids.append(r.id)
        return ids[0] if fois == 1 else ids

    def connexion(self, a, b, etat="ouverte", **champs):
        c = Connexion(id=self._suivant(), ville_a=a, ville_b=b, etat=etat, **champs)
        self.etat.connexions.append(c)
        return c.id

    def ceder(self, cedant, acheteur, item, ville_cedant, ville_acheteur, nombre=1):
        c = Cession(id=self._suivant(), cedant_id=cedant, acheteur_id=acheteur, item=item,
                    cedant_ville_id=ville_cedant, acheteur_ville_id=ville_acheteur, nombre=nombre)
        self.etat.cessions.append(c)
        return c.id

    def occuper(self, batiment):
        next(b for b in self.etat.batiments if b.id == batiment).occupe = True

    def calcul(self):
        return calculer(self.etat)


def codes(resultat):
    return [a["code"] for a in resultat["anomalies"]]

def stock(resultat, item, reseau=None):
    reseaux = resultat["inventaire"]
    r = reseaux[0] if reseau is None else next(x for x in reseaux if x["reseau"] == reseau)
    return r["items"].get(item, {"produit": 0, "achete": 0, "pris": 0, "cede": 0, "libre": 0})


class BaseTest(unittest.TestCase):
    def test_logements(self):
        m = Monde()
        m.bat(1, "maison")
        m.bat(1, "immeuble")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["villes"][1]["UC"], 15)

    def test_item_sans_source_a_deux(self):
        m = Monde()
        bibliotheque, immeuble = m.bat(1, "bibliotheque"), m.bat(1, "immeuble")
        m.recevoir(immeuble, "savoir")
        r = m.calcul()
        self.assertEqual(r["batiments"][immeuble]["points"]["UC"], 10 + cat.POINTS_PAR_ITEM_SANS_SOURCE)
        self.assertEqual(stock(r, "savoir")["pris"], 1)

    def test_taux_du_plan(self):
        self.assertEqual((cat.POINTS_PAR_ITEM, cat.POINTS_PAR_ITEM_COMPLEXE, cat.POINTS_PAR_ITEM_SANS_SOURCE), (1, 2, 2))
        self.assertEqual((cat.EMPLACEMENTS_PAR_BATIMENT, cat.PRODUCTION_MAX), (2, 4))


class ProductionTest(unittest.TestCase):
    def test_exemple_forge_deux_mines(self):
        # SCORE_RP.md : 2 mines produisent 6 minerais ; une forge déclare 2 armes, une pour chaque caserne
        m = Monde()
        m.bat(1, "mine")
        m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne1, caserne2 = m.bat(1, "caserne"), m.bat(1, "caserne")
        p = m.produire(forge, "armes", 2)
        m.recevoir(caserne1, "armes")
        m.recevoir(caserne2, "armes")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][caserne1]["points"]["UM"], 6)
        self.assertEqual(r["batiments"][caserne2]["points"]["UM"], 6)
        self.assertEqual(r["productions"][p]["statut"], "servie")
        self.assertEqual(stock(r, "minerai"), {"produit": 6, "achete": 0, "pris": 2, "cede": 0, "libre": 4})
        self.assertEqual(stock(r, "armes"), {"produit": 2, "achete": 0, "pris": 2, "cede": 0, "libre": 0})

    def test_production_limitee_par_l_inventaire(self):
        m = Monde()
        m.bat(1, "mine")
        forge = m.bat(1, "forge")
        p = m.produire(forge, "armes", 4)
        r = m.calcul()
        self.assertEqual((r["productions"][p]["produits"], r["productions"][p]["statut"]), (3, "partielle"))
        self.assertEqual(r["batiments"][forge]["produits"], 3)

    def test_production_sans_source(self):
        m = Monde()
        forge = m.bat(1, "forge")
        p = m.produire(forge, "armes", 1)
        self.assertEqual(m.calcul()["productions"][p]["statut"], "manque")

    def test_production_max(self):
        m = Monde()
        for _ in range(2):
            m.bat(1, "mine")
        forge = m.bat(1, "forge")
        p = m.produire(forge, "armes", 5)
        r = m.calcul()
        self.assertEqual(codes(r), ["production_trop"])
        self.assertEqual(r["productions"][p]["produits"], cat.PRODUCTION_MAX)

    def test_production_incompatible_ou_double(self):
        m = Monde()
        m.bat(1, "champ")
        forge, boulangerie, maison = m.bat(1, "forge"), m.bat(1, "boulangerie"), m.bat(1, "maison")
        m.produire(forge, "pain")
        m.produire(boulangerie, "pain")
        m.produire(boulangerie, "pain", 2)
        m.produire(maison, "pain")
        self.assertEqual(codes(m.calcul()), ["production_incompatible", "production_double", "production_incompatible"])

    def test_bonus_sans_production_ne_prend_rien(self):
        m = Monde()
        m.bat(1, "champ")
        m.bat(1, "boulangerie")
        r = m.calcul()
        self.assertEqual(stock(r, "ble")["libre"], 3)
        self.assertNotIn("pain", r["inventaire"][0]["items"])

    def test_productions_servies_dans_l_ordre(self):
        # 3 blés pour une boulangerie (2) puis une taverne (2) : la taverne, déclarée après, n'en a qu'un
        m = Monde()
        m.bat(1, "champ")
        boulangerie, taverne = m.bat(1, "boulangerie"), m.bat(1, "taverne")
        p1 = m.produire(boulangerie, "pain", 2)
        p2 = m.produire(taverne, "biere", 2)
        r = m.calcul()
        self.assertEqual((r["productions"][p1]["produits"], r["productions"][p2]["produits"]), (2, 1))


class ReceptionTest(unittest.TestCase):
    def test_deux_emplacements(self):
        m = Monde()
        for _ in range(2):
            m.bat(1, "mine")
        forge, arene, caserne = m.bat(1, "forge"), m.bat(1, "arene"), m.bat(1, "caserne")
        m.produire(forge, "armes", 2)
        m.recevoir(caserne, "armes", fois=2)
        m.recevoir(caserne, "entrainement")
        r = m.calcul()
        self.assertEqual(codes(r), ["receveur_plein"])
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 7)
        self.assertEqual(r["batiments"][caserne]["items_recus"], 2)
        self.assertEqual(stock(r, "entrainement")["libre"], 1)

    def test_item_au_mauvais_type(self):
        m = Monde()
        m.bat(1, "mine")
        forge, maison = m.bat(1, "forge"), m.bat(1, "maison")
        m.produire(forge, "armes")
        m.recevoir(maison, "armes")
        r = m.calcul()
        self.assertEqual(codes(r), ["reception_incompatible"])
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 5)

    def test_reception_sans_item(self):
        m = Monde()
        maison = m.bat(1, "maison")
        recue = m.recevoir(maison, "pain")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual((r["receptions"][recue]["statut"], r["receptions"][recue]["points"]), ("manque", 0))

    def test_receptions_servies_dans_l_ordre(self):
        m = Monde()
        bibliotheque = m.bat(1, "bibliotheque")
        maison1, maison2 = m.bat(1, "maison"), m.bat(1, "maison")
        premiere = m.recevoir(maison1, "savoir")
        seconde = m.recevoir(maison2, "savoir")
        r = m.calcul()
        self.assertEqual((r["receptions"][premiere]["statut"], r["receptions"][seconde]["statut"]), ("servie", "manque"))

    def test_ur_a_la_religion_du_batiment(self):
        m = Monde()
        m.bat(1, "jardin_herbes")
        encens = m.bat(1, "atelier_encens")
        temple = m.bat(1, "temple", religion_id=3)
        m.bat(1, "chapelle", religion_id=4)
        m.produire(encens, "encens")
        m.recevoir(temple, "encens")
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UR"], {3: 8, 4: 2})


class PaturageTest(unittest.TestCase):
    def test_paturage_mixte_parts_egales(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"vaches": 4, "moutons": 4})
        r = m.calcul()
        self.assertEqual(r["batiments"][paturage]["production"], {"betail": 1, "peaux": 1})  # 2 items, vaches d'abord

    def test_repartition(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"vaches": 4, "moutons": 4})
        m.produire(paturage, "laine", 2)
        self.assertEqual(m.calcul()["batiments"][paturage]["production"], {"laine": 2})

    def test_repartition_trop_ou_incompatible(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"vaches": 4})
        m.produire(paturage, "laine", 1)
        m.produire(paturage, "peaux", 4)
        r = m.calcul()
        self.assertEqual(codes(r), ["repartition_incompatible", "repartition_trop"])
        self.assertEqual(r["batiments"][paturage]["production"], {"peaux": 3})


class ComplexeTest(unittest.TestCase):
    """Item complexe de test (la table du catalogue est vide tant que les recettes ne sont pas écrites)."""

    def setUp(self):
        self.batiments, self.complexes = cat.BATIMENTS, dict(cat.ITEMS_COMPLEXES)
        cat.ITEMS_COMPLEXES["festin"] = {"label": "Festin", "recette": {"pain": 1, "viande": 1}, "donne_a": cat.LOGEMENTS, "unite": "UC"}
        cat.BATIMENTS = {**cat.BATIMENTS, "cuisine": {"label": "Cuisine", "categorie": "bonus", "item": "festin"}}

    def tearDown(self):
        cat.BATIMENTS = self.batiments
        cat.ITEMS_COMPLEXES.clear()
        cat.ITEMS_COMPLEXES.update(self.complexes)

    def test_maison_a_neuf(self):
        m = Monde()
        m.bat(1, "champ")
        m.bat(1, "paturage", animaux={"cochons": 4})
        boulangerie, boucherie, cuisine = m.bat(1, "boulangerie"), m.bat(1, "boucherie"), m.bat(1, "cuisine")
        maison = m.bat(1, "maison")
        m.produire(boulangerie, "pain", 2)
        m.produire(boucherie, "viande", 2)
        p = m.produire(cuisine, "festin", 2)
        m.recevoir(maison, "festin", fois=2)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["productions"][p]["statut"], "servie")
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 9)
        self.assertEqual(stock(r, "pain")["pris"], 2)

    def test_recette_incomplete(self):
        m = Monde()
        m.bat(1, "champ")
        boulangerie, cuisine = m.bat(1, "boulangerie"), m.bat(1, "cuisine")
        m.produire(boulangerie, "pain", 2)
        p = m.produire(cuisine, "festin", 1)
        r = m.calcul()
        self.assertEqual(r["productions"][p]["statut"], "manque")
        self.assertEqual(stock(r, "pain")["libre"], 2)  # rien n'est pris quand la recette n'est pas complète


class ReseauTest(unittest.TestCase):
    def deux_villes(self, etat=None, entrepot=None, **connexion):
        # Une mine et une forge dans la ville 1, la caserne dans la ville 2
        m = Monde({1: 10, 2: 10})
        m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne = m.bat(2, "caserne")
        if entrepot:
            m.bat(entrepot, "entrepot")
        m.produire(forge, "armes")
        recue = m.recevoir(caserne, "armes")
        if etat:
            m.connexion(1, 2, etat, **connexion)
        return m.calcul(), caserne, recue

    def test_villes_reliees_partagent_l_inventaire(self):
        r, caserne, recue = self.deux_villes("ouverte")
        self.assertEqual(r["receptions"][recue]["statut"], "servie")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 6)
        self.assertEqual(len(r["inventaire"]), 1)

    def test_villes_non_reliees(self):
        r, caserne, recue = self.deux_villes()
        self.assertEqual(r["receptions"][recue]["statut"], "manque")
        self.assertEqual(len(r["inventaire"]), 2)

    def test_coupee_depuis_peu_en_alerte(self):
        r, caserne, recue = self.deux_villes("coupee", depuis_jours_rp=1)
        self.assertEqual(r["receptions"][recue]["statut"], "alerte")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 6)
        self.assertEqual(len(r["groupes"]), 2)  # les points ne se partagent plus

    def test_coupee_depuis_longtemps_suspendue(self):
        r, caserne, recue = self.deux_villes("coupee", depuis_jours_rp=cat.ALERTE_JOURS_RP + 1)
        self.assertEqual(r["receptions"][recue]["statut"], "suspendue")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)

    def test_date_inconnue_suspendue(self):
        r, _, recue = self.deux_villes("coupee")
        self.assertEqual(r["receptions"][recue]["statut"], "suspendue")

    def test_entrepot_allonge_l_alerte(self):
        r, _, recue = self.deux_villes("coupee", entrepot=2, depuis_jours_rp=cat.ALERTE_JOURS_RP + 1)
        self.assertEqual(r["receptions"][recue]["statut"], "alerte")
        r, _, recue = self.deux_villes("coupee", entrepot=2, depuis_jours_rp=cat.ALERTE_ENTREPOT_JOURS_RP + 1)
        self.assertEqual(r["receptions"][recue]["statut"], "suspendue")

    def test_entrepot_de_l_autre_ville(self):
        r, _, recue = self.deux_villes("coupee", entrepot=1, depuis_jours_rp=cat.ALERTE_JOURS_RP + 1)
        self.assertEqual(r["receptions"][recue]["statut"], "suspendue")

    def test_connexion_occupee(self):
        # L'inventaire se scinde comme pour une coupure ; les points se partagent encore à 50 %
        r, caserne, recue = self.deux_villes("occupee", depuis_jours_rp=1)
        self.assertEqual(r["receptions"][recue]["statut"], "alerte")
        self.assertEqual(len(r["inventaire"]), 2)
        self.assertEqual(r["groupes"][1]["partages"]["UM"], 0)

    def test_sa_ville_d_abord(self):
        # Deux bibliothèques, une par ville : la maison de la ville 2 prend le savoir de sa ville
        m = Monde({1: 10, 2: 10})
        m.bat(1, "bibliotheque")
        m.bat(2, "bibliotheque")
        maison = m.bat(2, "maison")
        m.recevoir(maison, "savoir")
        m.connexion(1, 2)
        r = m.calcul()
        self.assertEqual(stock(r, "savoir"), {"produit": 2, "achete": 0, "pris": 1, "cede": 0, "libre": 1})


class OccupationTest(unittest.TestCase):
    def chaine(self, occupe):
        m = Monde()
        batiments = {"mine": m.bat(1, "mine"), "forge": m.bat(1, "forge"), "caserne": m.bat(1, "caserne")}
        m.produire(batiments["forge"], "armes")
        recue = m.recevoir(batiments["caserne"], "armes")
        m.occuper(batiments[occupe])
        return m.calcul(), batiments["caserne"], recue

    def test_batiment_occupe_moitie(self):
        r, caserne, _ = self.chaine("caserne")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 3)

    def test_source_occupee_item_a_moitie(self):
        r, caserne, recue = self.chaine("mine")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5.5)
        self.assertTrue(r["receptions"][recue]["degrade"])

    def test_bonus_occupe_item_a_moitie(self):
        r, caserne, _ = self.chaine("forge")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5.5)

    def test_items_sains_d_abord(self):
        m = Monde()
        occupee = m.bat(1, "mine")
        m.bat(1, "mine")
        forge, caserne = m.bat(1, "forge"), m.bat(1, "caserne")
        m.occuper(occupee)
        m.produire(forge, "armes")
        m.recevoir(caserne, "armes")
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 6)

    def test_sans_source_occupe(self):
        m = Monde()
        arene, caserne = m.bat(1, "arene"), m.bat(1, "caserne")
        m.occuper(arene)
        m.recevoir(caserne, "entrainement")
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 6)


class CommerceTest(unittest.TestCase):
    def monde(self, etat="ouverte", caravanier=True):
        m = Monde({1: 10, 2: 20})
        m.connexion(1, 2, etat, caravanier=caravanier)
        return m

    def test_cession_d_items(self):
        m = self.monde()
        m.bat(1, "champ")
        boulangerie = m.bat(1, "boulangerie")
        maison = m.bat(2, "maison")
        m.produire(boulangerie, "pain", 2)
        cession = m.ceder(10, 20, "pain", 1, 2)
        m.recevoir(maison, "pain")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["cessions"][cession]["statut"], "servie")
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 6)
        self.assertEqual(stock(r, "pain", reseau=1)["cede"], 1)
        self.assertEqual(stock(r, "pain", reseau=2), {"produit": 0, "achete": 1, "pris": 1, "cede": 0, "libre": 0})

    def test_cession_avant_les_receptions_du_cedant(self):
        m = self.monde()
        bibliotheque, maison_cedant, maison_acheteur = m.bat(1, "bibliotheque"), m.bat(1, "maison"), m.bat(2, "maison")
        propre = m.recevoir(maison_cedant, "savoir")
        m.ceder(10, 20, "savoir", 1, 2)
        m.recevoir(maison_acheteur, "savoir")
        r = m.calcul()
        self.assertEqual(r["receptions"][propre]["statut"], "manque")
        self.assertEqual(r["batiments"][maison_acheteur]["points"]["UC"], 7)

    def test_cession_d_items_bruts(self):
        m = self.monde()
        m.bat(1, "mine")
        forge, caserne = m.bat(2, "forge"), m.bat(2, "caserne")
        m.ceder(10, 20, "minerai", 1, 2, nombre=2)
        m.produire(forge, "armes", 2)
        m.recevoir(caserne, "armes", fois=2)
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 7)

    def test_sans_liaison_commerciale(self):
        m = self.monde(caravanier=False)
        m.bat(1, "bibliotheque")
        cession = m.ceder(10, 20, "savoir", 1, 2)
        r = m.calcul()
        self.assertEqual(r["cessions"][cession]["statut"], "sans_liaison")
        self.assertEqual(stock(r, "savoir", reseau=1)["libre"], 1)

    def test_liaison_occupee_moitie(self):
        m = self.monde(etat="occupee")
        m.bat(1, "bibliotheque")
        maison = m.bat(2, "maison")
        m.ceder(10, 20, "savoir", 1, 2)
        m.recevoir(maison, "savoir")
        self.assertEqual(m.calcul()["batiments"][maison]["points"]["UC"], 5 + cat.POINTS_PAR_ITEM_SANS_SOURCE * cat.PART_ITEM_OCCUPE)

    def test_cession_orpheline(self):
        m = self.monde()
        m.ceder(10, 20, "pain", 2, 1)  # villes inversées
        m.ceder(10, 20, "inconnu", 1, 2)
        self.assertEqual(codes(m.calcul()), ["cession_orpheline", "cession_item"])


class GroupesTest(unittest.TestCase):
    def test_plafond_des_soldats(self):
        m = Monde()
        m.bat(1, "maison")
        m.bat(1, "forteresse")
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UM"], 20)
        self.assertEqual(r["villes"][1]["UM_retenues"], 3.8)

    def test_points_partages(self):
        m = Monde({1: 10, 2: 10})
        m.bat(1, "maison")
        m.bat(2, "maison")
        m.connexion(1, 2)
        r = m.calcul()
        self.assertEqual(r["groupes"][0]["total"]["UC"], 10)
        self.assertEqual(r["civilisations"][10]["UC"], 10)


class SimulationTest(unittest.TestCase):
    """Villes types de docs/PLAN_PRODUCTION.md (« Simulation : ordres de grandeur »)."""

    def test_petite_ville(self):
        m = Monde()
        maisons = [m.bat(1, "maison") for _ in range(4)]
        m.bat(1, "champ")
        boulangerie = m.bat(1, "boulangerie")
        m.produire(boulangerie, "pain", 3)
        for maison in maisons[:3]:
            m.recevoir(maison, "pain")
        self.assertEqual(m.calcul()["villes"][1]["UC"], 23)

    def test_ville_moyenne(self):
        m = Monde()
        logements = [m.bat(1, "maison") for _ in range(10)] + [m.bat(1, "immeuble") for _ in range(2)]
        for type_ in ("champ", "champ", "foret", "pecherie"):
            m.bat(1, type_)
        m.bat(1, "paturage", animaux={"cochons": 4})
        for type_, item in (("boulangerie", "pain"), ("taverne", "biere"), ("boucherie", "viande"), ("menuiserie", "meubles")):
            m.produire(m.bat(1, type_), item, 3)
        for special in ("hotel_de_ville", "bibliotheque", "hopital"):
            m.bat(1, special)
        demandes = ["pain"] * 3 + ["biere"] * 3 + ["viande"] * 3 + ["meubles"] * 3 + ["administration", "savoir", "soins"]
        for rang, item in enumerate(demandes):
            m.recevoir(logements[rang % len(logements)], item)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["villes"][1]["UC"], 88)


class DeclarationTest(unittest.TestCase):
    def test_nouvelles_anomalies(self):
        m = Monde()
        maison = m.bat(1, "maison")
        avant = m.calcul()
        m.recevoir(maison, "armes")
        self.assertEqual([a["code"] for a in nouvelles_anomalies(avant, m.calcul())], ["reception_incompatible"])

    def test_manques_d_une_nouvelle_reception(self):
        m = Monde()
        maison = m.bat(1, "maison")
        avant = m.calcul()
        recue = m.recevoir(maison, "pain")
        self.assertEqual(manques(avant, m.calcul()), [{"genre": "receptions", "id": recue, "statut": "manque"}])

    def test_manques_quand_une_source_disparait(self):
        m = Monde()
        mine = m.bat(1, "mine")
        forge, caserne = m.bat(1, "forge"), m.bat(1, "caserne")
        production = m.produire(forge, "armes")
        recue = m.recevoir(caserne, "armes")
        avant = m.calcul()
        m.etat.batiments = [b for b in m.etat.batiments if b.id != mine]
        self.assertEqual({(p["genre"], p["id"]) for p in manques(avant, m.calcul())},
                         {("productions", production), ("receptions", recue)})

    def test_rien_ne_manque_si_tout_est_servi(self):
        m = Monde()
        m.bat(1, "bibliotheque")
        maison = m.bat(1, "maison")
        avant = m.calcul()
        m.recevoir(maison, "savoir")
        self.assertEqual(manques(avant, m.calcul()), [])


if __name__ == "__main__":
    unittest.main()
