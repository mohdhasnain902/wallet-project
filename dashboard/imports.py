import csv
import io

from .checking import Checker
from .checking_parallel import check_wallets_with_retry
from .derivation import derive_addresses
from .models import AppConfig, Wallet, WalletAddress
from .seed_crypto import encrypt_seed, is_valid_mnemonic, seed_hash

SEED_COLUMNS = {"seed_phrase", "seed", "phrase", "mnemonic"}
LABEL_COLUMNS = {"label", "name", "wallet"}


def _dialect(text):
    try:
        return csv.Sniffer().sniff(text[:2048])
    except csv.Error:
        return csv.excel


def _fields(reader):
    return {
        name.strip().lower(): name
        for name in (reader.fieldnames or [])
        if name
    }


def _find(fields, names):
    for name in names:
        if name in fields:
            return fields[name]
    return None


def detect_csv_kind(text):
    reader = csv.DictReader(io.StringIO(text), dialect=_dialect(text))
    fields = _fields(reader)
    if _find(fields, SEED_COLUMNS):
        return "seed"
    chain = _find(fields, {"chain", "network"})
    address = _find(fields, {"address", "addr", "address_hex"})
    if chain and address:
        return "address"
    return "error"


def ensure_seed_wallet(phrase, label, config):
    """Return (wallet, action) for a seed, converting a matching watch-only wallet.

    The seed hash is the primary lookup. If no wallet has that seed, a
    watch-only wallet containing any address derived from the seed is reused
    and filled in, so importing a seed for an address you already added does
    not create a duplicate wallet.
    """
    phrase_hash = seed_hash(phrase)
    derived = derive_addresses(phrase, config.account_scan_count)
    wallet = Wallet.objects.filter(seed_hash=phrase_hash).first()

    if wallet is None:
        keys = {(item.chain, item.address) for item in derived}
        for candidate in Wallet.objects.filter(
            is_watch_only=True
        ).prefetch_related("addresses"):
            if any(
                (wa.chain, wa.address) in keys
                for wa in candidate.addresses.all()
            ):
                wallet = candidate
                break

    if wallet is None:
        wallet = Wallet.objects.create(
            label=label,
            seed_encrypted=encrypt_seed(phrase),
            seed_hash=phrase_hash,
            is_test=False,
            is_watch_only=False,
        )
        action = "created"
    else:
        action = "converted" if wallet.is_watch_only else "existing"
        wallet.seed_encrypted = encrypt_seed(phrase)
        wallet.seed_hash = phrase_hash
        wallet.is_watch_only = False

    if label and wallet.label != label:
        wallet.label = label
    wallet.save(
        update_fields=[
            "label",
            "seed_encrypted",
            "seed_hash",
            "is_watch_only",
        ]
    )

    for derived_address in derived:
        WalletAddress.objects.get_or_create(
            wallet=wallet,
            chain=derived_address.chain,
            address=derived_address.address,
            defaults={
                "derivation_path": derived_address.path,
                "account_index": derived_address.account_index,
            },
        )
    return wallet, action


def import_seed_csv(text, do_check=True):
    reader = csv.DictReader(io.StringIO(text), dialect=_dialect(text))
    fields = _fields(reader)
    seed_key = _find(fields, SEED_COLUMNS)
    label_key = _find(fields, LABEL_COLUMNS)
    if seed_key is None:
        raise ValueError(
            "CSV needs a seed phrase column named seed_phrase, seed, phrase, or mnemonic."
        )

    config = AppConfig.get()
    checker = Checker() if do_check else None
    if checker is not None:
        checker.fetch_prices()

    stats = {
        "kind": "seed",
        "created": 0,
        "updated": 0,
        "converted": 0,
        "invalid": 0,
        "checked": 0,
        "errors": [],
    }

    for line_number, row in enumerate(reader, start=2):
        phrase = (row.get(seed_key) or "").strip()
        label = (
            (row.get(label_key) or "").strip() if label_key else ""
        ) or f"CSV-{line_number}"

        if not phrase:
            stats["invalid"] += 1
            stats["errors"].append(f"line {line_number}: empty seed")
            continue
        if not is_valid_mnemonic(phrase):
            stats["invalid"] += 1
            stats["errors"].append(f"line {line_number}: invalid mnemonic")
            continue

        wallet, action = ensure_seed_wallet(phrase, label, config)
        if action == "created":
            stats["created"] += 1
        elif action == "converted":
            stats["converted"] += 1
        else:
            stats["updated"] += 1

        if do_check:
            checker.check_wallet(wallet)
            stats["checked"] += 1

    return stats


def import_address_csv(text, do_check=True):
    reader = csv.DictReader(io.StringIO(text), dialect=_dialect(text))
    fields = _fields(reader)
    label_key = _find(fields, LABEL_COLUMNS)
    chain_key = _find(fields, {"chain", "network"})
    address_key = _find(fields, {"address", "addr", "address_hex"})
    path_key = _find(fields, {"derivation_path", "path"})
    index_key = _find(fields, {"account_index", "index"})

    if chain_key is None or address_key is None:
        raise ValueError("CSV needs chain and address columns (chain, address).")

    chain_aliases = {
        "evm": "evm",
        "ethereum": "evm",
        "bitcoin": "bitcoin",
        "btc": "bitcoin",
        "tron": "tron",
        "solana": "solana",
    }

    stats = {
        "kind": "address",
        "created_wallets": 0,
        "added_addresses": 0,
        "invalid": 0,
        "checked": 0,
        "errors": [],
    }
    touched = {}

    for line_number, row in enumerate(reader, start=2):
        label = (
            (row.get(label_key) or "").strip() if label_key else ""
        ) or f"ADDR-{line_number}"
        chain = chain_aliases.get((row.get(chain_key) or "").strip().lower())
        address = (row.get(address_key) or "").strip()
        if chain is None or not address:
            stats["invalid"] += 1
            stats["errors"].append(
                f"line {line_number}: invalid chain or address"
            )
            continue

        try:
            account_index = int(row.get(index_key) or 0)
        except (TypeError, ValueError):
            stats["invalid"] += 1
            stats["errors"].append(
                f"line {line_number}: invalid account_index"
            )
            continue
        if account_index < 0:
            stats["invalid"] += 1
            stats["errors"].append(
                f"line {line_number}: account_index must be >= 0"
            )
            continue

        defaults = {"account_index": account_index}
        if path_key and (row.get(path_key) or "").strip():
            defaults["derivation_path"] = row.get(path_key).strip()

        wallet, wallet_created = Wallet.objects.get_or_create(
            label=label,
            defaults={
                "seed_encrypted": "",
                "seed_hash": "",
                "is_test": False,
                "is_watch_only": True,
                "notes": "Imported address",
            },
        )
        if wallet_created:
            stats["created_wallets"] += 1
        if not wallet.addresses.exists():
            defaults["is_primary"] = True

        _, address_created = WalletAddress.objects.get_or_create(
            wallet=wallet,
            chain=chain,
            address=address,
            defaults=defaults,
        )
        if address_created:
            stats["added_addresses"] += 1
            touched[wallet.id] = wallet

    if do_check and touched:
        config = AppConfig.get()
        summaries = check_wallets_with_retry(
            list(touched.values()),
            max_workers=config.check_max_workers,
            task_retries=config.check_task_retries,
            deferred_retries=config.check_deferred_retries,
            deferred_task_retries=config.check_deferred_task_retries,
            delay=config.check_retry_delay_seconds,
            deferred_delay=config.check_deferred_delay_seconds,
        )
        stats["checked"] = len(summaries)
        for summary in summaries:
            if summary["error"]:
                stats["errors"].append(
                    f"{summary['wallet'].label}: {summary['error']}"
                )

    return stats