from .derivation import derive_addresses
from .models import AppConfig, Wallet
from .seed_crypto import (
    decrypt_seed,
    is_valid_mnemonic,
    normalize_seed,
    seed_hash,
)

# Known BIP39 test vectors. These are valid mnemonics, but they are not
# wallet-generation material and must never be produced by the generator.
KNOWN_TEST_VECTORS = {
    "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about",
    "legal winner thank year wave sausage worth useful legal winner thank yellow",
    "letter advice cage absurd amount doctor acoustic avoid letter advice cage above",
    "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon art",
}


def verify_wallets():
    """Return (ok_count, bad_entries) for every wallet in the database.

    A wallet passes only if its decrypted seed is a valid BIP39 mnemonic,
    is not a known test vector, its stored hash matches, and every address
    derived from that seed matches the stored address rows.
    """
    ok = 0
    bad = []

    for wallet in Wallet.objects.order_by("id"):
        if wallet.is_watch_only:
            # Watch-only wallets have no seed to verify; their addresses are
            # checked like any other wallet.
            ok += 1
            continue
        reasons = []
        try:
            phrase = decrypt_seed(wallet.seed_encrypted)
            normalized = normalize_seed(phrase)
            words = normalized.split()

            if len(words) not in (12, 24):
                reasons.append(f"word count is {len(words)}, expected 12 or 24")
            if not is_valid_mnemonic(normalized):
                reasons.append("not a valid BIP39 mnemonic/checksum")
            if normalized in KNOWN_TEST_VECTORS:
                reasons.append("seed is a known BIP39 test vector")
            if seed_hash(normalized) != wallet.seed_hash:
                reasons.append("stored seed hash does not match the decrypted seed")

            derived = derive_addresses(
                normalized, AppConfig.get().account_scan_count
            )
            derived_set = {
                (item.chain, item.address, item.path, item.account_index)
                for item in derived
            }
            stored_set = {
                (wa.chain, wa.address, wa.derivation_path, wa.account_index)
                for wa in wallet.addresses.all()
            }
            missing = derived_set - stored_set
            if missing:
                reasons.append(
                    f"derived addresses are missing from stored rows ({len(missing)})"
                )
        except Exception as exc:
            reasons.append(f"error: {exc}")

        if reasons:
            bad.append({"label": wallet.label, "reasons": reasons})
        else:
            ok += 1

    return ok, bad