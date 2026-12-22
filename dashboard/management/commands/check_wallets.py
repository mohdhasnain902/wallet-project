from django.core.management.base import BaseCommand

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.models import AppConfig, Balance, Wallet


class Command(BaseCommand):
    help = "Check every wallet (or all non-test wallets) and refresh balances."

    def add_arguments(self, parser):
        parser.add_argument(
            "--include-test",
            action="store_true",
            help="Include wallets marked as test wallets",
        )

    def handle(self, *args, **options):
        wallets = Wallet.objects.all()
        if not options["include_test"]:
            wallets = wallets.filter(is_test=False)

        config = AppConfig.get()
        summaries = check_wallets_with_retry(
            list(wallets),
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
            self.stdout.write(f"{summary['wallet'].label}: {summary['status']}")
            if summary["error"]:
                self.stdout.write(f"  {summary['error']}")

        completed = counts.get("completed_funded", 0) + counts.get(
            "completed_empty", 0
        )
        self.stdout.write("\n" + "=" * 60)
        self.stdout.write(f"Wallets checked: {len(summaries)}")
        self.stdout.write(f"Completed      : {completed}")
        self.stdout.write(f"Failed         : {counts.get('failed', 0)}")
        self.stdout.write(f"Retry pending  : {counts.get('retry_pending', 0)}")
        self.stdout.write(
            "Other/error    : "
            + str(
                counts.get("error", 0)
                + counts.get("checking", 0)
                + counts.get("never", 0)
            )
        )