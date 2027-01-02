"""Empreintes des mots de passe."""
import hashlib
import secrets

from sqlmodel import Session

from ...db import models


# Mots de passe : scrypt salé (hashlib, sans dépendance externe).
# Format stocké : scrypt$<n>$<r>$<p>$<sel hex>$<clé hex>.
# Les empreintes historiques (SHA-256 sans sel, 64 caractères hexadécimaux) restent vérifiables
# et sont remplacées par une empreinte scrypt à la connexion suivante de l'utilisateur.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_SALT_BYTES = 16


def hash_password(password: str) -> str:
    """Empreinte scrypt d'un mot de passe, sel aléatoire compris."""
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_DKLEN)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${key.hex()}"


def _hash_password_legacy(password: str) -> str:
    """Ancien schéma : SHA-256 sans sel. Ne sert plus qu'à vérifier les empreintes déjà en base."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(password: str, stored: str) -> tuple[bool, bool]:
    """Vérifie un mot de passe. Renvoie (mot de passe correct, empreinte à renouveler)."""
    if not password or not stored:
        return False, False
    if stored.startswith("scrypt$"):
        try:
            _, n, r, p, salt_hex, key_hex = stored.split("$")
            expected = bytes.fromhex(key_hex)
            candidate = hashlib.scrypt(
                password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                n=int(n), r=int(r), p=int(p), dklen=len(expected),
            )
        except (ValueError, TypeError):
            return False, False
        if not secrets.compare_digest(candidate, expected):
            return False, False
        # Paramètres de coût dépassés : on renouvelle l'empreinte
        return True, (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    # Empreinte héritée : à remplacer dès qu'elle est vérifiée
    if secrets.compare_digest(stored, _hash_password_legacy(password)):
        return True, True
    return False, False


def upgrade_password_hash(db: Session, user: models.Users, password: str):
    """Réécrit l'empreinte d'un utilisateur au format courant (appelé après une connexion réussie)."""
    try:
        user.hashed_password = hash_password(password)
        db.add(user)
        db.commit()
    except Exception as error:
        db.rollback()
        print(f"Empreinte de mot de passe non migrée pour « {user.username} » : {error}")


def check_password(db: Session, user: models.Users, password: str) -> bool:
    """Mot de passe correct ? Migre l'empreinte au passage si elle est dans un ancien format."""
    valid, needs_upgrade = verify_password(password, user.hashed_password)
    if valid and needs_upgrade:
        upgrade_password_hash(db, user, password)
    return valid
