import sys

from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.derivation import derive_addresses
from dashboard.models import AppConfig, Wallet, WalletAddress
from dashboard.seed_crypto import (
    encrypt_seed,
    generate_seed,
    is_valid_mnemonic,
    seed_hash,
)
from dashboard.verification import KNOWN_TEST_VECTORS, normalize_seed


class Command(BaseCommand):
    help = (
        "Generate real 12-word wallets, derive their addresses, check every "
        "supported chain, and store the results."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--count",
            type=int,
            default=None,
            help=(
                "Number of wallets to generate. Defaults to the app generation "
                "limit. There is no maximum."
            ),
        )

    def handle(self, *args, **options):
        config = AppConfig.get()
        count = (
            options["count"]
            if options["count"] is not None
            else config.generation_limit
        )
        if count < 1:
            self.stderr.write("Count must be at least 1.")
            sys.exit(1)

        created = []
        for index in range(1, count + 1):
            phrase = generate_seed(128)
            normalized = normalize_seed(phrase)
            if not is_valid_mnemonic(normalized) or normalized in KNOWN_TEST_VECTORS:
                self.stderr.write(
                    f"Refused wallet {index}: generated phrase failed real-wallet validation."
                )
                sys.exit(1)

            stamp = timezone.now().strftime("%Y%m%d-%H%M%S-%f")
            base_label = f"GEN-{stamp}-{index:02d}"
            label = base_label
            suffix = 2
            while Wallet.objects.filter(label=label).exists():
                label = f"{base_label}-R{suffix}"
                suffix += 1

            wallet = Wallet.objects.create(
                label=label,
                seed_encrypted=encrypt_seed(normalized),
                seed_hash=seed_hash(normalized),
                is_test=False,
                notes="Generated wallet",
            )
            for position, derived in enumerate(
                derive_addresses(normalized, config.account_scan_count)
            ):
                WalletAddress.objects.create(
                    wallet=wallet,
                    chain=derived.chain,
                    address=derived.address,
                    derivation_path=derived.path,
                    account_index=derived.account_index,
                    is_primary=(position == 0),
                )
            created.append(wallet)
            self.stdout.write(f"Generated {wallet.label}")

        summaries = check_wallets_with_retry(
            created,
            max_workers=config.check_max_workers,
            task_retries=config.check_task_retries,
            deferred_retries=config.check_deferred_retries,
            deferred_task_retries=config.check_deferred_task_retries,
            delay=config.check_retry_delay_seconds,
            deferred_delay=config.check_deferred_delay_seconds,
        )
        status_by_id = {
            summary["wallet"].id: summary["status"] for summary in summaries
        }

        self.stdout.write("\n" + "=" * 80)
        self.stdout.write("REAL WALLET RESULTS")
        self.stdout.write("=" * 80)
        for wallet in created:
            self.stdout.write(
                f"\n{wallet.label} -> {status_by_id.get(wallet.id, 'unknown')}"
            )
        self.stdout.write(
            f"\nGenerated and checked {len(created)} real wallet(s)."
        )
        self.stdout.write(
            "Seeds are stored encrypted. Use Reveal seed in the dashboard or admin."
        )