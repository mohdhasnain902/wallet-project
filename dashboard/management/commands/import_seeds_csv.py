import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from dashboard.checking import Checker
from dashboard.derivation import derive_addresses
from dashboard.models import AppConfig, Wallet, WalletAddress
from dashboard.seed_crypto import (
    encrypt_seed,
    is_valid_mnemonic,
    seed_hash,
)


class Command(BaseCommand):
    help = (
        "Read seed phrases from a CSV, create or update wallets, derive "
        "their addresses, and check balances."
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="CSV with a seed phrase column")
        parser.add_argument(
            "--no-check",
            action="store_true",
            help="Import wallets without checking balances",
        )

    def handle(self, *args, **options):
        path = Path(options["csv_path"])
        if not path.exists():
            raise CommandError(f"CSV not found: {path}")

        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            sample = handle.read(2048)
            handle.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(handle, dialect=dialect)
            fields = reader.fieldnames or []
            lowered = {name.strip().lower(): name for name in fields if name}

            seed_key = next(
                (
                    original
                    for lowered_name, original in lowered.items()
                    if lowered_name in ("seed_phrase", "seed", "phrase", "mnemonic")
                ),
                None,
            )
            label_key = next(
                (
                    original
                    for lowered_name, original in lowered.items()
                    if lowered_name in ("label", "name", "wallet")
                ),
                None,
            )

            if seed_key is None:
                raise CommandError(
                    "CSV needs a seed phrase column named seed_phrase, seed, "
                    "phrase, or mnemonic."
                )

            checker = Checker()
            checker.fetch_prices()
            config = AppConfig.get()

            created = 0
            updated = 0
            invalid = 0
            checked = 0

            for line_number, row in enumerate(reader, start=2):
                phrase = (row.get(seed_key) or "").strip()
                label = (
                    (row.get(label_key) or "").strip()
                    if label_key
                    else ""
                ) or f"CSV-{line_number}"

                if not phrase:
                    invalid += 1
                    self.stderr.write(f"line {line_number}: empty seed")
                    continue
                if not is_valid_mnemonic(phrase):
                    invalid += 1
                    self.stderr.write(f"line {line_number}: invalid mnemonic")
                    continue

                phrase_hash = seed_hash(phrase)
                wallet = Wallet.objects.filter(seed_hash=phrase_hash).first()
                if wallet:
                    updated += 1
                    if not wallet.seed_encrypted:
                        wallet.seed_encrypted = encrypt_seed(phrase)
                        wallet.seed_hash = phrase_hash
                        wallet.save(update_fields=["seed_encrypted", "seed_hash"])
                    if label and wallet.label != label:
                        wallet.label = label
                        wallet.save(update_fields=["label"])
                else:
                    wallet = Wallet.objects.create(
                        label=label,
                        seed_encrypted=encrypt_seed(phrase),
                        seed_hash=phrase_hash,
                        is_test=False,
                    )
                    created += 1

                for derived in derive_addresses(phrase, config.account_scan_count):
                    WalletAddress.objects.get_or_create(
                        wallet=wallet,
                        chain=derived.chain,
                        address=derived.address,
                        defaults={
                            "derivation_path": derived.path,
                            "account_index": derived.account_index,
                        },
                    )

                if not options["no_check"]:
                    checker.check_wallet(wallet)
                    checked += 1

        self.stdout.write("\n" + "=" * 70)
        self.stdout.write("CSV IMPORT COMPLETE")
        self.stdout.write("=" * 70)
        self.stdout.write(f"Created wallets : {created}")
        self.stdout.write(f"Existing wallets: {updated}")
        self.stdout.write(f"Invalid/empty    : {invalid}")
        self.stdout.write(f"Checked          : {checked}")
        if invalid:
            self.stdout.write(
                "Invalid rows were skipped. They are not wallets; check the input."
            )