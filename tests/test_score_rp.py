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
        self.assertEqual(r["villes"][1]["UC"], 4)

    def test_batiments_de_base(self):
        m = Monde()
        for type_ in ("caserne", "forteresse"):
            m.bat(1, type_)
        m.bat(1, "eglise", religion_id=3)
        m.bat(1, "cathedrale", religion_id=3)
        r = m.calcul()
        self.assertEqual((r["villes"][1]["UM"], r["villes"][1]["UR"]), (4, {3: 4}))

    def test_sources_et_ateliers_prennent_un_habitant(self):
        m = Monde()
        mine, forge = m.bat(1, "mine"), m.bat(1, "forge")
        m.bat(1, "immeuble")
        r = m.calcul()
        self.assertEqual(r["batiments"][mine]["points"]["UC"], -cat.COUT_CIVIL)
        self.assertEqual(r["batiments"][forge]["points"]["UC"], -cat.COUT_CIVIL)
        self.assertEqual(r["villes"][1]["UC"], 3 - 2 * cat.COUT_CIVIL)

    def test_item_sans_source_a_deux(self):
        m = Monde()
        m.bat(1, "bibliotheque")
        immeuble = m.bat(1, "immeuble")
        m.recevoir(immeuble, "savoir")
        r = m.calcul()
        self.assertEqual(r["batiments"][immeuble]["points"]["UC"], 3 + cat.POINTS_PAR_ITEM_SANS_SOURCE)
        self.assertEqual(stock(r, "savoir")["pris"], 1)

    def test_taux_de_l_equilibrage(self):
        self.assertEqual((cat.POINTS_PAR_ITEM, cat.POINTS_PAR_ITEM_COMPLEXE, cat.POINTS_PAR_ITEM_SANS_SOURCE), (1, 2, 2))
        self.assertEqual((cat.PLACES_PAR_SOURCE, cat.PRODUCTION_MAX, cat.COUT_CIVIL), (6, 4, 1))
        self.assertEqual([cat.emplacements(t) for t in ("maison", "immeuble", "caserne", "forteresse", "eglise", "cathedrale")],
                         [1, 2, 1, 2, 1, 2])


class SourceTest(unittest.TestCase):
    def test_premier_item_par_defaut(self):
        m = Monde()
        champ = m.bat(1, "champ")
        self.assertEqual(m.calcul()["batiments"][champ]["production"], {"ble": cat.PLACES_PAR_SOURCE})

    def test_item_choisi(self):
        m = Monde()
        mine = m.bat(1, "mine")
        m.produire(mine, "charbon")
        r = m.calcul()
        self.assertEqual(r["batiments"][mine]["production"], {"charbon": 6})
        self.assertEqual(stock(r, "charbon")["libre"], 6)

    def test_choix_incompatible_ou_double(self):
        m = Monde()
        mine = m.bat(1, "mine")
        m.produire(mine, "ble")
        m.produire(mine, "or")
        m.produire(mine, "fer")
        r = m.calcul()
        self.assertEqual(codes(r), ["source_incompatible", "source_double"])
        self.assertEqual(r["batiments"][mine]["production"], {"or": 6})

    def test_paturage_selon_ses_especes(self):
        m = Monde()
        vaches = m.bat(1, "paturage", animaux={"vaches": 4})
        m.produire(vaches, "laine")
        mixte = m.bat(1, "paturage", animaux={"vaches": 4, "moutons": 6})
        m.produire(mixte, "laine")
        r = m.calcul()
        self.assertEqual(codes(r), ["source_incompatible"])
        self.assertEqual(r["batiments"][vaches]["production"], {"lait": 6})
        self.assertEqual(r["batiments"][mixte]["production"], {"laine": 6})

    def test_paturage_sans_animaux(self):
        m = Monde()
        m.bat(1, "paturage", animaux={"poules": 2})
        self.assertEqual(codes(m.calcul()), ["animaux"])


class ProductionTest(unittest.TestCase):
    def test_forge_pour_deux_casernes(self):
        # Une mine produit 6 fers ; la forge en prend 2 par arme, pour 2 armes, une pour chaque caserne
        m = Monde()
        m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne1, caserne2 = m.bat(1, "caserne"), m.bat(1, "caserne")
        p = m.produire(forge, "armes", 2)
        m.recevoir(caserne1, "armes")
        m.recevoir(caserne2, "armes")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][caserne1]["points"]["UM"], 2)
        self.assertEqual(r["batiments"][caserne2]["points"]["UM"], 2)
        self.assertEqual(r["productions"][p]["statut"], "servie")
        self.assertEqual(stock(r, "fer"), {"produit": 6, "achete": 0, "pris": 4, "cede": 0, "libre": 2})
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

    def test_plusieurs_recettes(self):
        # Armes (2 fers) et armes lourdes (2 fers et 1 charbon) dans la même forge
        m = Monde()
        m.bat(1, "mine")
        m.produire(m.bat(1, "mine"), "charbon")
        forge = m.bat(1, "forge")
        legeres = m.produire(forge, "armes", 1)
        lourdes = m.produire(forge, "armes_lourdes", 1)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual((r["productions"][legeres]["statut"], r["productions"][lourdes]["statut"]), ("servie", "servie"))
        self.assertEqual((stock(r, "fer")["pris"], stock(r, "charbon")["pris"]), (4, 1))
        self.assertEqual((r["batiments"][forge]["quantite"], r["batiments"][forge]["produits"]), (2, 2))

    def test_production_max_toutes_recettes(self):
        m = Monde()
        for _ in range(2):
            m.bat(1, "mine")
        forge = m.bat(1, "forge")
        armes = m.produire(forge, "armes", 3)
        outils = m.produire(forge, "outils", 2)
        r = m.calcul()
        self.assertEqual(codes(r), ["production_trop"])
        self.assertEqual((r["productions"][armes]["produits"], r["productions"][outils]["produits"]), (3, 1))
        self.assertEqual(r["batiments"][forge]["quantite"], cat.PRODUCTION_MAX)

    def test_production_incompatible_ou_double(self):
        m = Monde()
        m.bat(1, "champ")
        forge, boulangerie, maison = m.bat(1, "forge"), m.bat(1, "boulangerie"), m.bat(1, "maison")
        m.produire(forge, "pain")
        m.produire(boulangerie, "pain")
        m.produire(boulangerie, "pain", 2)
        m.produire(maison, "pain")
        self.assertEqual(codes(m.calcul()), ["production_incompatible", "production_double", "production_incompatible"])

    def test_atelier_sans_production_ne_prend_rien(self):
        m = Monde()
        m.bat(1, "champ")
        m.bat(1, "boulangerie")
        r = m.calcul()
        self.assertEqual(stock(r, "ble")["libre"], 6)
        self.assertNotIn("pain", r["inventaire"][0]["items"])

    def test_productions_servies_dans_l_ordre(self):
        # 6 blés pour une boulangerie (2 pains : 4 blés) puis une taverne (2 bières) : la taverne n'en fait qu'une
        m = Monde()
        m.bat(1, "champ")
        boulangerie, taverne = m.bat(1, "boulangerie"), m.bat(1, "taverne")
        p1 = m.produire(boulangerie, "pain", 2)
        p2 = m.produire(taverne, "biere", 2)
        r = m.calcul()
        self.assertEqual((r["productions"][p1]["produits"], r["productions"][p2]["produits"]), (2, 1))

    def test_ingredient_au_choix(self):
        # Habits : 2 coton ou laine ; 6 cotons et 6 laines pour 4 habits
        m = Monde()
        m.produire(m.bat(1, "champ"), "coton")
        m.produire(m.bat(1, "paturage", animaux={"moutons": 4}), "laine")
        tisserand = m.bat(1, "tisserand")
        p = m.produire(tisserand, "habits", 4)
        r = m.calcul()
        self.assertEqual(r["productions"][p]["statut"], "servie")
        self.assertEqual((stock(r, "coton")["pris"], stock(r, "laine")["pris"]), (6, 2))

    def test_ingredient_fini(self):
        # Saucisses : 2 viandes et 1 pain, que la boulangerie a fait avant
        m = Monde()
        m.bat(1, "champ")
        m.bat(1, "paturage", animaux={"cochons": 4})
        m.produire(m.bat(1, "boulangerie"), "pain", 1)
        saucisses = m.produire(m.bat(1, "boucherie"), "saucisses", 1)
        maison = m.bat(1, "maison")
        m.recevoir(maison, "saucisses")
        r = m.calcul()
        self.assertEqual(r["productions"][saucisses]["statut"], "servie")
        self.assertEqual(stock(r, "pain")["pris"], 1)
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 1 + cat.POINTS_PAR_ITEM_COMPLEXE)

    def test_ingredient_complexe(self):
        # Bijoux : 1 or et 1 outil précis (lui-même item complexe)
        m = Monde()
        m.bat(1, "mine")
        m.produire(m.bat(1, "mine"), "charbon")
        m.produire(m.bat(1, "mine"), "or")
        m.produire(m.bat(1, "forge"), "outils_precis", 1)
        bijoux = m.produire(m.bat(1, "orfevrerie"), "bijoux", 1)
        immeuble = m.bat(1, "immeuble")
        m.recevoir(immeuble, "bijoux")
        r = m.calcul()
        self.assertEqual(r["productions"][bijoux]["statut"], "servie")
        self.assertEqual(r["batiments"][immeuble]["points"]["UC"], 3 + 2)

    def test_recette_incomplete(self):
        # Pâtisserie : 2 blés et 1 fruit ou miel ; sans fruit ni miel, rien n'est pris
        m = Monde()
        m.bat(1, "champ")
        p = m.produire(m.bat(1, "boulangerie"), "patisserie", 1)
        r = m.calcul()
        self.assertEqual(r["productions"][p]["statut"], "manque")
        self.assertEqual(stock(r, "ble")["libre"], 6)


class ReceptionTest(unittest.TestCase):
    def test_emplacements_du_batiment(self):
        m = Monde()
        m.bat(1, "mine")
        m.bat(1, "mine")
        forge, caserne, forteresse = m.bat(1, "forge"), m.bat(1, "caserne"), m.bat(1, "forteresse")
        m.produire(forge, "armes", 4)
        m.recevoir(caserne, "armes", fois=2)
        m.recevoir(forteresse, "armes", fois=2)
        r = m.calcul()
        self.assertEqual(codes(r), ["receveur_plein"])
        self.assertEqual((r["batiments"][caserne]["points"]["UM"], r["batiments"][caserne]["items_recus"]), (2, 1))
        self.assertEqual((r["batiments"][forteresse]["points"]["UM"], r["batiments"][forteresse]["emplacements"]), (5, 2))

    def test_item_au_mauvais_type(self):
        m = Monde()
        m.bat(1, "mine")
        forge, maison = m.bat(1, "forge"), m.bat(1, "maison")
        m.produire(forge, "armes")
        m.recevoir(maison, "armes")
        r = m.calcul()
        self.assertEqual(codes(r), ["reception_incompatible"])
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 1)

    def test_reception_sans_item(self):
        m = Monde()
        maison = m.bat(1, "maison")
        recue = m.recevoir(maison, "pain")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual((r["receptions"][recue]["statut"], r["receptions"][recue]["points"]), ("manque", 0))

    def test_receptions_servies_dans_l_ordre(self):
        m = Monde()
        m.bat(1, "bibliotheque")
        maison1, maison2 = m.bat(1, "maison"), m.bat(1, "maison")
        premiere = m.recevoir(maison1, "savoir")
        seconde = m.recevoir(maison2, "savoir")
        r = m.calcul()
        self.assertEqual((r["receptions"][premiere]["statut"], r["receptions"][seconde]["statut"]), ("servie", "manque"))

    def test_ur_a_la_religion_du_batiment(self):
        m = Monde()
        m.produire(m.bat(1, "rucher"), "cire")
        m.produire(m.bat(1, "ciergerie"), "bougie")
        cathedrale = m.bat(1, "cathedrale", religion_id=3)
        m.bat(1, "eglise", religion_id=4)
        m.recevoir(cathedrale, "bougie")
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UR"], {3: 4, 4: 1})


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
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 2)
        self.assertEqual(len(r["inventaire"]), 1)

    def test_villes_non_reliees(self):
        r, caserne, recue = self.deux_villes()
        self.assertEqual(r["receptions"][recue]["statut"], "manque")
        self.assertEqual(len(r["inventaire"]), 2)

    def test_coupee_depuis_peu_en_alerte(self):
        r, caserne, recue = self.deux_villes("coupee", depuis_jours_rp=1)
        self.assertEqual(r["receptions"][recue]["statut"], "alerte")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 2)
        self.assertEqual(len(r["groupes"]), 2)  # les points ne se partagent plus

    def test_coupee_depuis_longtemps_suspendue(self):
        r, caserne, recue = self.deux_villes("coupee", depuis_jours_rp=cat.ALERTE_JOURS_RP + 1)
        self.assertEqual(r["receptions"][recue]["statut"], "suspendue")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 1)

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
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 1)

    def test_source_occupee_item_a_moitie(self):
        r, caserne, recue = self.chaine("mine")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 1.5)
        self.assertTrue(r["receptions"][recue]["degrade"])

    def test_atelier_occupe_item_a_moitie(self):
        r, caserne, _ = self.chaine("forge")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 1.5)

    def test_items_sains_d_abord(self):
        m = Monde()
        occupee = m.bat(1, "mine")
        m.bat(1, "mine")
        forge, caserne = m.bat(1, "forge"), m.bat(1, "caserne")
        m.occuper(occupee)
        m.produire(forge, "armes")
        m.recevoir(caserne, "armes")
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 2)

    def test_sans_source_occupe(self):
        m = Monde()
        arene, caserne = m.bat(1, "arene"), m.bat(1, "caserne")
        m.occuper(arene)
        m.recevoir(caserne, "entrainement")
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 2)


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
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 2)
        self.assertEqual(stock(r, "pain", reseau=1)["cede"], 1)
        self.assertEqual(stock(r, "pain", reseau=2), {"produit": 0, "achete": 1, "pris": 1, "cede": 0, "libre": 0})

    def test_cession_avant_les_receptions_du_cedant(self):
        m = self.monde()
        m.bat(1, "bibliotheque")
        maison_cedant, maison_acheteur = m.bat(1, "maison"), m.bat(2, "maison")
        propre = m.recevoir(maison_cedant, "savoir")
        m.ceder(10, 20, "savoir", 1, 2)
        m.recevoir(maison_acheteur, "savoir")
        r = m.calcul()
        self.assertEqual(r["receptions"][propre]["statut"], "manque")
        self.assertEqual(r["batiments"][maison_acheteur]["points"]["UC"], 3)

    def test_cession_d_items_bruts(self):
        m = self.monde()
        m.bat(1, "mine")
        forge, forteresse = m.bat(2, "forge"), m.bat(2, "forteresse")
        m.ceder(10, 20, "fer", 1, 2, nombre=4)
        m.produire(forge, "armes", 2)
        m.recevoir(forteresse, "armes", fois=2)
        self.assertEqual(m.calcul()["batiments"][forteresse]["points"]["UM"], 5)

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
        self.assertEqual(m.calcul()["batiments"][maison]["points"]["UC"], 1 + cat.POINTS_PAR_ITEM_SANS_SOURCE * cat.PART_ITEM_OCCUPE)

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
        self.assertEqual(r["villes"][1]["UM"], 3)
        self.assertEqual(r["villes"][1]["UM_retenues"], 1)

    def test_pas_de_soldats_sans_habitants(self):
        # Une mine sans logement : aucun habitant (jamais en dessous de zéro), aucun soldat retenu
        m = Monde()
        m.bat(1, "mine")
        m.bat(1, "caserne")
        r = m.calcul()
        self.assertEqual((r["villes"][1]["UC"], r["villes"][1]["UM_retenues"]), (0, 0))
        self.assertEqual(r["villes"][1]["UC_total"], 0)   # la mine emploie quelqu'un, mais personne n'habite ici
        self.assertEqual(r["groupes"][0]["plafond_UM"], 0)
        self.assertEqual(r["civilisations"][10]["UC"], 0)

    def test_une_ville_sans_habitants_ne_retire_rien_aux_autres(self):
        m = Monde({1: 1, 2: 1})
        m.bat(1, "mine")
        m.bat(1, "forge")
        m.bat(2, "immeuble")
        m.connexion(1, 2, "ouverte")
        r = m.calcul()
        self.assertEqual((r["villes"][1]["UC"], r["villes"][2]["UC"]), (0, 3))
        self.assertEqual(r["groupes"][0]["total"]["UC"], 3)
        self.assertEqual(r["civilisations"][1]["UC"], 3)
        self.assertEqual(r["civilisations"][1]["UC_total"], 3)

    def test_habitants_libres_et_en_tout(self):
        m = Monde({1: 1})
        for type_ in ("immeuble", "immeuble", "mine", "forge"):
            m.bat(1, type_)
        r = m.calcul()
        for score in (r["villes"][1], r["civilisations"][1]):
            self.assertEqual((score["UC"], score["UC_total"]), (4, 6))

    def test_plafond_sur_les_habitants_en_tout(self):
        # Le plafond des soldats compte les travailleurs : 6 habitants, pas les 4 libres
        m = Monde({1: 1})
        for type_ in ("immeuble", "immeuble", "mine", "forge", "forteresse", "forteresse", "forteresse"):
            m.bat(1, type_)
        r = m.calcul()
        self.assertEqual((r["groupes"][0]["total"]["UC"], r["groupes"][0]["total"]["UC_total"]), (4, 6))
        self.assertEqual((r["groupes"][0]["plafond_UM"], r["villes"][1]["UM"], r["villes"][1]["UM_retenues"]), (6, 9, 6))

    def test_points_partages(self):
        m = Monde({1: 10, 2: 10})
        m.bat(1, "maison")
        m.bat(2, "maison")
        m.connexion(1, 2)
        r = m.calcul()
        self.assertEqual(r["groupes"][0]["total"]["UC"], 2)
        self.assertEqual(r["civilisations"][10]["UC"], 2)


class SimulationTest(unittest.TestCase):
    """Villes types de docs/SCORE_RP.md (« Exemples »)."""

    def test_petite_ville(self):
        # 4 maisons, un champ et une boulangerie : 3 pains pour 3 maisons
        m = Monde()
        maisons = [m.bat(1, "maison") for _ in range(4)]
        m.bat(1, "champ")
        boulangerie = m.bat(1, "boulangerie")
        m.produire(boulangerie, "pain", 3)
        for maison in maisons[:3]:
            m.recevoir(maison, "pain")
        self.assertEqual(m.calcul()["villes"][1]["UC"], 4 + 3 - 2)

    def test_ville_moyenne(self):
        # 2 immeubles et 10 maisons (14 emplacements) ; 4 sources et 4 ateliers (8 habitants) ; 3 spéciaux sans source
        m = Monde()
        logements = [m.bat(1, "immeuble") for _ in range(2)] + [m.bat(1, "maison") for _ in range(10)]
        m.bat(1, "champ")
        m.bat(1, "champ")
        m.bat(1, "paturage", animaux={"cochons": 4})
        m.bat(1, "pecherie")
        for type_, item, nombre in (("boulangerie", "pain", 4), ("taverne", "biere", 2), ("boucherie", "roti", 3),
                                    ("poissonnerie", "soupe_poisson", 2)):
            m.produire(m.bat(1, type_), item, nombre)
        for special in ("hotel_de_ville", "bibliotheque", "hopital"):
            m.bat(1, special)
        demandes = ["pain"] * 4 + ["biere"] * 2 + ["roti"] * 3 + ["soupe_poisson"] * 2 + ["administration", "savoir", "soins"]
        for rang, item in enumerate(demandes):
            m.recevoir(logements[rang % len(logements)], item)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["villes"][1]["UC"], 16 + 11 + 3 * 2 - 8)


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
