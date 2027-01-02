"""
Score RP côté base de données : lecture des scores et déclaration des bâtiments (PLAN_SCORE_RP.md), avec le système
de production (docs/PLAN_PRODUCTION.md, lot 4).

- Lecture : le score d'une ville (ses bâtiments, ses totaux) et celui d'une civilisation (villes et groupes de villes
  reliées). La liste des bâtiments et les totaux suivent la visibilité de la ville ; les productions, réceptions,
  l'inventaire, les alertes et les anomalies sont réservés aux membres de la civilisation, à ses dirigeants, aux
  modérateurs RP et aux administrateurs.
- Déclaration : les dirigeants de la civilisation (Fondateur, Admin), les modérateurs RP et les administrateurs
  ajoutent, modifient et suppriment les bâtiments, déclarent ce que produit un bâtiment à bonus (une quantité) ou un
  pâturage (une répartition), et ce que reçoit un bâtiment civil, militaire ou religieux (2 items au plus). Aucune
  validation : tout compte aussitôt. Les bâtiments ne sont pas reliés entre eux : tout passe par l'inventaire du réseau
  de villes reliées (calcul.py).
- Chaque modification est faite dans la session, recalculée, puis refusée si elle crée une anomalie (règle enfreinte,
  voir calcul.nouvelles_anomalies) ou si l'inventaire ne suffit pas (calcul.manques : une déclaration qui demande plus
  qu'il n'y a, ou une cession en cours qui ne serait plus servie) ; sinon validée et inscrite dans l'historique de la
  ville (action « batiments »). Une modification qui prive d'autres demandes d'items (forge qui produit moins, source
  supprimée) les fait passer en manque, signalé sur le site, plutôt que d'être refusée.

Commerce exploitant : une source peut être confiée à un commerce (`commerce_id`, facultatif, sans effet sur le score).
Il faut diriger à la fois la civilisation de la source et le commerce (tout est permis aux modérateurs RP et aux
administrateurs) ; les autres dirigeants du commerce sont prévenus et peuvent s'en retirer (`retirer_commerce`). La fiche du commerce liste ses sources (`sources_commerce`).

Le type d'un bâtiment ne change pas (le supprimer et en déclarer un autre), ni sa ville.

Connexions (lot 6) : route ou liaison maritime entre deux villes, déclarée par les dirigeants de l'une d'elles.
- Entre deux villes d'une même civilisation : ouverte aussitôt, elle réunit leurs points et leur inventaire.
- Entre deux civilisations : proposée, puis acceptée ou refusée par les dirigeants de l'autre (notification) ; elle
  ne réunit pas de points et sert au commerce. Un modérateur RP qui agit pour les deux côtés l'ouvre aussitôt.
- Coupée par l'un des deux côtés (`coupe_par`), seul ce côté la rouvre. Une connexion occupée (lot 8) ne se coupe ni ne
  se supprime. Coupée ou occupée, ce qui passait par elle reste en alerte quelques jours RP (plus avec un entrepôt),
  puis est suspendu (`fins_alerte`).
- Les règles (ports, phares, bateaux) sont vérifiées aux deux bouts : `_appliquer` charge aussi les
  civilisations voisines, pour qu'un port dont dépend une connexion ne puisse pas être supprimé.

Commerce : une civilisation cède à une autre, reliée par une liaison commerciale (route avec caravanier, ou liaison
maritime avec un bateau dans son port), des items de l'inventaire d'un de ses réseaux, jusqu'à une date RP qu'elle fixe
(`temporalite.fin_de_jour_rp` en donne l'instant réel).
- Les items quittent aussitôt l'inventaire du cédant (réservés avant ses propres demandes) et entrent dans celui du
  réseau de la ville d'arrivée de l'acheteur, qui s'en sert comme des siens.
- Chacune des deux civilisations peut révoquer la cession à tout moment, en expliquant pourquoi : l'autre en est
  prévenue (`revoquer_cession`). Une cession faite, révoquée ou terminée paraît dans le salon Discord « marches »
  (`_annoncer_cession`), sans le motif. Tant qu'elle court, le cédant ne peut pas supprimer ce qui la fournit.
- À son terme, la cession est close au passage suivant (`cloturer_echues`, appelée à la lecture des scores : pas de
  tâche planifiée) ; d'ici là, le calcul l'ignore déjà (`charger` ne lit que les cessions en cours). Les deux
  civilisations sont prévenues.
- Le calcul charge ensemble toutes les civilisations liées par des cessions en cours (de proche en proche), pour que
  le score de chacune tienne compte de ce qu'elle a cédé ou acheté.

Effets sur le reste du site (lot 5) — le score remplace l'ancien comptage des lits :
- population d'une ville = ses UC (arrondies à l'unité inférieure), écrite dans `villes.population` à chaque
  modification de ses bâtiments et au démarrage (`synchroniser`) : toutes les pages qui lisent la population lisent donc
  les UC ; elle ne se saisit plus nulle part ;
- religions d'une ville = celles de ses bâtiments religieux, influence = part de leurs UR (en %), écrite dans
  `villesreligions` de la même façon (les quartiers gardent leur saisie manuelle : ils n'ont pas de bâtiments) ;
- armée autorisée d'une ville = ses UM retenues (`armee_ville`, pour crud_troupes) ;
- capitale : seule une ville qui a un hôtel de ville ou une maison du conseil peut le devenir (`peut_etre_capitale`).

Un module par domaine, sans boucle d'imports ; ce paquet les expose tous (« service.score_ville »). Entre modules du
paquet, on importe directement le module voulu :
- chargement : lecture de la base pour le calcul : villes, bâtiments, connexions et cessions en cours, catalogue ;
- droits : droits et visibilité : qui lit, qui modifie une ville, un bâtiment ou une connexion ;
- commun : saisie, textes, historique et notifications partagés entre les modules ;
- effets : effets du score sur le reste du site : population, religions, armée et capitale des villes ;
- regles : application d'une modification : recalcul, refus si elle enfreint une règle ou si l'inventaire ne suffit pas ;
- echeances : cessions arrivées à leur terme : clôture, annonces, et remise à jour de toutes les civilisations ;
- lecture : score d'une ville et d'une civilisation, tel que le site l'affiche ;
- demandes : productions et réceptions des bâtiments ;
- exploitants : commerce qui exploite une source ;
- batiments : déclaration, modification, suppression et simulation des bâtiments ;
- connexions : connexions entre les villes : routes et liaisons maritimes ;
- cessions : commerce entre civilisations : cessions d'items et liaisons commerciales.
"""
from .chargement import (
    _batiments_db,
    _item_source,
    _villes,
    catalogue_joueurs,
    cessions_en_cours,
    charger,
    CONNEXIONS_ACTIVES,
    debut_interruption,
    fins_alerte,
    jours_rp_depuis,
    lire_animaux,
    rafraichir_catalogue,
)
from .droits import (
    _cotes,
    _require_batiment,
    _require_modifier,
    _require_ville,
    _ville_visible,
    peut_modifier,
    peut_voir_details,
)
from .commun import (
    _champ,
    _civilisation_courte,
    _compte_items,
    _entier,
    _noter,
    _notifier_civilisation,
    _ville_courte,
    description,
    label_batiment,
    label_item,
    lire_prix,
    NOM_MAX,
    PETITS_PAR_TETRA,
    PRIX_MAX,
    prix_texte,
)
from .effets import (
    armee_ville,
    CAPITALES,
    habitants,
    MESSAGE_CAPITALE,
    peut_etre_capitale,
    scores_villes,
    soldats,
    synchroniser,
)
from .regles import (
    _appliquer,
    _message_manque,
    _refus,
    _voisines,
)
from .echeances import (
    _annoncer_cession,
    _notifier_commerce,
    armees_publiques,
    cession_texte,
    cloturer_echues,
    STATUTS_CESSION,
    synchroniser_tout,
)
from .lecture import (
    _alertes,
    _anomalies_par_batiment,
    _batiment_infos,
    _commerces,
    _inventaire_detaille,
    _inventaire_infos,
    _manque_infos,
    _religions,
    _religions_score,
    connexions_ville,
    score_civilisation,
    score_ville,
)
from .demandes import (
    _actuels,
    _champs_demandes,
    _declarees,
    _definir,
    _demandes,
    _elaguer_choix,
    _production_texte,
    _productions_de,
    _productions_voulues,
    _receptions_de,
    _receptions_voulues,
    _remplacer,
    _textes_demandes,
    _verifier_actifs,
    definir_production,
    definir_receptions,
)
from .exploitants import (
    _changement_exploitant,
    _commerce_exploitant,
    _gere_commerce,
    _notifier_exploitant,
    retirer_commerce,
    sources_commerce,
)
from .batiments import (
    _champs,
    _exiger_disponible,
    _nom,
    ANIMAUX_MAX,
    creer_batiment,
    marche_manquant,
    modifier_batiment,
    simuler_batiment,
    supprimer_batiment,
)
from .connexions import (
    _champs_connexion,
    _changer_statut,
    _nom_connexion,
    _noter_connexion,
    _require_connexion,
    accepter_connexion,
    connexion_texte,
    couper_connexion,
    creer_connexion,
    destinations,
    distance,
    modifier_connexion,
    refuser_connexion,
    rouvrir_connexion,
    supprimer_connexion,
)
from .cessions import (
    _cession_infos,
    _cote_cession,
    _date_fin,
    _propositions_commerciales,
    _require_cession,
    _villes_partenaires,
    CESSION_MAX,
    commerce_civilisation,
    creer_cession,
    detacher_ville_du_commerce,
    liaison_commerciale,
    MOTIF_CESSION_MAX,
    revoquer_cession,
)
