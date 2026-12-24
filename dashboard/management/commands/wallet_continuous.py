import fcntl
import os
import signal
import threading
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.checking_parallel import check_wallets_with_retry
from dashboard.derivation import derive_addresses
from dashboard.models import AppConfig, ContinuousRunnerState, Wallet, WalletAddress
from dashboard.seed_crypto import encrypt_seed, generate_seed, seed_hash


class Command(BaseCommand):
    help = (
        "Continuously generate one wallet, check it across all supported "
        "chains, then repeat until the dashboard stops it."
    )

    def handle(self, *args, **options):
        lock_path = settings.BASE_DIR / "wallet_continuous.lock"
        lock_file = open(lock_path, "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.stdout.write("Another wallet_continuous is already running.")
            return

        stop_requested = threading.Event()

        def handle_signal(signum, frame):
            stop_requested.set()

        signal.signal(signal.SIGTERM, handle_signal)
        signal.signal(signal.SIGINT, handle_signal)

        state = ContinuousRunnerState.get()
        Wallet.objects.filter(last_check_status="checking").update(
            last_check_status="retry_pending",
            last_check_error="Previous continuous run was stopped before finishing.",
        )
        state.is_running = True
        state.pid = os.getpid()
        state.current_wallet = ""
        state.last_started = timezone.now()
        state.last_heartbeat = timezone.now()
        state.last_run_status = "running"
        state.save()

        self.stdout.write(f"wallet_continuous started pid={os.getpid()}")

        try:
            while not stop_requested.is_set():
                state = ContinuousRunnerState.get()
                if not state.is_running:
                    break

                config = AppConfig.get()
                phrase = generate_seed(128)
                stamp = timezone.now().strftime("%Y%m%d-%H%M%S-%f")
                base_label = f"CONT-{stamp}-01"
                label = base_label
                suffix = 2
                while Wallet.objects.filter(label=label).exists():
                    label = f"{base_label}-R{suffix}"
                    suffix += 1

                wallet = Wallet.objects.create(
                    label=label,
                    seed_encrypted=encrypt_seed(phrase),
                    seed_hash=seed_hash(phrase),
                    is_test=False,
                    notes="Continuous wallet",
                )
                for position, derived in enumerate(derive_addresses(phrase)):
                    WalletAddress.objects.create(
                        wallet=wallet,
                        chain=derived.chain,
                        address=derived.address,
                        derivation_path=derived.path,
                        account_index=derived.account_index,
                        is_primary=(position == 0),
                    )

                state = ContinuousRunnerState.get()
                state.current_wallet = label
                state.last_heartbeat = timezone.now()
                state.save()
                self.stdout.write(f"created {label}")

                try:
                    summaries = check_wallets_with_retry(
                        [wallet],
                        max_workers=config.check_max_workers,
                        task_retries=config.check_task_retries,
                        deferred_retries=config.check_deferred_retries,
                        deferred_task_retries=config.check_deferred_task_retries,
                        delay=config.check_retry_delay_seconds,
                        deferred_delay=config.check_deferred_delay_seconds,
                    )
                    summary = summaries[0]
                    status = summary["status"]
                    error = summary["error"]
                except Exception as exc:
                    status = "failed"
                    error = f"Internal error: {exc}"

                state.wallets_created += 1
                if status in ("completed_funded", "completed_empty"):
                    state.wallets_completed += 1
                else:
                    state.wallets_failed += 1
                state.last_wallet = label
                state.last_status = status
                state.last_error = error
                state.last_run_at = timezone.now()
                state.last_heartbeat = timezone.now()
                state.save()

                self.stdout.write(
                    f"{label}: {status}" + (f" — {error}" if error else "")
                )

                if stop_requested.is_set():
                    break
                time.sleep(1)
        finally:
            Wallet.objects.filter(last_check_status="checking").update(
                last_check_status="retry_pending",
                last_check_error="Continuous checking was stopped before finishing.",
            )
            state = ContinuousRunnerState.get()
            if state.pid == os.getpid():
                state.is_running = False
                state.pid = None
                state.current_wallet = ""
                state.last_run_status = "stopped"
                state.save()
            lock_file.close()
            self.stdout.write("wallet_continuous stopped")