import sys

from django.core.management.base import BaseCommand

from dashboard.verification import verify_wallets


class Command(BaseCommand):
    help = (
        "Verify every wallet's decrypted seed is a real BIP39 mnemonic, "
        "is not a known test vector, and derives the stored addresses."
    )

    def handle(self, *args, **options):
        ok, bad = verify_wallets()

        for item in bad:
            self.stderr.write(f"FAIL {item['label']}: " + "; ".join(item["reasons"]))

        self.stdout.write(f"Verified {ok} wallet(s); {len(bad)} failed.")

        if bad:
            self.stderr.write("Some wallets are not valid real wallets.")
            sys.exit(1)