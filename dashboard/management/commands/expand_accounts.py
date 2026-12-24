from django.core.management.base import BaseCommand

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.derivation import derive_addresses
from dashboard.models import AppConfig, Wallet, WalletAddress
from dashboard.seed_crypto import decrypt_seed


class Command(BaseCommand):
    help = (
        "Derive additional BIP44 account indexes for existing wallets and check "
        "the new addresses. Existing addresses are kept."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--account-count",
            type=int,
            default=None,
            help=(
                "Derive accounts 0 through N-1. Defaults to the account_scan_count "
                "setting."
            ),
        )
        parser.add_argument(
            "--include-test",
            action="store_true",
            help="Include wallets marked as test wallets",
        )
        parser.add_argument(
            "--label",
            default=None,
            help="Only expand this wallet label.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be added without changing anything.",
        )

    def handle(self, *args, **options):
        config = AppConfig.get()
        count = (
            options["account_count"]
            if options["account_count"] is not None
            else config.account_scan_count
        )
        if count < 1:
            self.stderr.write("Account count must be at least 1.")
            return

        wallets = Wallet.objects.all()
        if not options["include_test"]:
            wallets = wallets.filter(is_test=False)
        wallets = wallets.exclude(is_watch_only=True)
        if options["label"]:
            wallets = wallets.filter(label=options["label"])

        expanded = []
        would_expand = 0
        for wallet in wallets.order_by("id"):
            if not wallet.seed_encrypted:
                self.stderr.write(f"{wallet.label}: no seed, skipped.")
                continue
            try:
                phrase = decrypt_seed(wallet.seed_encrypted)
            except Exception as exc:
                self.stderr.write(f"{wallet.label}: cannot decrypt seed: {exc}")
                continue

            desired = derive_addresses(phrase, count)
            existing = {
                (wa.chain, wa.address) for wa in wallet.addresses.all()
            }
            missing = [
                derived
                for derived in desired
                if (derived.chain, derived.address) not in existing
            ]
            if missing:
                if options["dry_run"]:
                    self.stdout.write(
                        f"{wallet.label}: would add {len(missing)} address(es) "
                        f"for {count} account(s)."
                    )
                    would_expand += 1
                    continue
                for derived in missing:
                    WalletAddress.objects.create(
                        wallet=wallet,
                        chain=derived.chain,
                        address=derived.address,
                        derivation_path=derived.path,
                        account_index=derived.account_index,
                        is_primary=False,
                    )
                self.stdout.write(
                    f"{wallet.label}: added {len(missing)} address(es) for "
                    f"{count} account(s)."
                )
                expanded.append(wallet)
            else:
                self.stdout.write(
                    f"{wallet.label}: already covers {count} account(s)."
                )

        if options["dry_run"]:
            self.stdout.write(
                f"Dry run: {would_expand} wallet(s) would gain addresses."
            )
            return

        if not expanded:
            self.stdout.write("No addresses to check.")
            return

        summaries = check_wallets_with_retry(
            expanded,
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
        self.stdout.write(
            "Other/error    : "
            + str(
                counts.get("error", 0)
                + counts.get("checking", 0)
                + counts.get("never", 0)
            )
        )