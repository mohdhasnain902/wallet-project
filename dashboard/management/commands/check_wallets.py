from django.core.management.base import BaseCommand

from dashboard.checking import Checker
from dashboard.models import Balance, Wallet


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

        checker = Checker()
        checker.fetch_prices()

        total = 0
        funded = 0
        partial = 0
        for wallet in wallets:
            checker.check_wallet(wallet)
            total += 1
            if wallet.last_check_status == "funded":
                funded += 1
            elif wallet.last_check_status == "partial":
                partial += 1
            self.stdout.write(
                f"{wallet.label}: {wallet.last_check_status}"
            )

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write(f"Wallets checked: {total}")
        self.stdout.write(f"With funds     : {funded}")
        self.stdout.write(f"Partial        : {partial}")