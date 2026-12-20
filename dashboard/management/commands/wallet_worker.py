import fcntl
import os
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.checking import Checker
from dashboard.models import RunnerState, Wallet


class Command(BaseCommand):
    help = "Run automatic wallet balance checks until the dashboard is stopped."

    def handle(self, *args, **options):
        lock_path = settings.BASE_DIR / "wallet_worker.lock"
        lock_file = open(lock_path, "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.stdout.write("Another wallet_worker is already running.")
            return

        state = RunnerState.get()
        state.is_running = True
        state.pid = os.getpid()
        state.last_started = timezone.now()
        state.last_heartbeat = timezone.now()
        state.save()

        checker = Checker()
        checker.fetch_prices()
        self.stdout.write(f"wallet_worker started pid={os.getpid()}")

        try:
            while True:
                state = RunnerState.get()
                if not state.is_running:
                    break

                interval = max(
                    60,
                    int(state.interval_seconds or settings.AUTO_CHECK_INTERVAL_SECONDS),
                )
                wallets = list(Wallet.objects.all().order_by("id"))
                if not settings.CHECK_TEST_WALLETS:
                    wallets = [wallet for wallet in wallets if not wallet.is_test]

                checker.fetch_prices()
                funded = 0
                errors = 0

                for wallet in wallets:
                    try:
                        checker.check_wallet(wallet)
                        if wallet.last_check_status == "funded":
                            funded += 1
                        if wallet.last_check_status == "error":
                            errors += 1
                    except Exception as exc:
                        errors += 1
                        wallet.last_check_status = "error"
                        wallet.save(update_fields=["last_check_status"])
                        self.stderr.write(f"{wallet.label}: {exc}")

                state = RunnerState.get()
                state.last_run_at = timezone.now()
                state.last_heartbeat = timezone.now()
                state.wallets_checked = len(wallets)
                state.wallets_funded = funded
                state.wallets_with_errors = errors
                state.last_run_status = "OK" if errors == 0 else f"{errors} error(s)"
                state.save()

                self.stdout.write(
                    f"run complete: wallets={len(wallets)} funded={funded} errors={errors}"
                )

                deadline = time.monotonic() + interval
                while time.monotonic() < deadline:
                    current = RunnerState.get()
                    if not current.is_running:
                        break
                    time.sleep(min(5, max(0, deadline - time.monotonic())))
        finally:
            state = RunnerState.get()
            if state.pid == os.getpid():
                state.is_running = False
                state.pid = None
                state.last_run_status = "stopped"
                state.save()
            lock_file.close()
            self.stdout.write("wallet_worker stopped")