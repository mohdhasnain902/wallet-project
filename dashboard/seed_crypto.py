import hashlib
import os

from cryptography.fernet import Fernet
from django.conf import settings
from mnemonic import Mnemonic
from bip_utils import Bip39MnemonicValidator

_fernet = Fernet(settings.SEED_ENCRYPTION_KEY)
_validator = Bip39MnemonicValidator()


def normalize_seed(phrase: str) -> str:
    return " ".join(phrase.split()).lower()


def seed_hash(phrase: str) -> str:
    return hashlib.sha256(normalize_seed(phrase).encode("utf-8")).hexdigest()


def encrypt_seed(phrase: str) -> str:
    return _fernet.encrypt(phrase.encode("utf-8")).decode("utf-8")


def decrypt_seed(token: str) -> str:
    return _fernet.decrypt(token.encode("utf-8")).decode("utf-8")


def is_valid_mnemonic(phrase: str) -> bool:
    try:
        return _validator.IsValid(normalize_seed(phrase))
    except Exception:
        return False


def generate_seed(bits: int = 128) -> str:
    if bits not in (128, 256):
        raise ValueError("Seed entropy must be 128 or 256 bits")
    mnemo = Mnemonic("english")
    return mnemo.to_mnemonic(os.urandom(bits // 8))