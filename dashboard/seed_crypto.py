import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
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


def encrypt_api_key(key: str) -> str:
    """Encrypt an RPC API key for storage in ApiCredential.encrypted_key."""
    return encrypt_seed(key)


def decrypt_api_key(token: str) -> str:
    """Decrypt a stored RPC API key; returns '' when empty or unreadable."""
    if not token:
        return ""
    try:
        return decrypt_seed(token)
    except InvalidToken:
        return ""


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


def generate_seed_alternating(index: int = 0) -> str:
    """Generate a BIP39 phrase, alternating 12-word and 24-word by index.

    Even indexes produce 128-bit (12-word) seeds, odd indexes 256-bit
    (24-word) seeds, so a batch contains both lengths.
    """
    bits = 128 if index % 2 == 0 else 256
    return generate_seed(bits)
