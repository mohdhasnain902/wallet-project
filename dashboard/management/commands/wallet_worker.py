import fcntl
import os
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.models import AppConfig, RunnerState, Wallet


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

        def progress(wallet, status, error):
            if status == "checking":
                self.stdout.write(f"checking {wallet.label}...")
            elif status == "retrying":
                self.stdout.write(f"retrying {wallet.label}: {error}")
            else:
                suffix = f" — {error}" if error else ""
                self.stdout.write(f"{wallet.label}: {status}{suffix}")

        self.stdout.write(f"wallet_worker started pid={os.getpid()}")

        try:
            while True:
                state = RunnerState.get()
                if not state.is_running:
                    break

                config = AppConfig.get()
                interval = max(1, int(config.auto_check_interval_seconds))
                state.interval_seconds = interval
                state.save()
                wallets = list(Wallet.objects.all().order_by("id"))
                if not settings.CHECK_TEST_WALLETS:
                    wallets = [wallet for wallet in wallets if not wallet.is_test]
                if config.wallets_per_run:
                    wallets = wallets[: config.wallets_per_run]

                # A stopped or crashed run can leave a wallet in "checking".
                Wallet.objects.filter(last_check_status="checking").update(
                    last_check_status="retry_pending",
                    last_check_error="Previous run was stopped before finishing.",
                )

                summaries = check_wallets_with_retry(
                    wallets,
                    max_workers=config.check_max_workers,
                    task_retries=config.check_task_retries,
                    deferred_retries=config.check_deferred_retries,
                    deferred_task_retries=config.check_deferred_task_retries,
                    delay=config.check_retry_delay_seconds,
                    deferred_delay=config.check_deferred_delay_seconds,
                    progress=progress,
                )
                funded = sum(
                    1 for summary in summaries if summary["status"] == "completed_funded"
                )
                errors = sum(
                    1
                    for summary in summaries
                    if summary["status"] in ("failed", "retry_pending", "error")
                )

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
            Wallet.objects.filter(last_check_status="checking").update(
                last_check_status="retry_pending",
                last_check_error="Previous run was stopped before finishing.",
            )
            state = RunnerState.get()
            if state.pid == os.getpid():
                state.is_running = False
                state.pid = None
                state.last_run_status = "stopped"
                state.save()
            lock_file.close()
            self.stdout.write("wallet_worker stopped")