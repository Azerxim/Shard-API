import datetime as dt
from sqlmodel import SQLModel, Field, Relationship

from ..core.date_rp import DateAvantAn1, DateRpSQL

################# Users ########################

class Users(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    full_name: str | None = Field(default=None)
    email: str = Field(index=True, unique=True)
    hashed_password: str = Field()
    image_url: str | None = Field(default=None)
    arrival: dt.datetime | None = Field(default=None)
    is_disabled: bool = Field(default=False)
    is_admin: bool = Field(default=False)
    # Modérateur RP : valide, refuse et clôt les guerres (les administrateurs le peuvent aussi)
    is_moderateur: bool | None = Field(default=False)
    is_visible: bool = Field(default=True)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

    platforms: list["UserPlatforms"] = Relationship(back_populates="user")

class UserPlatforms(SQLModel, table=True):
    # Compte externe lié (Discord, Microsoft…) : un par plateforme et par utilisateur, un utilisateur par compte externe
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    platform: str
    uid: str
    username: str | None = Field(default=None)
    avatar_url: str | None = Field(default=None)
    linked_at: dt.datetime | None = Field(default=None)

    user: Users = Relationship(back_populates="platforms")

class OAuthStates(SQLModel, table=True):
    # Jeton "state" d'une autorisation OAuth en cours : usage unique, courte durée
    id: int | None = Field(default=None, primary_key=True)
    state: str = Field(index=True, unique=True)
    provider: str
    mode: str  # "login" ou "link"
    user_id: int | None = Field(default=None, foreign_key="users.id")  # utilisateur qui lie son compte
    expires_at: dt.datetime

class ActiveSession(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    access_token: str = Field(index=True, unique=True)
    expiry_time: dt.datetime = Field()


############### Bibliothèque ####################

class Journaux(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    author: str
    title: str
    description: str | None = Field(default=None)
    
    cover_url: str | None = Field(default=None)
    cover_icon: str | None = Field(default=None)
    cover_color: str | None = Field(default=None)

    link: str | None = Field(default=None)
    uid: str | None = Field(default=None)

    published_date: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

    is_public: bool | None = Field(default=None)

    # Catégorie (services/salons_journaux.CATEGORIES) ; salon_cree : salon Discord créé par le site (True) ou lié (False)
    categorie: str | None = Field(default=None)
    salon_cree: bool | None = Field(default=None)
    # public, reserve (membres des civilisations et religions liées) ou prive ; tenu d'accord avec is_public
    # (services/acces_ecrits.py)
    visibilite: str | None = Field(default=None)

class Livres(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    author: str
    title: str
    description: str | None = Field(default=None)
    
    cover_url: str | None = Field(default=None)
    cover_icon: str | None = Field(default=None)
    cover_color: str | None = Field(default=None)
    pages: int | None = Field(default=None)
    language: str | None = Field(default=None)

    link: str | None = Field(default=None)
    # Catégorie (services/categories_livres.CATEGORIES) ; « officiel » réservée aux administrateurs du site
    categorie: str | None = Field(default=None)
    # Civilisations, religions, commerces, alliances, personnages : table livresliens (ancienne colonne civilisation_id
    # reprise par database.migrate_livres_civilisation_to_liens)

    # Date RP de parution : dans l'avenir, le livre n'est lisible que de ceux qui le gèrent (services/acces_ecrits.py)
    published_date: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

    is_public: bool | None = Field(default=None)
    # public, reserve (membres des civilisations et religions liées) ou prive ; tenu d'accord avec is_public
    visibilite: str | None = Field(default=None)
    # Lecture proposée par défaut : continu (tout le livre sur sa fiche) ou chapitres (un chapitre par page)
    mode_lecture: str | None = Field(default=None)

class LivresContenus(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    livre_id: int | None = Field(default=None, foreign_key="livres.id")
    chapitre: str | None = Field(default=None)
    sous_chapitre: str | None = Field(default=None)
    ordre: int = Field(default=0)
    indent: int | None = Field(default=None)
    content: str | None = Field(default=None)
    page_number: int | None = Field(default=None)

class LivresLiens(SQLModel, table=True):
    # Livre lié à une civilisation, une religion, un commerce, une alliance, une guerre ou un personnage (voir services/crud_livres.py).
    # Un lien vers une civilisation donne aussi à ses dirigeants le droit de modifier le livre.
    id: int | None = Field(default=None, primary_key=True)
    livre_id: int = Field(foreign_key="livres.id", index=True)
    entity_type: str                     # civilisation, religion, commerce, alliance, guerre ou personnage
    entity_id: int = Field(index=True)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class JournauxLiens(SQLModel, table=True):
    # Journal lié à une civilisation, une religion, un commerce, une alliance, une guerre ou un personnage (voir services/crud_livres.py).
    # Contrairement aux livres, aucun lien ne donne de droits : le journal reste à son auteur (salon Discord).
    id: int | None = Field(default=None, primary_key=True)
    journal_id: int = Field(foreign_key="journaux.id", index=True)
    entity_type: str                     # civilisation, religion, commerce, alliance, guerre ou personnage
    entity_id: int = Field(index=True)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class EcritsCoauteurs(SQLModel, table=True):
    # Co-auteur d'un livre ou d'un journal (voir services/coauteurs.py) : il modifie l'écrit comme son auteur, mais ne
    # le supprime pas et ne gère pas les autres co-auteurs.
    id: int | None = Field(default=None, primary_key=True)
    support: str = Field(index=True)      # livre ou journal
    ecrit_id: int = Field(index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    added_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class Recueils(SQLModel, table=True):
    # Sélection d'écrits composée par un joueur, ou par les modérateurs RP (officiel) : services/recueils.py
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    title: str
    description: str | None = Field(default=None)
    icon: str | None = Field(default=None)
    color: str | None = Field(default=None)
    is_public: bool = Field(default=True)
    officiel: bool = Field(default=False)
    annonce_at: dt.datetime | None = Field(default=None)     # dernière notification aux abonnés
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class RecueilsEcrits(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    recueil_id: int = Field(foreign_key="recueils.id", index=True)
    support: str                                             # livre, journal ou message
    ecrit_id: int = Field(index=True)                        # livre ou journal (celui du message)
    message_id: str | None = Field(default=None)             # message : identifiant Discord, puis ce qui en est gardé
    message_auteur: str | None = Field(default=None)
    message_texte: str | None = Field(default=None)
    message_date: str | None = Field(default=None)
    note: str | None = Field(default=None)
    ordre: int = Field(default=0)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class JournauxSuivis(SQLModel, table=True):
    # Dernier message Discord annoncé aux abonnés d'un journal (services/suivi_journaux.py)
    journal_id: int = Field(primary_key=True)
    message_id: str

############### Civilisations ####################

class CivilisationMembers(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    role: str | None = Field(default=None)
    joined_at: dt.datetime = Field(default_factory=dt.datetime.now)

class CivilisationDemandes(SQLModel, table=True):
    # Demande d'un joueur pour devenir membre d'une civilisation, acceptée ou refusée par son Fondateur ou ses Admins
    # (voir services/crud_adhesions.py)
    id: int | None = Field(default=None, primary_key=True)
    civilisation_id: int = Field(foreign_key="civilisations.id", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    message: str | None = Field(default=None)
    status: str = Field(default="en_attente")  # en_attente, acceptee, refusee, annulee
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    answered_at: dt.datetime | None = Field(default=None)
    answered_by: int | None = Field(default=None, foreign_key="users.id")

class Gouvernements(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    title: str
    type: str | None = Field(default=None)
    description: str | None = Field(default=None)
    devise: str | None = Field(default=None)
    hymne: str | None = Field(default=None)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class Civilisations(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    # Description longue en Markdown, affichée sous la carte de la fiche (services/crud_descriptions.py)
    description_longue: str | None = Field(default=None)
    date_founded: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    gouvernement_id: int | None = Field(default=None, foreign_key="gouvernements.id")
    # Couleur de la civilisation : en-tête de sa fiche, et couleur par défaut de ses frontières sur la carte
    # (marqueurs, villes, quartiers sans couleur propre) ; icône FontAwesome de son blason ("fa-solid fa-chess-rook")
    color: str | None = Field(default=None)
    icon: str | None = Field(default=None)

    is_public: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)

    # Inactivité, décidée par un modérateur RP ou un administrateur (crud.set_civilisation_inactive) : la civilisation,
    # ses villes et ses quartiers deviennent privés ; is_public_avant_inactivite garde leur réglage, rétabli au retour
    is_inactive: bool | None = Field(default=False)
    inactive_at: dt.datetime | None = Field(default=None)
    inactive_by: int | None = Field(default=None, foreign_key="users.id")
    is_public_avant_inactivite: bool | None = Field(default=None)

    is_civilisation_dirigeante: bool | None = Field(default=True)
    dirigeante_civilisation_id: int | None = Field(default=0)

class Villes(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    # Description en Markdown, modifiée sur la fiche (ShardUI-2, éditeur Markdown)
    description: str | None = Field(default=None)
    # Introduction : quelques phrases en texte brut, saisies dans la modale de la ville et affichées dans les popups de
    # la carte (Shard-Maps) à la place de la description
    introduction: str | None = Field(default=None)

    population: int | None = Field(default=None)
    founded_date: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    x: int | None = Field(default=None)
    z: int | None = Field(default=None)

    is_public: bool | None = Field(default=None)
    is_capital: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)
    # Visibilité choisie, mise de côté pendant l'inactivité de la civilisation (la ville est alors privée)
    is_public_avant_inactivite: bool | None = Field(default=None)
    
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")

class Quartiers(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)

    population: int | None = Field(default=None)
    founded_date: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)

    x: int | None = Field(default=None)
    z: int | None = Field(default=None)

    is_public: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)
    # Visibilité choisie, mise de côté pendant l'inactivité de la civilisation (le quartier est alors privé)
    is_public_avant_inactivite: bool | None = Field(default=None)
    
    ville_id: int | None = Field(default=None, foreign_key="villes.id")


############### Commerces ####################
class Commerces(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    # Description longue en Markdown, affichée sous la carte de la fiche (services/crud_descriptions.py)
    description_longue: str | None = Field(default=None)
    date_founded: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)

    is_public: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)

    # Comme les civilisations : un commerce dirigeant (défaut) ou dirigé par dirigeant_commerce_id
    is_commerce_dirigeant: bool | None = Field(default=True)
    dirigeant_commerce_id: int | None = Field(default=0)

class CommerceMembers(SQLModel, table=True):
    # Comme les religions : rôles "Fondateur" (un seul, changé par transfert), "Admin" ou "Membre"
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    commerce_id: int | None = Field(default=None, foreign_key="commerces.id")
    role: str | None = Field(default=None)
    joined_at: dt.datetime = Field(default_factory=dt.datetime.now)

class CommerceMagasins(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    commerce_id: int | None = Field(default=None, foreign_key="commerces.id")
    title: str
    description: str | None = Field(default=None)

    founded_date: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)

    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    x: int | None = Field(default=None)
    z: int | None = Field(default=None)

    is_siege: bool | None = Field(default=None)
    is_public: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)
    
    ville_id: int | None = Field(default=None, foreign_key="villes.id")

class MagasinArticles(SQLModel, table=True):
    # Article du catalogue d'un magasin, vendu par lot en petits tetras (voir services/crud_catalogue.py)
    id: int | None = Field(default=None, primary_key=True)
    magasin_id: int | None = Field(default=None, foreign_key="commercemagasins.id", index=True)
    title: str
    categorie: str = Field(default="divers")
    description: str | None = Field(default=None)
    prix_petits: int = Field(default=0)   # en petits tetras (1 tetra = 8 petits), pour le lot entier (0 : offert)
    quantite: int = Field(default=1)      # taille du lot : « 16 pains pour 1 tetra »
    en_stock: bool = Field(default=True)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)


############### Religions ####################

class Religions(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    # Description longue en Markdown, affichée sous la carte de la fiche (services/crud_descriptions.py)
    description_longue: str | None = Field(default=None)
    date_founded: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    color: str | None = Field(default=None)
    icon: str | None = Field(default=None)

    is_public: bool | None = Field(default=None)
    created_at: dt.datetime | None = Field(default=None)

class ReligionMembers(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    religion_id: int | None = Field(default=None, foreign_key="religions.id")
    role: str | None = Field(default=None)
    joined_at: dt.datetime = Field(default_factory=dt.datetime.now)

class VillesReligions(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    ville_id: int | None = Field(default=None, foreign_key="villes.id")
    religion_id: int | None = Field(default=None, foreign_key="religions.id")
    influence: float | None = Field(default=None)

class QuartiersReligions(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    quartier_id: int | None = Field(default=None, foreign_key="quartiers.id")
    religion_id: int | None = Field(default=None, foreign_key="religions.id")
    influence: float | None = Field(default=None)

############### Alliances ####################

class Alliances(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    # Description longue en Markdown, affichée sous la carte de la fiche (services/crud_descriptions.py)
    description_longue: str | None = Field(default=None)
    type: str = Field(default="Militaire")  # "Militaire" ou "Diplomatique"
    color: str | None = Field(default=None)
    icon: str | None = Field(default=None)
    flag_url: str | None = Field(default=None)
    date_founded: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    is_public: bool | None = Field(default=True)
    created_at: dt.datetime | None = Field(default=None)

class AllianceMembres(SQLModel, table=True):
    # Les membres d'une alliance sont des civilisations : "Chef de file" (un seul), "Membre" ou "Observateur"
    id: int | None = Field(default=None, primary_key=True)
    alliance_id: int | None = Field(default=None, foreign_key="alliances.id")
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    role: str = Field(default="Membre")
    joined_at: dt.datetime = Field(default_factory=dt.datetime.now)

class AllianceInvitations(SQLModel, table=True):
    # direction "invitation" : l'alliance invite une civilisation ; "demande" : la civilisation demande à entrer
    id: int | None = Field(default=None, primary_key=True)
    alliance_id: int | None = Field(default=None, foreign_key="alliances.id")
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    direction: str = Field(default="invitation")
    status: str = Field(default="en_attente")  # en_attente, acceptee, refusee, annulee
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    answered_at: dt.datetime | None = Field(default=None)

############### Guerres ####################

class Guerres(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    type: str = Field(default="Militaire")  # "Militaire" (entre civilisations) ou "Religion" (entre religions)
    casus_belli: str | None = Field(default=None)
    description: str | None = Field(default=None)
    status: str = Field(default="en_attente")  # en_attente, en_cours, terminee, refusee
    issue: str | None = Field(default=None)
    moderation_note: str | None = Field(default=None)
    date_debut: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # Dates RP
    date_fin: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    date_declaration: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # Date RP de la déclaration (declared_at : instant réel)
    declared_by: int | None = Field(default=None, foreign_key="users.id")
    declared_at: dt.datetime = Field(default_factory=dt.datetime.now)
    moderator_id: int | None = Field(default=None, foreign_key="users.id")
    validated_at: dt.datetime | None = Field(default=None)
    ended_at: dt.datetime | None = Field(default=None)

class GuerreBelligerants(SQLModel, table=True):
    # Une civilisation ou une religion dans un camp ; "appele" tant qu'elle n'a pas accepté l'appel aux armes
    id: int | None = Field(default=None, primary_key=True)
    guerre_id: int | None = Field(default=None, foreign_key="guerres.id")
    camp: str = Field(default="attaquant")  # attaquant ou defenseur
    entity_type: str = Field(default="civilisation")  # civilisation ou religion
    entity_id: int
    entity_title: str | None = Field(default=None)  # nom conservé quand l'entité est supprimée (archives)
    is_leader: bool | None = Field(default=False)
    status: str = Field(default="engage")  # engage ou appele
    alliance_id: int | None = Field(default=None, foreign_key="alliances.id")
    joined_at: dt.datetime = Field(default_factory=dt.datetime.now)

class GuerreEvenements(SQLModel, table=True):
    # Chronologie : étapes inscrites automatiquement (declaration, validation, refus, ralliement, retrait, fin)
    # et faits racontés par les chefs de camp ou les modérateurs RP (bataille, siege, traite, autre)
    id: int | None = Field(default=None, primary_key=True)
    guerre_id: int | None = Field(default=None, foreign_key="guerres.id")
    type: str = Field(default="autre")
    title: str
    description: str | None = Field(default=None)
    camp: str | None = Field(default=None)  # attaquant, defenseur, ou aucun (les deux camps)
    date_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    is_auto: bool | None = Field(default=False)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class GuerreTroupes(SQLModel, table=True):
    # Troupe levée dans une ville par une civilisation engagée (voir services/crud_troupes.py). Mobilisée, elle est
    # toujours sur un champ de bataille (zone de conflit de la guerre) ou en mouvement (vers une zone, ou sans destination)
    id: int | None = Field(default=None, primary_key=True)
    guerre_id: int = Field(foreign_key="guerres.id", index=True)
    camp: str  # attaquant ou defenseur
    civilisation_id: int  # civilisation qui l'a levée (pas de clé étrangère : la troupe reste archivée si elle disparaît)
    civilisation_title: str | None = Field(default=None)
    ville_id: int | None = Field(default=None, foreign_key="villes.id", index=True)  # vidée si la ville disparaît
    ville_title: str | None = Field(default=None)
    title: str
    effectif: int  # soldats ; un par habitant de la ville au plus, toutes guerres en cours confondues
    position: str = Field(default="en_mouvement")  # champ_de_bataille ou en_mouvement
    zone_id: int | None = Field(default=None, foreign_key="cartographie.id")  # champ de bataille, ou destination du mouvement
    status: str = Field(default="mobilisee")  # mobilisee ou demobilisee
    # Compagnie de mercenaires engagée : civilisation_id reste sa civilisation, qui n'entre pas dans un camp ; l'employeur
    # est le belligérant qui la commande. Sans employeur (troupe levée par la civilisation elle-même), c'est civilisation_id
    mercenaire_id: int | None = Field(default=None, foreign_key="mercenaires.id", index=True)
    employeur_type: str | None = Field(default=None)  # civilisation ou religion
    employeur_id: int | None = Field(default=None)
    employeur_title: str | None = Field(default=None)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)
    demobilisee_at: dt.datetime | None = Field(default=None)

class Mercenaires(SQLModel, table=True):
    # Compagnie de mercenaires déclarée par une civilisation, en dehors de toute guerre (voir services/crud_troupes.py) :
    # ses soldats sont réservés dans sa ville, et un belligérant peut l'engager sans que la civilisation entre dans un camp
    id: int | None = Field(default=None, primary_key=True)
    civilisation_id: int = Field(foreign_key="civilisations.id", index=True)
    ville_id: int | None = Field(default=None, foreign_key="villes.id", index=True)
    ville_title: str | None = Field(default=None)
    title: str
    description: str | None = Field(default=None)
    tarif: str | None = Field(default=None)  # texte libre : « 40 tetras par bataille »
    effectif: int
    status: str = Field(default="disponible")  # disponible, sous_contrat ou dissoute
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Personnages ####################

class PersonnageEspeces(SQLModel, table=True):
    # Référentiel géré par les administrateurs et modérateurs RP (valeurs de départ reprises de s2)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)

class PersonnageClasses(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)

class ActionsSecretes(SQLModel, table=True):
    # Action RP scellée à l'heure réelle du serveur, révélée plus tard (voir services/crud_actions.py)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    content: str
    entity_type: str  # personnage, civilisation ou religion : au nom de qui l'action est déposée
    entity_id: int
    entity_title: str | None = Field(default=None)  # nom conservé si l'entité est supprimée
    guerre_id: int | None = Field(default=None, foreign_key="guerres.id")
    sel: str  # aléa publié à la révélation : sans lui, l'empreinte ne permet pas de deviner le contenu
    empreinte: str  # SHA-256 de « sel, titre, contenu », publiée dès le dépôt
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    reveal_at: dt.datetime | None = Field(default=None)  # révélation automatique
    revealed_at: dt.datetime | None = Field(default=None)
    revealed_by: int | None = Field(default=None, foreign_key="users.id")
    reveal_mode: str | None = Field(default=None)  # auteur, moderateur ou date
    reveal_motif: str | None = Field(default=None)  # obligatoire quand un modérateur révèle
    # Piège mortel (Codex) : déclaré au dépôt, il ne tue que si un modérateur RP le valide après la révélation
    piege: bool | None = Field(default=False)
    piege_verdict: str | None = Field(default=None)  # mortel ou blessure ; vide tant qu'aucun modérateur n'a tranché
    piege_moderateur_id: int | None = Field(default=None, foreign_key="users.id")
    piege_note: str | None = Field(default=None)
    piege_decision_at: dt.datetime | None = Field(default=None)
    # Pacte secret : l'auteur (entity_*) le propose à une seconde partie (partie_*), civilisation, alliance ou commerce.
    # Il n'entre au registre qu'une fois signé par celle-ci ; son texte est figé dès la proposition (voir crud_actions).
    partie_type: str | None = Field(default=None)  # vide : action ordinaire
    partie_id: int | None = Field(default=None)
    partie_title: str | None = Field(default=None)  # nom conservé si l'entité est supprimée
    pacte_statut: str | None = Field(default=None)  # en_attente, signe, refuse ou annule
    pacte_reponse_at: dt.datetime | None = Field(default=None)  # signature, refus ou retrait
    pacte_reponse_by: int | None = Field(default=None, foreign_key="users.id")
    pacte_motif: str | None = Field(default=None)  # motif facultatif d'un refus

class ActionSecreteLectures(SQLModel, table=True):
    # Lecture d'une action scellée par un administrateur ou un modérateur RP (lecture tracée)
    id: int | None = Field(default=None, primary_key=True)
    action_id: int | None = Field(default=None, foreign_key="actionssecretes.id")
    user_id: int | None = Field(default=None, foreign_key="users.id")
    role: str  # administrateur ou modérateur RP
    read_at: dt.datetime = Field(default_factory=dt.datetime.now)

class Notifications(SQLModel, table=True):
    # Notification d'un joueur sur le site (cloche de la barre), écrite au moment des faits : voir crud_notifications
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    type: str  # appel, invitation, lien, lecture, revelation, decision, moderation, evenement, mercenaires, guerre
    title: str
    text: str | None = Field(default=None)
    link: str | None = Field(default=None)  # chemin du site, ex. /guerre/3
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    read_at: dt.datetime | None = Field(default=None)

class Personnages(SQLModel, table=True):
    # Personnage RP d'un joueur : autant qu'il le souhaite, sans validation
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    name: str
    description: str | None = Field(default=None)
    # Description longue en Markdown, affichée sous la carte de la fiche (services/crud_descriptions.py)
    description_longue: str | None = Field(default=None)
    image_url: str | None = Field(default=None)
    image_fichier: str | None = Field(default=None)  # portrait envoyé (./uploads/personnages), prioritaire sur image_url
    status: str = Field(default="vivant")  # vivant, mort ou disparu
    espece_id: int | None = Field(default=None, foreign_key="personnageespeces.id")
    classe_id: int | None = Field(default=None, foreign_key="personnageclasses.id")
    grade: str | None = Field(default=None)  # rang ou titre libre (« Capitaine de la garde »)
    # Skin : aucun, celui du compte Minecraft lié du joueur (UUID copié), un lien vers un fichier de skin ou un fichier envoyé
    skin_source: str | None = Field(default="aucun")
    skin_url: str | None = Field(default=None)
    skin_fichier: str | None = Field(default=None)   # skin envoyé (PNG 64 × 64 ou 64 × 32, ./uploads/personnages)
    minecraft_uuid: str | None = Field(default=None)
    date_naissance: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # Dates RP
    date_deces: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)
    # Résidence : civilisation, puis ville et quartier de cette civilisation
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    ville_id: int | None = Field(default=None, foreign_key="villes.id")
    quartier_id: int | None = Field(default=None, foreign_key="quartiers.id")
    maison_id: int | None = Field(default=None, foreign_key="maisons.id")  # maison noble (voir services/crud_lignees.py)
    religion_id: int | None = Field(default=None, foreign_key="religions.id")  # foi : vote aux élections de sa religion
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime | None = Field(default=None)

class Maisons(SQLModel, table=True):
    # Maison noble : une famille de personnages, son chef, sa devise et son blason (voir services/crud_lignees.py)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    devise: str | None = Field(default=None)
    # Introduction de la fiche
    description: str | None = Field(default=None)
    # Description longue (Markdown), modifiée sur la fiche (crud_descriptions)
    description_longue: str | None = Field(default=None)
    couleur: str | None = Field(default=None)   # couleur du blason (#rrggbb)
    icon: str | None = Field(default=None)      # meuble du blason (icône FontAwesome)
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")
    # Personnage à la tête de la maison (pas de clé étrangère : personnages.maison_id référence déjà cette table)
    chef_id: int | None = Field(default=None)
    date_fondation: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class PersonnageLiens(SQLModel, table=True):
    # Lien de parenté : parent (source est parent de cible), conjoint (dans les deux sens), heritier (cible hérite de
    # source, au rang indiqué). Un lien vers le personnage d'un autre joueur attend son accord.
    id: int | None = Field(default=None, primary_key=True)
    type: str
    source_id: int = Field(foreign_key="personnages.id", index=True)
    cible_id: int = Field(foreign_key="personnages.id", index=True)
    rang: int | None = Field(default=None)      # héritier : 1 = premier dans l'ordre de succession
    date_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # mariage, désignation… (la naissance est celle de l'enfant)
    status: str = Field(default="accepte")      # en_attente ou accepte
    en_attente_de: int | None = Field(default=None, foreign_key="personnages.id")  # personnage dont le joueur doit accepter
    demande_par: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class PersonnageMessages(SQLModel, table=True):
    # Message Discord d'un journal, ou d'un salon du serveur lu par la bibliothèque, attribué à un personnage (un
    # personnage par message), par l'auteur Discord du message
    id: int | None = Field(default=None, primary_key=True)
    personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    journal_id: int | None = Field(default=None, foreign_key="journaux.id")
    # Message d'un salon (services/salons_lecture.SALONS) : sa clé, le salon ou le fil du forum où il est, le nom du fil
    salon: str | None = Field(default=None)
    channel_id: str | None = Field(default=None, index=True)
    channel_title: str | None = Field(default=None)
    message_id: str = Field(index=True)
    author_uid: str
    excerpt: str | None = Field(default=None)
    message_timestamp: dt.datetime | None = Field(default=None)
    linked_by: int | None = Field(default=None, foreign_key="users.id")
    linked_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Cartographie ####################

class Dimensions(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str 
    link: str | None = Field(default=None)
    description: str | None = Field(default=None)

class Cartographie(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    text: str | None = Field(default=None)
    color: str | None = Field(default=None)
    type: str | None = Field(default=None)      # e.g., "civilisation", "ville", "quartier"
    type_id: int | None = Field(default=None)   # ID of the associated entity
    
    dimension_id: int = Field(foreign_key="dimensions.id")
    shape_type: str | None = Field(default=None)  # e.g., "point", "line", "polygon"
    coordinates: str | None = Field(default=None)  # Stored as JSON string
    # Textes (shape_type "Text") : taille en pixels (vide : 13) et fond sombre (vide : avec fond, rendu d'origine)
    text_size: int | None = Field(default=None)
    text_background: bool | None = Field(default=None)
    # Zoom de la carte où le texte a sa taille (vide : 0, un bloc par pixel) : plus loin, il rétrécit avec la carte
    text_zoom: int | None = Field(default=None)
    # Texte figé : collé à la carte, il grossit aussi en zoomant au-delà de text_zoom ; vide : il garde sa taille plus près
    text_fixed: bool | None = Field(default=None)


class TracesPeriodes(SQLModel, table=True):
    # État d'une frontière (civilisation, ville, quartier) entre deux dates RP, pour les frontières au fil du temps
    # (services/frontieres.py). Pas de clé étrangère : le passé d'un tracé effacé reste
    id: int | None = Field(default=None, primary_key=True)
    cartographie_id: int = Field(index=True)
    type: str
    type_id: int = Field(index=True)
    debut: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP ; vide : depuis la fondation
    fin: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP ; vide : tracé en cours, sa forme est dans cartographie
    dimension_id: int | None = Field(default=None)     # la suite n'est remplie que pour un état passé
    shape_type: str | None = Field(default=None)
    coordinates: str | None = Field(default=None)
    color: str | None = Field(default=None)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)


class VillesRattachements(SQLModel, table=True):
    # Civilisation qu'une ville a quittée pour une autre (services/frontieres.py) ; titre et couleur gardés si elle disparaît
    id: int | None = Field(default=None, primary_key=True)
    ville_id: int = Field(index=True)
    civilisation_id: int
    civilisation_title: str | None = Field(default=None)
    civilisation_color: str | None = Field(default=None)
    fin: dt.date | DateAvantAn1 = Field(sa_type=DateRpSQL)  # date RP du départ
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)


class MarcheJours(SQLModel, table=True):
    # Jours d'ouverture d'une zone commerciale (cartographie de type "commerciale"), voir services/crud_marches.py
    id: int | None = Field(default=None, primary_key=True)
    cartographie_id: int = Field(foreign_key="cartographie.id", index=True, unique=True)
    jours: str = Field(default="")             # jours de la semaine réelle, 0 = lundi … 6 = dimanche : "2,5"
    horaires: str | None = Field(default=None) # texte libre : « de 20 h à 23 h »
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class Foires(SQLModel, table=True):
    # Foire annoncée par une ville, datée en jours réels (voir services/crud_marches.py)
    id: int | None = Field(default=None, primary_key=True)
    ville_id: int = Field(foreign_key="villes.id", index=True)
    title: str
    description: str | None = Field(default=None)
    date_debut: dt.date
    date_fin: dt.date
    horaires: str | None = Field(default=None)
    zone_id: int | None = Field(default=None, foreign_key="cartographie.id")  # zone commerciale qui l'accueille
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    x: int | None = Field(default=None)
    z: int | None = Field(default=None)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Calendrier et chroniques ####################

class Evenements(SQLModel, table=True):
    # Événement RP daté en heure réelle, avec inscriptions et événement Discord synchronisé (voir services/crud_calendrier.py)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    type: str = Field(default="autre")             # clé de crud_calendrier.TYPES
    date_debut: dt.datetime = Field(index=True)
    date_fin: dt.datetime | None = Field(default=None)
    lieu: str | None = Field(default=None)         # texte libre : « place du marché », « plaine de Narva »
    ville_id: int | None = Field(default=None, foreign_key="villes.id")
    # Au nom de qui : le joueur lui-même (joueur), ou une civilisation, une religion, un commerce, une alliance qu'il dirige
    organisateur_type: str = Field(default="joueur")
    organisateur_id: int | None = Field(default=None)
    organisateur_title: str | None = Field(default=None)  # nom conservé si l'entité est supprimée
    guerre_id: int | None = Field(default=None, foreign_key="guerres.id")  # bataille d'une guerre en cours
    places: int | None = Field(default=None)       # nombre maximal d'inscrits ; sans limite si vide
    status: str = Field(default="prevu")           # prevu ou annule
    motif_annulation: str | None = Field(default=None)
    discord_event_id: str | None = Field(default=None)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class EvenementInscriptions(SQLModel, table=True):
    # Un joueur inscrit à un événement, éventuellement sous les traits d'un de ses personnages
    id: int | None = Field(default=None, primary_key=True)
    evenement_id: int = Field(foreign_key="evenements.id", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ChroniquesFaits(SQLModel, table=True):
    # Fait marquant inscrit à la main par un modérateur RP dans les chroniques (le reste est déduit des données)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    date: dt.date                                  # jour réel de l'inscription (départage deux faits de même date RP)
    date_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date dans le monde, qui place le fait dans la frise
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ChroniquesCitations(SQLModel, table=True):
    # Passage d'un livre (chapitre) ou message d'un journal cité par un fait marquant des chroniques
    # (services/citations_chroniques.py)
    id: int | None = Field(default=None, primary_key=True)
    fait_id: int = Field(foreign_key="chroniquesfaits.id", index=True)
    support: str                                   # livre ou journal
    ecrit_id: int = Field(index=True)
    contenu_id: int | None = Field(default=None)   # chapitre cité (livre)
    message_id: str | None = Field(default=None)   # message cité (journal, identifiant Discord)
    extrait: str | None = Field(default=None)      # passage recopié
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Fermes ####################

class Fermes(SQLModel, table=True):
    # Ferme déclarée par un joueur et validée par un modérateur RP (voir services/crud_fermes.py)
    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    title: str
    type: str = Field(default="autre")         # clé de crud_fermes.TYPES
    production: str | None = Field(default=None)       # ce qu'elle produit, à quel rythme
    justification: str                                 # justification RP : qui l'exploite, pourquoi
    habillage: str | None = Field(default=None)        # bâtiment qui l'habille (moulin, étable…)
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    x: int | None = Field(default=None)
    y: int | None = Field(default=None)
    z: int | None = Field(default=None)
    ville_id: int | None = Field(default=None, foreign_key="villes.id")
    photo: str | None = Field(default=None)            # nom du fichier dans ./uploads/fermes
    status: str = Field(default="en_attente")          # en_attente, validee, a_corriger
    moderateur_id: int | None = Field(default=None, foreign_key="users.id")
    decision_note: str | None = Field(default=None)
    decision_at: dt.datetime | None = Field(default=None)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Statistiques du monde ####################

class MondeReleves(SQLModel, table=True):
    """Lecture de la sauvegarde du monde par le générateur de cartes : un relevé par exécution."""
    id: int | None = Field(default=None, primary_key=True)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now, index=True)
    releve_at: dt.datetime | None = Field(default=None)   # date de la sauvegarde lue (côté générateur)
    source: str | None = Field(default=None)              # "map-generator", "manuel"…
    world_name: str | None = Field(default=None)
    world_version: str | None = Field(default=None)       # version de Minecraft (level.dat)
    data_version: int | None = Field(default=None)
    duration_seconds: float | None = Field(default=None)  # durée de la lecture
    taille_octets: int | None = Field(default=None)       # taille des régions lues

    chunks: int | None = Field(default=None)              # chunks générés
    chunks_actifs: int | None = Field(default=None)       # chunks où des joueurs ont passé du temps
    heures_presence: float | None = Field(default=None)   # InhabitedTime cumulé, en heures
    lits: int | None = Field(default=None)
    lits_actifs: int | None = Field(default=None)         # lits dans un chunk où des joueurs ont passé du temps
    villageois: int | None = Field(default=None)
    entites: int | None = Field(default=None)
    population: int | None = Field(default=None)          # somme des populations mesurées des villes
    chunks_illisibles: int | None = Field(default=None)   # chunks corrompus ou compressés autrement, ignorés
    joueurs: int | None = Field(default=None)
    joueurs_actifs: int | None = Field(default=None)
    heures_jeu: float | None = Field(default=None)        # temps de jeu cumulé des joueurs

    # Réglages utilisés pour le calcul, conservés pour comparer deux relevés
    # seuil_heures_lit : présence minimale d'un chunk pour compter ses lits (relevés anciens ; aucun seuil depuis)
    seuil_heures_lit: float | None = Field(default=None)
    seuil_jours_actif: int | None = Field(default=None)
    seuil_heures_actif: float | None = Field(default=None)
    taille_tuile: int | None = Field(default=None)        # côté des zones, en blocs

class MondeDimensionsStats(SQLModel, table=True):
    """Totaux d'un relevé pour une dimension (overworld, nether, end, dimensions de mods)."""
    id: int | None = Field(default=None, primary_key=True)
    releve_id: int = Field(foreign_key="mondereleves.id", index=True)
    source: str | None = Field(default=None)              # dossier du monde : "", "DIM-1", "dimensions/ns/nom"
    title: str | None = Field(default=None)
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")

    chunks: int | None = Field(default=None)
    chunks_actifs: int | None = Field(default=None)
    heures_presence: float | None = Field(default=None)
    lits: int | None = Field(default=None)
    lits_actifs: int | None = Field(default=None)
    villageois: int | None = Field(default=None)
    entites: int | None = Field(default=None)
    regions: int | None = Field(default=None)             # fichiers region/*.mca lus
    chunks_illisibles: int | None = Field(default=None)
    taille_octets: int | None = Field(default=None)

class MondeLieux(SQLModel, table=True):
    """Mesures rapportées à une ville, un quartier ou une civilisation du site."""
    id: int | None = Field(default=None, primary_key=True)
    releve_id: int = Field(foreign_key="mondereleves.id", index=True)
    entity_type: str = Field(index=True)                  # civilisation, ville, quartier
    entity_id: int = Field(index=True)
    title: str | None = Field(default=None)               # nom au moment du relevé
    source: str | None = Field(default=None)
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    methode: str | None = Field(default=None)             # "frontieres" (polygone) ou "rayon"
    rayon: int | None = Field(default=None)               # blocs, quand aucune frontière n'est tracée
    x: int | None = Field(default=None)
    z: int | None = Field(default=None)

    population: int | None = Field(default=None)          # population mesurée : lits des chunks touchant le lieu
    # Population affichée sur le site avant ce relevé : les villes et quartiers reprennent ensuite la mesure
    population_declaree: int | None = Field(default=None)
    chunks: int | None = Field(default=None)
    chunks_actifs: int | None = Field(default=None)
    heures_presence: float | None = Field(default=None)
    lits: int | None = Field(default=None)
    lits_actifs: int | None = Field(default=None)
    villageois: int | None = Field(default=None)
    joueurs_presents: int | None = Field(default=None)    # dernière position dans le lieu
    joueurs_residents: int | None = Field(default=None)   # point de réapparition (lit) dans le lieu
    joueurs_residents_actifs: int | None = Field(default=None)
    superficie: int | None = Field(default=None)          # blocs², d'après les frontières ou le rayon
    personnages: int | None = Field(default=None)         # personnages RP domiciliés

class MondeZones(SQLModel, table=True):
    """Zones les plus fréquentées du monde, découpées en tuiles régulières."""
    id: int | None = Field(default=None, primary_key=True)
    releve_id: int = Field(foreign_key="mondereleves.id", index=True)
    rang: int | None = Field(default=None)
    source: str | None = Field(default=None)
    dimension_id: int | None = Field(default=None, foreign_key="dimensions.id")
    x: int | None = Field(default=None)                   # coin de la tuile, en blocs
    z: int | None = Field(default=None)
    taille: int | None = Field(default=None)

    heures_presence: float | None = Field(default=None)
    chunks: int | None = Field(default=None)
    lits: int | None = Field(default=None)
    lits_actifs: int | None = Field(default=None)
    villageois: int | None = Field(default=None)
    joueurs: int | None = Field(default=None)
    # Lieu du site le plus proche, pour repérer les zones fréquentées qui ne sont rattachées à rien
    lieu_type: str | None = Field(default=None)
    lieu_id: int | None = Field(default=None)
    lieu_title: str | None = Field(default=None)
    lieu_distance: int | None = Field(default=None)       # blocs (0 = dans les frontières)

class MondeJoueurs(SQLModel, table=True):
    """Un joueur du monde : temps de jeu, dernière position, point de réapparition."""
    id: int | None = Field(default=None, primary_key=True)
    releve_id: int = Field(foreign_key="mondereleves.id", index=True)
    uuid: str = Field(index=True)
    pseudo: str | None = Field(default=None)
    avatar_url: str | None = Field(default=None)  # tête du joueur, renvoyée par playerdb.co
    user_id: int | None = Field(default=None, foreign_key="users.id")  # compte du site au pseudo Minecraft lié

    heures_jeu: float | None = Field(default=None)
    sessions: int | None = Field(default=None)            # nombre de parties quittées
    morts: int | None = Field(default=None)
    joueurs_tues: int | None = Field(default=None)
    monstres_tues: int | None = Field(default=None)
    blocs_mines: int | None = Field(default=None)
    distance_km: float | None = Field(default=None)
    nuits_dormies: int | None = Field(default=None)
    echanges_villageois: int | None = Field(default=None)
    animaux_eleves: int | None = Field(default=None)
    poissons_peches: int | None = Field(default=None)
    objets_craftes: int | None = Field(default=None)
    heures_sans_mourir: float | None = Field(default=None)  # temps de jeu depuis la dernière mort
    niveau: int | None = Field(default=None)
    mode_jeu: str | None = Field(default=None)            # survie, creatif, aventure, spectateur
    derniere_activite: dt.datetime | None = Field(default=None)  # date du fichier de sauvegarde du joueur
    is_actif: bool | None = Field(default=None)

    dernier_x: int | None = Field(default=None)
    dernier_z: int | None = Field(default=None)
    derniere_dimension: str | None = Field(default=None)
    lit_x: int | None = Field(default=None)               # point de réapparition
    lit_z: int | None = Field(default=None)
    lit_dimension: str | None = Field(default=None)
    lieu_type: str | None = Field(default=None)           # lieu de résidence déduit du point de réapparition
    lieu_id: int | None = Field(default=None)
    lieu_title: str | None = Field(default=None)


############### Postes de gouvernement et élections ####################

class GouvernementPostes(SQLModel, table=True):
    # Poste du gouvernement d'une civilisation ou d'une ville (« Roi », « Bourgmestre »), occupé par un personnage ;
    # le représentant vote au nom de la civilisation (alliances) ou de la ville (religions). Voir services/crud_elections.py
    id: int | None = Field(default=None, primary_key=True)
    entity_type: str                                   # civilisation ou ville
    entity_id: int = Field(index=True)
    title: str
    personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    is_representant: bool = Field(default=False)       # un seul par civilisation ou par ville
    ordre: int = Field(default=0)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class Scrutins(SQLModel, table=True):
    # Élection RP d'une civilisation, d'une alliance ou d'une religion : candidatures jusqu'à l'ouverture du vote, vote
    # jusqu'à la clôture (heures réelles), second tour éventuel ; résultat caché jusqu'au dépouillement
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)
    entity_type: str                                   # civilisation, religion ou alliance
    entity_id: int = Field(index=True)
    entity_title: str | None = Field(default=None)     # nom conservé dans les archives
    corps: str                                         # qui vote : personnages, villes ou civilisations
    mode: str = Field(default="secret")                # secret ou public (bulletins nommés publiés au dépouillement)
    deux_tours: bool = Field(default=False)
    egalite: str = Field(default="personne")           # en cas d'égalité sans second tour : personne, tirage ou nouveau_vote
    tirage: bool = Field(default=False)                # élu par tirage au sort parmi les ex aequo
    poste_id: int | None = Field(default=None, foreign_key="gouvernementpostes.id")  # poste mis en jeu
    poste_title: str | None = Field(default=None)
    vote_debut: dt.datetime
    vote_fin: dt.datetime
    tour: int = Field(default=1)
    tour2_fin: dt.datetime | None = Field(default=None)
    status: str = Field(default="ouvert")              # ouvert, clos ou annule
    etape_annoncee: str | None = Field(default=None)   # dernière étape notifiée (vote, tour2) : jamais deux fois
    resultat: str | None = Field(default=None)         # elu, egalite, sans_candidat ou sans_suffrage
    elu_id: int | None = Field(default=None)           # candidat élu (scrutincandidats.id)
    # Votes blancs : comptés dans la participation, pas dans les suffrages exprimés ; montrés au dépouillement
    blancs: int = Field(default=0)
    blancs_second_tour: int = Field(default=0)
    date_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date du scrutin dans le monde : le résultat entre dans les chroniques
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    closed_at: dt.datetime | None = Field(default=None)

class ScrutinCandidats(SQLModel, table=True):
    # Voix comptées au fil du vote, sans dire qui les a données (vote secret) ; montrées seulement au dépouillement
    id: int | None = Field(default=None, primary_key=True)
    scrutin_id: int = Field(foreign_key="scrutins.id", index=True)
    personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    nom: str                                           # nom conservé si le personnage disparaît
    programme: str | None = Field(default=None)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    voix: int = Field(default=0)
    au_second_tour: bool = Field(default=False)
    voix_second_tour: int = Field(default=0)
    # Désistement pendant le vote : la candidature reste affichée, ses voix à partir de ce tour sont annulées
    desiste_tour: int | None = Field(default=None)
    desiste_at: dt.datetime | None = Field(default=None)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScrutinVotants(SQLModel, table=True):
    # Qui a voté, à chaque tour (jamais pour qui : voir ScrutinBulletins, en vote public seulement)
    id: int | None = Field(default=None, primary_key=True)
    scrutin_id: int = Field(foreign_key="scrutins.id", index=True)
    tour: int = Field(default=1)
    votant_type: str                                   # personnage, ville ou civilisation
    votant_id: int
    personnage_id: int | None = Field(default=None, foreign_key="personnages.id")  # qui a glissé le bulletin
    user_id: int | None = Field(default=None, foreign_key="users.id")
    # Candidat choisi : jamais envoyé par l'API ; sert seulement à rendre sa voix au votant si ce candidat se désiste
    candidat_id: int | None = Field(default=None)

class ScrutinBulletins(SQLModel, table=True):
    # Vote public : chaque bulletin avec le nom du votant, publié au dépouillement
    id: int | None = Field(default=None, primary_key=True)
    scrutin_id: int = Field(foreign_key="scrutins.id", index=True)
    tour: int = Field(default=1)
    candidat_id: int | None = Field(default=None, foreign_key="scrutincandidats.id")  # None : vote blanc
    votant_type: str
    votant_id: int
    votant_title: str                                  # personnage, ville ou civilisation, et qui l'a représentée


############### Historique ####################

class HistoriqueModifications(SQLModel, table=True):
    # Modification d'une fiche (civilisation, ville, quartier, religion, commerce, alliance, personnage) : qui, quand,
    # et chaque champ changé avec sa valeur avant et après, en texte lisible (voir services/crud_historique.py)
    id: int | None = Field(default=None, primary_key=True)
    entity_type: str = Field(index=True)
    entity_id: int = Field(index=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    user_name: str | None = Field(default=None)        # nom de l'auteur au moment de la modification
    action: str = Field(default="modification")        # modification, frontieres, gouvernement, description
    champs: str = Field(default="[]")                  # JSON : [{ champ, label, avant, apres, format }]
    created_at: dt.datetime = Field(default_factory=dt.datetime.now, index=True)

############### Score RP ####################
# Règles : SCORE_RP.md et services/score_rp/catalogue.py ; calcul : services/score_rp/calcul.py (rien n'est stocké)

class ScoreBatiments(SQLModel, table=True):
    # Bâtiment déclaré par un joueur dans une ville ; un bâtiment à plusieurs fonctions = une ligne par fonction
    id: int | None = Field(default=None, primary_key=True)
    ville_id: int = Field(foreign_key="villes.id", index=True)
    type: str                                           # clé de catalogue.BATIMENTS
    nom: str                                            # libre : « La forge du Val »
    lits: int | None = Field(default=None)              # plus lu : maison et immeuble sont deux types (2026-12-19)
    religion_id: int | None = Field(default=None, foreign_key="religions.id")  # bâtiment religieux seulement
    commerce_id: int | None = Field(default=None, foreign_key="commerces.id")  # source seulement, facultatif : qui l'exploite
    animaux: str | None = Field(default=None)           # pâturage seulement, JSON : { "moutons": 6, "vaches": 4 }
    nombre: int | None = Field(default=None)            # catalogue.COMPTES : bateaux d'un port, commerces d'un marché (facultatif, RP)
    interieur_remparts: bool | None = Field(default=None)  # si la ville a des remparts : protégé de l'occupation
    # Occupation déclarée par l'attaquant d'une guerre en cours (lot 8) : 50 % des points, items à +1
    occupe_par: int | None = Field(default=None, foreign_key="civilisations.id")
    occupe_guerre_id: int | None = Field(default=None, foreign_key="guerres.id")
    occupe_at: dt.datetime | None = Field(default=None)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreProductions(SQLModel, table=True):
    # Système de production (docs/PLAN_PRODUCTION.md) : ce qu'un bâtiment produit dans l'inventaire de son réseau.
    # Bâtiment à bonus : une ligne, son item et la quantité déclarée (catalogue.PRODUCTION_MAX au plus).
    # Pâturage de plusieurs espèces : une ligne par item choisi (sa répartition) ; sans ligne, à parts égales.
    id: int | None = Field(default=None, primary_key=True)
    batiment_id: int = Field(foreign_key="scorebatiments.id", index=True)
    item: str                                           # clé de catalogue.ITEMS_BRUTS, ITEMS_FINIS ou ITEMS_COMPLEXES
    quantite: int = Field(default=1)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreReceptions(SQLModel, table=True):
    # Un item fini ou complexe reçu par un bâtiment civil, militaire ou religieux, pris dans l'inventaire de son réseau
    # (catalogue.EMPLACEMENTS_PAR_BATIMENT lignes au plus ; le même item peut revenir deux fois). L'ordre des
    # identifiants est l'ordre de service quand l'inventaire manque : les plus anciennes d'abord.
    id: int | None = Field(default=None, primary_key=True)
    receveur_id: int = Field(foreign_key="scorebatiments.id", index=True)
    item: str                                           # clé de catalogue.ITEMS_FINIS ou ITEMS_COMPLEXES
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreConnexions(SQLModel, table=True):
    # Route ou liaison maritime entre deux villes (lot 6) ; entre deux villes d'une même civilisation, leurs points
    # s'additionnent ; entre deux civilisations, elle permet le commerce
    id: int | None = Field(default=None, primary_key=True)
    type: str = Field(default="route")                  # route ou maritime (catalogue.CONNEXIONS)
    ville_a: int = Field(foreign_key="villes.id", index=True)
    ville_b: int = Field(foreign_key="villes.id", index=True)
    longueur: int | None = Field(default=None)          # blocs, indiqués par le joueur
    relais: int | None = Field(default=0)               # relais sur la route : la distance repart de zéro à chacun
    caravanier: bool | None = Field(default=False)      # route commerciale (commerce par terre)
    bateau_a: bool | None = Field(default=False)        # liaison maritime : bateau au port de ville_a (envoi depuis a)
    bateau_b: bool | None = Field(default=False)
    status: str = Field(default="ouverte")              # proposee (entre civilisations), ouverte, coupee, occupee
    coupe_par: int | None = Field(default=None, foreign_key="civilisations.id")  # civilisation qui l'a coupée (elle seule la rouvre)
    coupe_at: dt.datetime | None = Field(default=None)  # quand : un entrepôt garde les items qui passaient par là (lot 9)
    nom: str | None = Field(default=None)                # facultatif : « Route du sel »
    occupe_par: int | None = Field(default=None, foreign_key="civilisations.id")
    occupe_guerre_id: int | None = Field(default=None, foreign_key="guerres.id")
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreMonuments(SQLModel, table=True):
    # Monument proposé par un joueur (lot 9) ; retenu par un modérateur RP, il s'ajoute au catalogue pour tout le monde
    # sous le type monument_<id> (score_rp/monuments.py)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str | None = Field(default=None)       # ce qu'il est, en RP ; affiché comme son effet
    points: str = Field(default="{}")                   # JSON : { "UC": 30, "UR": 30 }, 60 au plus en tout
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id")  # au nom de qui il est proposé
    status: str = Field(default="proposee")              # proposee, retenu, refuse
    motif: str | None = Field(default=None)              # explication de la modération
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    moderator_id: int | None = Field(default=None, foreign_key="users.id")
    decided_at: dt.datetime | None = Field(default=None)

class ScoreCatalogueBatiments(SQLModel, table=True):
    # Type de bâtiment ajouté, modifié ou retiré par un administrateur, par rapport au catalogue du code
    # (score_rp/catalogue.py, appliqué avant chaque requête ; score_rp/admin.py)
    type: str = Field(primary_key=True)                  # clé du type : « forge », ou nouvelle (« moulin »)
    definition: str = Field(default="{}")                # JSON : label, categorie, points, limite, produit, accepte, item…
    supprime: bool = Field(default=False)                # type du code retiré du catalogue
    updated_by: int | None = Field(default=None, foreign_key="users.id")
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreCatalogueItems(SQLModel, table=True):
    # Item brut, fini ou complexe ajouté ou modifié par un administrateur (catalogue.ITEMS_* ; score_rp/admin.py)
    item: str = Field(primary_key=True)                  # clé : « festin »
    definition: str = Field(default="{}")                # JSON : genre (absent : complexe), label, donne_a, unite, sans_source
    updated_by: int | None = Field(default=None, foreign_key="users.id")
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreCatalogueInactifs(SQLModel, table=True):
    # Bâtiment ou item désactivé par un administrateur : il reste au catalogue, sans être proposé aux joueurs. Ce qui est
    # déjà déclaré dans les villes ne change pas. Un type ou un item ajouté depuis le site commence ici (score_rp/admin.py)
    genre: str = Field(primary_key=True)                 # batiment ou item
    cle: str = Field(primary_key=True)                   # type du bâtiment, ou clé de l'item
    updated_by: int | None = Field(default=None, foreign_key="users.id")
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreReglages(SQLModel, table=True):
    # Taux du score RP modifié par un administrateur (catalogue.REGLAGES : places d'une source, sources d'un bonus…)
    cle: str = Field(primary_key=True)
    valeur: int
    updated_by: int | None = Field(default=None, foreign_key="users.id")
    updated_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreCessions(SQLModel, table=True):
    # Items de l'inventaire cédés à une civilisation reliée, pour une durée RP (système de production) : ils quittent
    # l'inventaire du réseau de la ville du cédant et entrent dans celui du réseau de la ville de l'acheteur.
    id: int | None = Field(default=None, primary_key=True)
    cedant_id: int = Field(foreign_key="civilisations.id", index=True)
    acheteur_id: int = Field(foreign_key="civilisations.id", index=True)
    item: str | None = Field(default=None)              # clé d'un item brut, fini ou complexe
    cedant_ville_id: int | None = Field(default=None, foreign_key="villes.id")    # réseau d'où partent les items
    acheteur_ville_id: int | None = Field(default=None, foreign_key="villes.id")  # réseau où ils arrivent
    nombre: int = Field(default=1)                      # items cédés
    prix_petits: int | None = Field(default=None)       # prix du tout en petits tetras, facultatif, payé en jeu
    fin_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP de fin, fixée par le cédant
    fin_at: dt.datetime | None = Field(default=None)    # même échéance en temps réel (services/temporalite.py)
    status: str = Field(default="active")               # active, terminee, annulee (révoquée avant son terme)
    revoque_par: str | None = Field(default=None)       # révoquée : côté qui l'a fait (cedant, acheteur, moderation)
    motif: str | None = Field(default=None)             # révoquée : pourquoi (lu par les membres des deux civilisations)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class MigrationsFaites(SQLModel, table=True):
    # Migrations de données à ne faire qu'une fois (db/database.py), notées par leur nom
    nom: str = Field(primary_key=True)
    faite_at: dt.datetime = Field(default_factory=dt.datetime.now)

class ScoreOccupations(SQLModel, table=True):
    # Occupation d'un bâtiment ou d'une connexion pendant une guerre (lot 8) : déclarée par une civilisation engagée,
    # reprise par la civilisation propriétaire, contestée par l'occupant, tranchée par un modérateur RP. Tant qu'elle
    # est active, le bâtiment (occupe_par) ou la connexion (status « occupee ») en porte la marque pour le calcul.
    id: int | None = Field(default=None, primary_key=True)
    guerre_id: int = Field(foreign_key="guerres.id", index=True)
    occupant_id: int = Field(foreign_key="civilisations.id", index=True)
    proprietaire_id: int = Field(foreign_key="civilisations.id", index=True)  # civilisation ennemie visée
    batiment_id: int | None = Field(default=None, foreign_key="scorebatiments.id", index=True)
    connexion_id: int | None = Field(default=None, foreign_key="scoreconnexions.id", index=True)
    cible_titre: str | None = Field(default=None)           # nom gardé pour la chronologie si la cible disparaît
    status: str = Field(default="active")                   # active, reprise, contestee, levee
    date_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP de la déclaration
    declared_by: int | None = Field(default=None, foreign_key="users.id")
    declared_at: dt.datetime = Field(default_factory=dt.datetime.now)
    reprise_by: int | None = Field(default=None, foreign_key="users.id")
    reprise_at: dt.datetime | None = Field(default=None)
    contestation: str | None = Field(default=None)          # motif de l'occupant
    contestee_by: int | None = Field(default=None, foreign_key="users.id")
    contestee_at: dt.datetime | None = Field(default=None)
    decision: str | None = Field(default=None)              # occupant ou proprietaire (modérateur RP)
    decision_note: str | None = Field(default=None)
    moderator_id: int | None = Field(default=None, foreign_key="users.id")
    decided_at: dt.datetime | None = Field(default=None)
    levee_at: dt.datetime | None = Field(default=None)
    levee_raison: str | None = Field(default=None)          # levée par l'occupant, fin de la guerre, retrait…

############### Templates ####################




############### Évolution des civilisations ####################
class CivilisationReleves(SQLModel, table=True):
    # Chiffres d'une civilisation un jour donné (services/releves.py) : un relevé par jour réel, le dernier de la journée
    id: int | None = Field(default=None, primary_key=True)
    civilisation_id: int = Field(foreign_key="civilisations.id", index=True)
    jour: dt.date = Field(index=True)
    date_rp: dt.date | DateAvantAn1 = Field(sa_type=DateRpSQL)
    habitants: int = Field(default=0)
    soldats: int = Field(default=0)
    batiments: int = Field(default=0)
    villes: int = Field(default=0)

############### Petites annonces entre civilisations ####################
class AnnoncesCommerce(SQLModel, table=True):
    # Une civilisation cherche ou offre un item de l'inventaire (services/annonces_commerce.py)
    id: int | None = Field(default=None, primary_key=True)
    civilisation_id: int = Field(foreign_key="civilisations.id", index=True)
    sens: str                                           # cherche ou offre
    item: str                                           # clé du catalogue du score RP
    nombre: int = Field(default=1)
    prix_petits: int | None = Field(default=None)       # prix de départ du tout, en petits tetras (facultatif)
    message: str | None = Field(default=None)
    status: str = Field(default="ouverte")              # ouverte, close (retirée) ou conclue (cession faite)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    expire_at: dt.datetime

class AnnoncesReponses(SQLModel, table=True):
    # Réponse à une annonce : d'une civilisation, ou d'un joueur en son nom propre (civilisation_id vide)
    id: int | None = Field(default=None, primary_key=True)
    annonce_id: int = Field(foreign_key="annoncescommerce.id", index=True)
    civilisation_id: int | None = Field(default=None, foreign_key="civilisations.id", index=True)
    message: str | None = Field(default=None)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Registre des ventes ####################
class CommerceVentes(SQLModel, table=True):
    # Vente notée par les dirigeants d'un commerce (services/crud_ventes.py), réservée à eux
    id: int | None = Field(default=None, primary_key=True)
    commerce_id: int = Field(foreign_key="commerces.id", index=True)
    article: str
    quantite: int = Field(default=1)
    prix_petits: int                                    # prix total en petits tetras
    acheteur: str | None = Field(default=None)
    note: str | None = Field(default=None)
    date_rp: dt.date | DateAvantAn1 = Field(index=True, sa_type=DateRpSQL)
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

############### Quêtes et contrats ####################
class Contrats(SQLModel, table=True):
    # Contrat proposé par un joueur, accepté par un autre et payé en jeu (services/crud_contrats.py)
    id: int | None = Field(default=None, primary_key=True)
    title: str
    description: str
    type: str = Field(default="autre")                  # clé de crud_contrats.TYPES
    recompense_petits: int                              # en petits tetras
    ville_id: int | None = Field(default=None, foreign_key="villes.id")
    fin_rp: dt.date | DateAvantAn1 | None = Field(default=None, sa_type=DateRpSQL)  # date RP limite, facultative
    status: str = Field(default="ouvert", index=True)   # ouvert, en_cours, a_confirmer, rempli ou annule
    note: str | None = Field(default=None)              # dernier motif : renvoi, abandon ou annulation
    annonce_id: int | None = Field(default=None, foreign_key="annoncescommerce.id", index=True)  # réponse à une petite annonce
    auteur_execute: bool = Field(default=False)         # l'auteur fait le travail et le preneur paie (annonce « cherche »)
    auteur_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    auteur_personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    preneur_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    preneur_personnage_id: int | None = Field(default=None, foreign_key="personnages.id")
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)
    pris_at: dt.datetime | None = Field(default=None)
    clos_at: dt.datetime | None = Field(default=None)

############### Abonnements et canaux des notifications ####################
class Abonnements(SQLModel, table=True):
    # Fiche suivie par un joueur sans en être membre (services/abonnements.py)
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    entity_type: str                                    # clé de abonnements.TYPES
    entity_id: int = Field(index=True)
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class NotificationPreferences(SQLModel, table=True):
    # Canaux choisis pour une famille de notifications ; sans ligne : envoi_notifications.DEFAUT
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    famille: str
    site: bool = Field(default=True)
    discord: bool = Field(default=False)
    telephone: bool = Field(default=True)

class PushAppareils(SQLModel, table=True):
    # Navigateur qui reçoit les notifications même site fermé (Web Push)
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    endpoint: str = Field(index=True)
    p256dh: str
    auth: str
    nom: str | None = Field(default=None)               # « Chrome sur Android »
    created_at: dt.datetime = Field(default_factory=dt.datetime.now)

class PushCles(SQLModel, table=True):
    # Clés VAPID du site, créées au premier usage ; les changer oblige chaque appareil à se réabonner
    id: int | None = Field(default=None, primary_key=True)
    publique: str
    privee: str
