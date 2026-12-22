"""
Tests du score RP (api/services/score_rp) : règles de SCORE_RP.md, un cas par règle.

Depuis Shard-API :  .venv/bin/python -m unittest tests.test_score_rp -v
(sans dépendance de plus ; pytest les lit aussi s'il est installé)
"""
import json
import unittest

from api.services.score_rp import catalogue as cat
from api.services.score_rp.ancien_calcul import Alimentation, Batiment, Cession, Connexion, Etat, ItemDonne, calculer, nouvelles_anomalies


class Monde:
    """Construit un état pas à pas : m = Monde({1: 10}) ; mine = m.bat(1, "mine") ; m.alim(mine, forge, "minerai")…"""

    def __init__(self, villes: dict[int, int] | None = None):
        self.etat = Etat(villes=dict(villes or {1: 10}))
        self._id = 0

    def _suivant(self):
        self._id += 1
        return self._id

    def bat(self, ville_id: int, type_: str, **champs) -> int:
        b = Batiment(id=self._suivant(), ville_id=ville_id, type=type_, **champs)
        self.etat.batiments.append(b)
        return b.id

    def alim(self, source_id: int, bonus_id: int, item: str, cession_id: int | None = None) -> int:
        a = Alimentation(id=self._suivant(), source_id=source_id, bonus_id=bonus_id, item=item, cession_id=cession_id)
        self.etat.alimentations.append(a)
        return a.id

    def item(self, producteur_id: int, receveur_id: int, fois: int = 1, cession_id: int | None = None) -> list[int]:
        ids = []
        for _ in range(fois):
            i = ItemDonne(id=self._suivant(), producteur_id=producteur_id, receveur_id=receveur_id, cession_id=cession_id)
            self.etat.items.append(i)
            ids.append(i.id)
        return ids

    def connexion(self, a: int, b: int, etat: str = "ouverte", **champs) -> int:
        c = Connexion(id=self._suivant(), ville_a=a, ville_b=b, etat=etat, **champs)
        self.etat.connexions.append(c)
        return c.id

    def ceder(self, cedant: int, acheteur: int, batiment_id: int, nombre: int = 1) -> int:
        c = Cession(id=self._suivant(), cedant_id=cedant, acheteur_id=acheteur, batiment_id=batiment_id, nombre=nombre)
        self.etat.cessions.append(c)
        return c.id

    def occuper(self, batiment_id: int):
        next(b for b in self.etat.batiments if b.id == batiment_id).occupe = True

    def calcul(self):
        return calculer(self.etat)


def codes(resultat) -> list[str]:
    return [a["code"] for a in resultat["anomalies"]]


class CatalogueTest(unittest.TestCase):
    def test_chaines_completes(self):
        produits = {item for info in cat.BATIMENTS.values() for item in info.get("produit") or ()}
        produits |= {item for espece in cat.ESPECES.values() for item in espece["items"]}
        for cle, info in cat.BATIMENTS.items():
            for item in info.get("accepte") or ():
                self.assertIn(item, produits, f"{cle} attend {item}, qu'aucune source ne produit")
                self.assertIn(item, cat.ITEMS_BRUTS)
            if info.get("item"):
                self.assertIn(info["item"], cat.ITEMS_FINIS, cle)
        for cle, item in cat.ITEMS_FINIS.items():
            for cible in item["donne_a"]:
                self.assertIn(cible, cat.BATIMENTS, f"{cle} est donné à un type inconnu : {cible}")
            self.assertIn(item["unite"], cat.UNITES)

    def test_vin_du_pressoir(self):
        self.assertEqual(cat.item_fini("pressoir"), "vin")
        self.assertEqual(cat.item_fini("taverne"), "biere")

    def test_catalogue_public_serialisable(self):
        donnees = cat.catalogue_public()
        json.dumps(donnees)
        self.assertEqual(len(donnees["batiments"]), len(cat.BATIMENTS))


class LogementsTest(unittest.TestCase):
    def test_maison_et_immeuble(self):
        m = Monde()
        maison = m.bat(1, "maison")
        immeuble = m.bat(1, "immeuble")
        r = m.calcul()
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 5)
        self.assertEqual(r["batiments"][immeuble]["points"]["UC"], 10)
        self.assertEqual(r["villes"][1]["UC"], 15)

    def test_les_items_des_logements_vont_aux_deux(self):
        m = Monde()
        bibliotheque, maison, immeuble = m.bat(1, "bibliotheque"), m.bat(1, "maison"), m.bat(1, "immeuble")
        m.item(bibliotheque, immeuble)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][immeuble]["points"]["UC"], 10 + cat.POINTS_PAR_ITEM_SANS_SOURCE)
        self.assertIn("maison", cat.ITEMS_FINIS["pain"]["donne_a"])


class ChainesTest(unittest.TestCase):
    def test_exemple_forge_deux_mines(self):
        # SCORE_RP.md : une forge alimentée par 2 mines produit 2 armes (+1 UM chacune), à répartir entre les casernes
        m = Monde()
        mine1, mine2 = m.bat(1, "mine"), m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne1, caserne2 = m.bat(1, "caserne"), m.bat(1, "caserne")
        m.alim(mine1, forge, "minerai")
        m.alim(mine2, forge, "minerai")
        m.item(forge, caserne1)
        m.item(forge, caserne2)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][caserne1]["points"]["UM"], 6)
        self.assertEqual(r["batiments"][caserne2]["points"]["UM"], 6)
        self.assertEqual(r["villes"][1]["UM"], 12)
        self.assertEqual(r["batiments"][forge]["bonus_inutilises"], 0)
        self.assertEqual(r["batiments"][mine1]["places_libres"], 2)

    def test_deux_items_au_meme_batiment_et_un_bonus_garde(self):
        m = Monde()
        mines = [m.bat(1, "mine") for _ in range(3)]
        forge = m.bat(1, "forge")
        caserne = m.bat(1, "caserne")
        for mine in mines:
            m.alim(mine, forge, "minerai")
        m.item(forge, caserne, fois=2)
        r = m.calcul()
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 7)
        self.assertEqual(r["batiments"][forge]["bonus_inutilises"], 1)
        self.assertEqual(r["inventaire"]["bonus_inutilises"], [{"producteur_id": forge, "item": "armes", "nombre": 1}])

    def test_bonus_sans_source_ne_produit_rien(self):
        m = Monde()
        forge = m.bat(1, "forge")
        caserne = m.bat(1, "caserne")
        m.item(forge, caserne)
        r = m.calcul()
        self.assertEqual(codes(r), ["item_sans_production"])
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)

    def test_source_trois_places(self):
        m = Monde()
        champ = m.bat(1, "champ")
        bonus = [m.bat(1, "boulangerie"), m.bat(1, "taverne"), m.bat(1, "boulangerie"), m.bat(1, "taverne")]
        for b in bonus:
            m.alim(champ, b, "ble")
        r = m.calcul()
        self.assertEqual(codes(r), ["source_pleine"])
        self.assertEqual(r["batiments"][champ]["places_libres"], 0)

    def test_une_source_plusieurs_fois_le_meme_bonus(self):
        m = Monde()
        champ = m.bat(1, "champ")
        boulangerie = m.bat(1, "boulangerie")
        for _ in range(3):
            m.alim(champ, boulangerie, "ble")
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][boulangerie]["items_produits"], 3)
        self.assertEqual(r["batiments"][champ]["places_libres"], 0)

    def test_bonus_sources_max(self):
        self.assertEqual(cat.PRODUCTION_MAX, 4)
        m = Monde()
        forge = m.bat(1, "forge")
        for _ in range(5):
            m.alim(m.bat(1, "mine"), forge, "minerai")
        r = m.calcul()
        self.assertEqual(codes(r), ["bonus_plein"])
        self.assertEqual(r["batiments"][forge]["items_produits"], 4)

    def test_receveur_deux_items(self):
        m = Monde()
        forge = m.bat(1, "forge")
        for _ in range(3):
            m.alim(m.bat(1, "mine"), forge, "minerai")
        arene = m.bat(1, "arene")
        caserne = m.bat(1, "caserne")
        m.item(forge, caserne, fois=2)
        m.item(arene, caserne)
        r = m.calcul()
        self.assertEqual(codes(r), ["receveur_plein"])
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 7)

    def test_item_au_mauvais_type(self):
        m = Monde()
        mine = m.bat(1, "mine")
        forge = m.bat(1, "forge")
        tour = m.bat(1, "tour")
        m.alim(mine, forge, "minerai")
        m.item(forge, tour)
        self.assertEqual(codes(m.calcul()), ["item_incompatible"])

    def test_source_incompatible(self):
        m = Monde()
        champ = m.bat(1, "champ")
        forge = m.bat(1, "forge")
        m.alim(champ, forge, "ble")
        self.assertEqual(codes(m.calcul()), ["alimentation_incompatible"])


class PaturagesTest(unittest.TestCase):
    def test_specialise_trois_places(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"moutons": 6})
        r = m.calcul()
        self.assertEqual(r["batiments"][paturage]["places"], 3)
        self.assertEqual(r["inventaire"]["places_libres"][0]["items"], ["laine"])

    def test_mixte_deux_places(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"moutons": 4, "vaches": 5})
        tisserand, tannerie, boucherie = m.bat(1, "tisserand"), m.bat(1, "tannerie"), m.bat(1, "boucherie")
        m.alim(paturage, tisserand, "laine")
        m.alim(paturage, tannerie, "peaux")
        m.alim(paturage, boucherie, "betail")
        r = m.calcul()
        self.assertEqual(r["batiments"][paturage]["places"], 2)
        self.assertEqual(codes(r), ["source_pleine"])

    def test_espece_a_partir_de_quatre_animaux(self):
        m = Monde()
        m.bat(1, "paturage", animaux={"vaches": 3})
        self.assertEqual(codes(m.calcul()), ["animaux"])

    def test_item_d_une_espece_absente(self):
        m = Monde()
        paturage = m.bat(1, "paturage", animaux={"moutons": 6})
        boucherie = m.bat(1, "boucherie")
        m.alim(paturage, boucherie, "betail")
        self.assertEqual(codes(m.calcul()), ["alimentation_incompatible"])


class ReligionTest(unittest.TestCase):
    def test_ur_a_la_religion_du_batiment(self):
        m = Monde()
        jardin = m.bat(1, "jardin_herbes")
        encens = m.bat(1, "atelier_encens")
        temple = m.bat(1, "temple", religion_id=3)
        m.bat(1, "chapelle", religion_id=4)
        m.alim(jardin, encens, "herbes")
        m.item(encens, temple)
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UR"], {3: 8, 4: 2})
        self.assertEqual(r["villes"][1]["UR_total"], 10)

    def test_monastere_ur_et_uc(self):
        m = Monde()
        m.bat(1, "monastere", religion_id=3)
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UR"], {3: 4})
        self.assertEqual(r["villes"][1]["UC"], 2)

    def test_religion_obligatoire(self):
        m = Monde()
        m.bat(1, "temple")
        self.assertEqual(codes(m.calcul()), ["religion"])


class LimitesTest(unittest.TestCase):
    def test_un_par_ville(self):
        m = Monde({1: 10, 2: 10})
        m.bat(1, "forteresse")
        m.bat(1, "forteresse")
        m.bat(2, "forteresse")
        r = m.calcul()
        self.assertEqual(codes(r), ["limite_ville"])

    def test_monument_un_par_civilisation(self):
        m = Monde({1: 10, 2: 10, 3: 20})
        m.bat(1, "palais")
        m.bat(2, "palais")
        m.bat(3, "palais")
        m.bat(2, "grande_bibliotheque")
        r = m.calcul()
        self.assertEqual(codes(r), ["limite_civilisation"])
        self.assertEqual(r["villes"][1]["UC"], 35)
        self.assertEqual(r["villes"][2]["UC"], 60)

    def test_phare_demande_un_port(self):
        m = Monde()
        m.bat(1, "phare")
        self.assertEqual(codes(m.calcul()), ["limite_port"])
        m.bat(1, "port")
        self.assertEqual(codes(m.calcul()), [])


class SansSourceTest(unittest.TestCase):
    def test_hotel_de_ville_et_arene(self):
        m = Monde()
        hotel = m.bat(1, "hotel_de_ville")
        arene = m.bat(1, "arene")
        maison = m.bat(1, "maison")
        caserne = m.bat(1, "caserne")
        m.item(hotel, maison)
        m.item(arene, caserne)
        r = m.calcul()
        self.assertEqual(r["batiments"][maison]["points"]["UC"], 7)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 7)

    def test_un_seul_item_sans_source(self):
        m = Monde()
        bibliotheque = m.bat(1, "bibliotheque")
        maisons = [m.bat(1, "maison") for _ in range(2)]
        m.item(bibliotheque, maisons[0])
        m.item(bibliotheque, maisons[1])
        self.assertEqual(codes(m.calcul()), ["item_sans_production"])


class OccupationTest(unittest.TestCase):
    def test_batiment_occupe_moitie(self):
        m = Monde()
        mine = m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne = m.bat(1, "caserne")
        m.alim(mine, forge, "minerai")
        m.item(forge, caserne)
        m.occuper(caserne)
        r = m.calcul()
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 3)

    def test_source_occupee_item_a_un(self):
        m = Monde()
        mine = m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne = m.bat(1, "caserne")
        m.alim(mine, forge, "minerai")
        i, = m.item(forge, caserne)
        m.occuper(mine)
        r = m.calcul()
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5.5)
        self.assertTrue(r["items"][i]["degrade"])

    def test_items_sains_d_abord(self):
        # Forge alimentée par une mine occupée et une mine libre, un seul item donné : il vient de la mine libre
        m = Monde()
        occupee, libre = m.bat(1, "mine"), m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne = m.bat(1, "caserne")
        m.alim(occupee, forge, "minerai")
        m.alim(libre, forge, "minerai")
        m.item(forge, caserne)
        m.occuper(occupee)
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 6)


class ConnexionsTest(unittest.TestCase):
    def chaine_entre_deux_villes(self, etat_connexion: str | None, civilisation_b: int = 10):
        m = Monde({1: 10, 2: civilisation_b})
        mine = m.bat(1, "mine")
        forge = m.bat(1, "forge")
        caserne = m.bat(2, "caserne")
        m.alim(mine, forge, "minerai")
        i, = m.item(forge, caserne)
        if etat_connexion:
            m.connexion(1, 2, etat_connexion)
        return m.calcul(), caserne, i

    def test_villes_non_reliees(self):
        r, caserne, i = self.chaine_entre_deux_villes(None)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)
        self.assertEqual(r["items"][i]["raison"], "villes non reliées")
        self.assertEqual(codes(r), [])

    def test_connexion_ouverte(self):
        r, caserne, _ = self.chaine_entre_deux_villes("ouverte")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 6)
        self.assertEqual(len(r["groupes"]), 1)
        self.assertEqual(r["groupes"][0]["villes"], [1, 2])

    def test_connexion_coupee(self):
        r, caserne, _ = self.chaine_entre_deux_villes("coupee")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)
        self.assertEqual(len(r["groupes"]), 2)

    def test_connexion_occupee(self):
        r, caserne, i = self.chaine_entre_deux_villes("occupee")
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5.5)
        self.assertTrue(r["items"][i]["degrade"])

    def test_connexion_entre_civilisations(self):
        r, caserne, _ = self.chaine_entre_deux_villes("ouverte", civilisation_b=20)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)
        self.assertEqual(len(r["groupes"]), 2)

    def test_points_partages(self):
        m = Monde({1: 10, 2: 10, 3: 10})
        m.bat(1, "immeuble")   # 10 UC
        m.bat(2, "maison")   # 5 UC
        m.bat(3, "maison")   # 5 UC
        m.connexion(1, 2, "ouverte")
        m.connexion(2, 3, "occupee")
        r = m.calcul()
        groupes = {tuple(g["villes"]): g for g in r["groupes"]}
        self.assertEqual(groupes[(1, 2)]["total"]["UC"], 17.5)   # 15 + 50 % de 5
        self.assertEqual(groupes[(3,)]["total"]["UC"], 12.5)     # 5 + 50 % de 15
        self.assertEqual(r["civilisations"][10]["UC"], 20)        # sans double compte


class ReglesConnexionsTest(unittest.TestCase):
    """Lot 6 : distance et cartographe, ports, phares, bateaux, doublons."""

    def deux_villes(self):
        m = Monde({1: 10, 2: 10})
        m.bat(1, "immeuble")   # 10 UC
        return m

    def relie(self, r, connexion_id):
        return r["connexions"][connexion_id]["relie"]

    def test_route_longue_sans_cartographe(self):
        m = self.deux_villes()
        c = m.connexion(1, 2, longueur=900)
        r = m.calcul()
        self.assertIn("connexion_cartographe", codes(r))
        self.assertFalse(self.relie(r, c))
        self.assertEqual(len(r["groupes"]), 2)   # la route invalide ne relie rien

    def test_relais_et_cartographe(self):
        m = self.deux_villes()
        c = m.connexion(1, 2, longueur=900, relais=1)   # 450 blocs entre deux relais
        self.assertTrue(self.relie(m.calcul(), c))
        m = self.deux_villes()
        m.bat(2, "cartographe")
        c = m.connexion(1, 2, longueur=3000)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(len(r["groupes"]), 1)

    def test_liaison_maritime(self):
        m = self.deux_villes()
        m.bat(1, "port")
        c = m.connexion(1, 2, type="maritime", longueur=300, bateau_a=True)
        self.assertIn("connexion_port", codes(m.calcul()))
        m.bat(2, "port")
        r = m.calcul()
        self.assertTrue(self.relie(r, c))
        self.assertEqual(r["groupes"][0]["villes"], [1, 2])

    def test_bateau_obligatoire(self):
        m = self.deux_villes()
        m.bat(1, "port"), m.bat(2, "port")
        m.connexion(1, 2, type="maritime", longueur=300)
        self.assertIn("connexion_bateau", codes(m.calcul()))

    def test_un_port_une_liaison_trois_avec_un_phare(self):
        m = Monde({1: 10, 2: 10, 3: 10, 4: 10, 5: 10})
        for v in range(1, 6):
            m.bat(v, "port")
        liaisons = [m.connexion(1, v, type="maritime", longueur=100, bateau_a=True) for v in (2, 3)]
        r = m.calcul()
        self.assertTrue(self.relie(r, liaisons[0]))
        self.assertFalse(self.relie(r, liaisons[1]))
        self.assertIn("connexion_ports_pleins", codes(r))
        m.bat(1, "phare")   # 1 + 2 liaisons
        liaisons += [m.connexion(1, v, type="maritime", longueur=100, bateau_a=True) for v in (4, 5)]
        r = m.calcul()
        self.assertEqual([self.relie(r, c) for c in liaisons], [True, True, True, False])
        self.assertEqual(codes(r), ["connexion_ports_pleins"])

    def test_doublon_et_boucle(self):
        m = self.deux_villes()
        m.connexion(1, 2)
        m.connexion(2, 1)
        m.connexion(1, 1)
        self.assertEqual(sorted(codes(m.calcul())), ["connexion_boucle", "connexion_double"])

    def test_proposee_ne_relie_pas(self):
        m = self.deux_villes()
        c = m.connexion(1, 2, "proposee")
        r = m.calcul()
        self.assertTrue(r["connexions"][c]["valide"])
        self.assertFalse(self.relie(r, c))

    def test_autre_bout_inconnu(self):
        # Connexion vers une ville d'une autre civilisation non chargée : seul le bout connu est vérifié
        m = Monde({1: 10})
        m.bat(1, "port")
        c = m.connexion(1, 99, type="maritime", longueur=5000, bateau_a=True)
        self.assertTrue(m.calcul()["connexions"][c]["valide"])


class PlafondSoldatsTest(unittest.TestCase):
    def test_um_plafonnees_a_75_pour_cent(self):
        m = Monde()
        m.bat(1, "immeuble")   # 10 UC
        m.bat(1, "forteresse")         # 20 UM
        r = m.calcul()
        self.assertEqual(r["villes"][1]["UM"], 20)
        self.assertEqual(r["villes"][1]["UM_retenues"], 7.5)
        self.assertEqual(r["groupes"][0]["plafond_UM"], 7.5)
        self.assertEqual(r["civilisations"][10]["UM"], 7.5)

    def test_villes_reliees_additionnees(self):
        m = Monde({1: 10, 2: 10})
        for _ in range(4):
            m.bat(1, "immeuble")   # 40 UC
        m.bat(2, "forteresse")             # 20 UM, sans habitant
        m.connexion(1, 2)
        r = m.calcul()
        self.assertEqual(r["villes"][2]["UM_retenues"], 20)


class ValidationTest(unittest.TestCase):
    def test_nouvelles_anomalies(self):
        m = Monde()
        m.bat(1, "forteresse")
        avant = m.calcul()
        m.bat(1, "forteresse")
        apres = m.calcul()
        self.assertEqual([a["code"] for a in nouvelles_anomalies(avant, apres)], ["limite_ville"])
        self.assertEqual(nouvelles_anomalies(apres, apres), [])


class CommerceTest(unittest.TestCase):
    """Lot 7 : places de source et bonus cédés à une civilisation reliée par une liaison commerciale."""

    def monde(self, **route):
        # Civilisation 10 (ville 1) et 20 (ville 2), reliées par une route avec caravanier
        m = Monde({1: 10, 2: 20})
        m.connexion(1, 2, longueur=300, **({"caravanier": True} | route))
        return m

    def test_place_de_source_cedee(self):
        m = self.monde()
        mine = m.bat(1, "mine")
        forge = m.bat(2, "forge")
        caserne = m.bat(2, "caserne")
        cession = m.ceder(10, 20, mine, 2)
        m.alim(mine, forge, "minerai", cession_id=cession)
        m.item(forge, caserne)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][mine]["places_libres"], 1)   # 2 places cédées sur 3
        self.assertEqual(r["batiments"][mine]["places_cedees"], 2)
        self.assertEqual(r["cessions"][cession]["servies"], 1)
        base = cat.points_base("caserne").get("UM", 0)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], base + cat.POINTS_PAR_ITEM)

    def test_le_cedant_ne_reutilise_pas_une_place_cedee(self):
        m = self.monde()
        mine = m.bat(1, "mine")
        forges = [m.bat(1, "forge") for _ in range(2)]
        m.ceder(10, 20, mine, 2)
        m.alim(mine, forges[0], "minerai")
        m.alim(mine, forges[1], "minerai")
        self.assertEqual(codes(m.calcul()), ["source_pleine"])

    def test_sans_caravanier_rien_ne_passe(self):
        m = self.monde(caravanier=False)
        mine, forge, caserne = m.bat(1, "mine"), m.bat(2, "forge"), m.bat(2, "caserne")
        cession = m.ceder(10, 20, mine)
        m.alim(mine, forge, "minerai", cession_id=cession)
        m.item(forge, caserne)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][caserne]["points"].get("UM", 0), cat.points_base("caserne").get("UM", 0))
        self.assertEqual(r["batiments"][mine]["places_libres"], 2)   # la place reste réservée

    def test_bonus_cede(self):
        m = self.monde()
        mine, forge, caserne = m.bat(1, "mine"), m.bat(1, "forge"), m.bat(2, "caserne")
        m.alim(mine, forge, "minerai")
        cession = m.ceder(10, 20, forge)
        m.item(forge, caserne, cession_id=cession)
        r = m.calcul()
        self.assertEqual(codes(r), [])
        self.assertEqual(r["batiments"][forge]["bonus_inutilises"], 0)
        self.assertEqual(r["batiments"][forge]["bonus_cedes"], 1)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], cat.points_base("caserne").get("UM", 0) + cat.POINTS_PAR_ITEM)

    def test_bonus_cede_sans_production(self):
        m = self.monde()
        forge = m.bat(1, "forge")
        m.ceder(10, 20, forge)
        self.assertEqual(codes(m.calcul()), ["cession_sans_production"])

    def test_bonus_cede_ne_se_donne_pas_aussi_chez_soi(self):
        m = self.monde()
        mine, forge, caserne = m.bat(1, "mine"), m.bat(1, "forge"), m.bat(1, "caserne")
        m.alim(mine, forge, "minerai")
        m.ceder(10, 20, forge)
        m.item(forge, caserne)
        self.assertEqual(codes(m.calcul()), ["item_sans_production"])

    def test_pas_plus_que_cede(self):
        m = self.monde()
        mine, forges = m.bat(1, "mine"), [m.bat(2, "forge") for _ in range(2)]
        cession = m.ceder(10, 20, mine, 1)
        for forge in forges:
            m.alim(mine, forge, "minerai", cession_id=cession)
        self.assertEqual(codes(m.calcul()), ["cession_epuisee"])

    def test_cession_d_un_autre_acheteur(self):
        m = Monde({1: 10, 2: 20, 3: 30})
        mine, forge = m.bat(1, "mine"), m.bat(3, "forge")
        cession = m.ceder(10, 20, mine)
        m.alim(mine, forge, "minerai", cession_id=cession)
        self.assertEqual(codes(m.calcul()), ["alimentation_cession"])

    def test_liaison_maritime_dans_le_sens_du_bateau(self):
        m = Monde({1: 10, 2: 20})
        m.bat(1, "port")
        m.bat(2, "port")
        m.connexion(1, 2, type="maritime", longueur=300, bateau_b=True)   # seul le port de la ville 2 envoie
        r = m.calcul()
        self.assertEqual(r["commerce"], {(20, 10): "ouverte"})

    def test_liaison_occupee_degrade(self):
        m = self.monde(etat="occupee")
        mine, forge, caserne = m.bat(1, "mine"), m.bat(2, "forge"), m.bat(2, "caserne")
        cession = m.ceder(10, 20, mine)
        m.alim(mine, forge, "minerai", cession_id=cession)
        m.item(forge, caserne)
        r = m.calcul()
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], cat.points_base("caserne").get("UM", 0) + cat.POINTS_PAR_ITEM * cat.PART_ITEM_OCCUPE)



class EntrepotTest(unittest.TestCase):
    """Lot 9 : un entrepôt garde un temps les items d'une connexion coupée."""

    def chaine(self, entrepot=True, gardee=True, entrepot_occupe=False):
        m = Monde({1: 10, 2: 10})
        mine, forge, caserne = m.bat(1, "mine"), m.bat(1, "forge"), m.bat(2, "caserne")
        m.alim(mine, forge, "minerai")
        i, = m.item(forge, caserne)
        if entrepot:
            e = m.bat(2, "entrepot")
            if entrepot_occupe:
                m.occuper(e)
        m.connexion(1, 2, "coupee", gardee=gardee)
        return m.calcul(), caserne, i

    def test_items_gardes(self):
        r, caserne, i = self.chaine()
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 6)
        self.assertTrue(r["items"][i]["garde"])
        self.assertEqual(len(r["groupes"]), 2)   # les points ne se partagent plus

    def test_sans_entrepot(self):
        r, caserne, i = self.chaine(entrepot=False)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)
        self.assertEqual(r["items"][i]["raison"], "villes non reliées")

    def test_garde_finie(self):
        r, caserne, _ = self.chaine(gardee=False)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)

    def test_entrepot_occupe(self):
        r, caserne, _ = self.chaine(entrepot_occupe=True)
        self.assertEqual(r["batiments"][caserne]["points"]["UM"], 5)

    def test_entrepot_de_l_autre_ville(self):
        m = Monde({1: 10, 2: 10})
        mine, forge, caserne = m.bat(1, "mine"), m.bat(1, "forge"), m.bat(2, "caserne")
        m.bat(1, "entrepot")   # chez le producteur : rien n'est gardé chez le receveur
        m.alim(mine, forge, "minerai")
        m.item(forge, caserne)
        m.connexion(1, 2, "coupee", gardee=True)
        self.assertEqual(m.calcul()["batiments"][caserne]["points"]["UM"], 5)


if __name__ == "__main__":
    unittest.main()
