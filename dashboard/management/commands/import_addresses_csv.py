import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.models import Wallet, WalletAddress

CHAIN_ALIASES = {
    "evm": "evm",
    "ethereum": "evm",
    "bitcoin": "bitcoin",
    "btc": "bitcoin",
    "tron": "tron",
    "solana": "solana",
}


class Command(BaseCommand):
    help = (
        "Import watch-only or custom addresses from a CSV. Each row adds one "
        "address to a wallet named by the label column. New labels become "
        "watch-only wallets with no seed."
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="CSV with label, chain, address columns")
        parser.add_argument(
            "--no-check",
            action="store_true",
            help="Import addresses without checking balances",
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

            def find(*names):
                for name in names:
                    if name in lowered:
                        return lowered[name]
                return None

            label_key = find("label", "name", "wallet")
            chain_key = find("chain", "network")
            address_key = find("address", "addr", "address_hex")
            path_key = find("derivation_path", "path")
            index_key = find("account_index", "index")

            if chain_key is None or address_key is None:
                raise CommandError(
                    "CSV needs chain and address columns (chain, address)."
                )

            touched = {}
            created_wallets = 0
            added_addresses = 0
            invalid = 0

            for line_number, row in enumerate(reader, start=2):
                label = (
                    (row.get(label_key) or "").strip()
                    if label_key
                    else ""
                ) or f"ADDR-{line_number}"
                chain_raw = (row.get(chain_key) or "").strip().lower()
                chain = CHAIN_ALIASES.get(chain_raw)
                address = (row.get(address_key) or "").strip()
                if chain is None or not address:
                    invalid += 1
                    self.stderr.write(
                        f"line {line_number}: invalid chain or address"
                    )
                    continue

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
                    created_wallets += 1

                try:
                    account_index = int(
                        row.get(index_key) or 0
                    )
                except (TypeError, ValueError):
                    invalid += 1
                    self.stderr.write(
                        f"line {line_number}: invalid account_index"
                    )
                    continue
                if account_index < 0:
                    invalid += 1
                    self.stderr.write(
                        f"line {line_number}: account_index must be >= 0"
                    )
                    continue

                defaults = {"account_index": account_index}
                if path_key and (row.get(path_key) or "").strip():
                    defaults["derivation_path"] = row.get(path_key).strip()
                if not wallet.addresses.exists():
                    defaults["is_primary"] = True

                _, address_created = WalletAddress.objects.get_or_create(
                    wallet=wallet,
                    chain=chain,
                    address=address,
                    defaults=defaults,
                )
                if address_created:
                    added_addresses += 1
                    touched[wallet.id] = wallet

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("ADDRESS IMPORT COMPLETE")
        self.stdout.write("=" * 60)
        self.stdout.write(f"New wallets    : {created_wallets}")
        self.stdout.write(f"New addresses  : {added_addresses}")
        self.stdout.write(f"Invalid/empty  : {invalid}")

        if options["no_check"] or not touched:
            self.stdout.write("Skipped checking.")
            return

        config = None
        from dashboard.models import AppConfig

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
        counts = {}
        for summary in summaries:
            counts[summary["status"]] = counts.get(summary["status"], 0) + 1
            self.stdout.write(
                f"{summary['wallet'].label}: {summary['status']}"
            )
            if summary["error"]:
                self.stdout.write(f"  {summary['error']}")
        completed = counts.get("completed_funded", 0) + counts.get(
            "completed_empty", 0
        )
        self.stdout.write("\n" + "=" * 60)
        self.stdout.write(f"Wallets checked: {len(summaries)}")
        self.stdout.write(f"Completed      : {completed}")
        self.stdout.write(f"Failed         : {counts.get('failed', 0)}")