import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .checking import EVM_CHAINS, Checker, Row
from .models import Balance, Wallet

RETRYABLE_STATUSES = {"error", "price_missing"}

_THREAD_LOCAL = threading.local()


@dataclass
class _Task:
    key: tuple
    label: str
    address_short: str
    wa_id: int
    func: object


@dataclass
class _Result:
    key: tuple
    label: str
    address_short: str
    wa_id: int
    rows: list


def _thread_checker():
    checker = getattr(_THREAD_LOCAL, "checker", None)
    if checker is None:
        checker = Checker()
        _THREAD_LOCAL.checker = checker
    return checker


def _task_failed(rows):
    if not rows:
        return True
    return any(row.amount is None or row.status in RETRYABLE_STATUSES for row in rows)


def _build_tasks(wallet):
    tasks = []
    for wa in wallet.addresses.all():
        address_short = wa.address[:12]
        if wa.chain == "evm":
            for chain in EVM_CHAINS:
                tasks.append(
                    _Task(
                        key=("evm", wa.id, chain),
                        label=f"{chain} EVM",
                        address_short=address_short,
                        wa_id=wa.id,
                        func=lambda checker, wa=wa, chain=chain: checker._check_evm_address(
                            wa, chain
                        ),
                    )
                )
        elif wa.chain == "bitcoin":
            tasks.append(
                _Task(
                    key=("bitcoin", wa.id, ""),
                    label="Bitcoin",
                    address_short=address_short,
                    wa_id=wa.id,
                    func=lambda checker, wa=wa: checker._check_bitcoin(wa),
                )
            )
        elif wa.chain == "tron":
            tasks.append(
                _Task(
                    key=("tron", wa.id, ""),
                    label="TRON",
                    address_short=address_short,
                    wa_id=wa.id,
                    func=lambda checker, wa=wa: checker._check_tron(wa),
                )
            )
        elif wa.chain == "solana":
            tasks.append(
                _Task(
                    key=("solana", wa.id, ""),
                    label="Solana",
                    address_short=address_short,
                    wa_id=wa.id,
                    func=lambda checker, wa=wa: checker._check_solana(wa),
                )
            )
    return tasks


def _run_task(prices, task, retries, delay):
    checker = _thread_checker()
    checker.prices = prices
    last_rows = None
    attempts = retries + 1
    for attempt in range(attempts):
        try:
            rows = task.func(checker)
        except Exception:
            rows = [Row(0, "unknown", "UNKNOWN", None, "error", None)]
        if not _task_failed(rows):
            return _Result(task.key, task.label, task.address_short, task.wa_id, rows)
        last_rows = rows
        if attempt < attempts - 1:
            time.sleep(delay * (attempt + 1))
    fallback = last_rows or [Row(0, "unknown", "UNKNOWN", None, "error", None)]
    return _Result(task.key, task.label, task.address_short, task.wa_id, fallback)


def _run_tasks(tasks, prices, max_workers, retries, delay):
    results = {}
    if not tasks:
        return results
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(_run_task, prices, task, retries, delay): task
            for task in tasks
        }
        for future in as_completed(future_map):
            task = future_map[future]
            try:
                results[task.key] = future.result()
            except Exception:
                results[task.key] = _Result(
                    task.key,
                    task.label,
                    task.address_short,
                    task.wa_id,
                    [Row(0, "unknown", "UNKNOWN", None, "error", None)],
                )
    return results


def _write_rows(wallet, results):
    rows = []
    for result in results.values():
        for row in result.rows:
            row.wallet_address_id = result.wa_id
            rows.append(row)
    for row in rows:
        Balance.objects.create(
            wallet_address_id=row.wallet_address_id,
            chain=row.chain,
            asset=row.asset,
            amount=row.amount,
            usd=row.usd,
            status=row.status,
        )


def _save_results(wallet, results, status, error=""):
    with transaction.atomic():
        Balance.objects.filter(wallet_address__wallet=wallet).delete()
        _write_rows(wallet, results)
        wallet.last_check_status = status
        wallet.last_check_error = error
        wallet.last_checked_at = timezone.now()
        wallet.save(
            update_fields=[
                "last_check_status",
                "last_check_error",
                "last_checked_at",
            ]
        )


def _set_checking(wallet):
    wallet.last_check_status = "checking"
    wallet.last_check_error = ""
    wallet.save(update_fields=["last_check_status", "last_check_error"])


def _save_status(wallet, status, error=""):
    wallet.last_check_status = status
    wallet.last_check_error = error
    wallet.last_checked_at = timezone.now()
    wallet.save(
        update_fields=[
            "last_check_status",
            "last_check_error",
            "last_checked_at",
        ]
    )


def _has_errors(results):
    return any(_task_failed(result.rows) for result in results.values())


def _completed_status(results):
    has_funds = any(
        row.amount is not None and row.amount > 0
        for result in results.values()
        for row in result.rows
    )
    return "completed_funded" if has_funds else "completed_empty"


def _error_summary(results):
    parts = []
    for result in results.values():
        bad = [
            row
            for row in result.rows
            if row.amount is None or row.status in RETRYABLE_STATUSES
        ]
        if not bad:
            continue
        labels = []
        for row in bad:
            if row.status == "price_missing":
                labels.append(f"{row.asset} price unavailable")
            else:
                labels.append(row.asset or "unknown")
        unique = list(dict.fromkeys(labels))
        parts.append(
            f"{result.label} {result.address_short} ({', '.join(unique)})"
        )
    return "; ".join(list(dict.fromkeys(parts)))[:2000]


def _retry_failed_tasks(wallet, prices, previous_results, max_workers, retries, delay):
    tasks = _build_tasks(wallet)
    failed_keys = {
        key for key, result in previous_results.items() if _task_failed(result.rows)
    }
    if not failed_keys:
        return previous_results
    selected = [task for task in tasks if task.key in failed_keys]
    retry_results = _run_tasks(selected, prices, max_workers, retries, delay)
    merged = dict(previous_results)
    merged.update(retry_results)
    return merged


def check_wallets_with_retry(
    wallets,
    max_workers=None,
    task_retries=None,
    deferred_retries=None,
    deferred_task_retries=None,
    delay=None,
    deferred_delay=None,
    progress=None,
):
    """
    Check wallets one at a time. Networks inside a wallet run concurrently.

    Phase 1 processes every wallet with immediate per-network retries. Wallets
    with remaining errors are saved as retry_pending. Phase 2 goes back over
    those wallets after all other wallets are done and retries only the failed
    network checks. Wallets that still fail are saved as failed with the error
    summary in last_check_error.
    """
    max_workers = max_workers or getattr(settings, "CHECK_MAX_WORKERS", 6)
    task_retries = (
        task_retries
        if task_retries is not None
        else getattr(settings, "CHECK_TASK_RETRIES", 2)
    )
    deferred_retries = (
        deferred_retries
        if deferred_retries is not None
        else getattr(settings, "CHECK_DEFERRED_RETRIES", 2)
    )
    deferred_task_retries = (
        deferred_task_retries
        if deferred_task_retries is not None
        else getattr(settings, "CHECK_DEFERRED_TASK_RETRIES", 1)
    )
    delay = (
        delay
        if delay is not None
        else getattr(settings, "CHECK_RETRY_DELAY_SECONDS", 2)
    )
    deferred_delay = (
        deferred_delay
        if deferred_delay is not None
        else getattr(settings, "CHECK_DEFERRED_DELAY_SECONDS", 5)
    )

    checker = Checker()
    checker.fetch_prices()
    prices = checker.prices

    wallets = list(wallets)
    summaries = {}
    pending = {}

    if not prices:
        for wallet in wallets:
            _save_status(
                wallet,
                "failed",
                "Price feed unavailable; balances were not checked.",
            )
            summaries[wallet.id] = {
                "wallet": wallet,
                "status": "failed",
                "error": wallet.last_check_error,
                "results": {},
            }
            if progress:
                progress(wallet, "failed", wallet.last_check_error)
        return list(summaries.values())

    for wallet in wallets:
        if not wallet.addresses.exists():
            _save_status(wallet, "failed", "No addresses derived for this wallet.")
            summaries[wallet.id] = {
                "wallet": wallet,
                "status": "failed",
                "error": wallet.last_check_error,
                "results": {},
            }
            if progress:
                progress(wallet, "failed", wallet.last_check_error)
            continue

        _set_checking(wallet)
        if progress:
            progress(wallet, "checking", "")
        try:
            results = _run_tasks(
                _build_tasks(wallet),
                prices,
                max_workers,
                task_retries,
                delay,
            )
            if _has_errors(results):
                _save_results(
                    wallet,
                    results,
                    "retry_pending",
                    _error_summary(results),
                )
                pending[wallet.id] = (wallet, results)
            else:
                _save_results(
                    wallet,
                    results,
                    _completed_status(results),
                    "",
                )
        except Exception as exc:
            _save_status(wallet, "failed", f"Internal error: {exc}")
            summaries[wallet.id] = {
                "wallet": wallet,
                "status": "failed",
                "error": wallet.last_check_error,
                "results": {},
            }
            if progress:
                progress(wallet, "failed", wallet.last_check_error)
            continue

        summaries[wallet.id] = {
            "wallet": wallet,
            "status": wallet.last_check_status,
            "error": wallet.last_check_error,
            "results": results,
        }
        if progress:
            progress(wallet, wallet.last_check_status, wallet.last_check_error)

    for round_index in range(deferred_retries):
        if not pending:
            break
        if round_index > 0 and deferred_delay:
            time.sleep(deferred_delay)

        next_pending = {}
        for wallet_id, (wallet, results) in pending.items():
            if progress:
                progress(wallet, "retrying", wallet.last_check_error)
            try:
                updated = _retry_failed_tasks(
                    wallet,
                    prices,
                    results,
                    max_workers,
                    deferred_task_retries,
                    delay,
                )
                if _has_errors(updated):
                    _save_results(
                        wallet,
                        updated,
                        "retry_pending",
                        _error_summary(updated),
                    )
                    next_pending[wallet.id] = (wallet, updated)
                else:
                    _save_results(
                        wallet,
                        updated,
                        _completed_status(updated),
                        "",
                    )
            except Exception as exc:
                _save_status(
                    wallet,
                    "failed",
                    f"Internal error during retry: {exc}",
                )
                summaries[wallet.id] = {
                    "wallet": wallet,
                    "status": "failed",
                    "error": wallet.last_check_error,
                    "results": {},
                }
                continue

            summaries[wallet.id] = {
                "wallet": wallet,
                "status": wallet.last_check_status,
                "error": wallet.last_check_error,
                "results": updated,
            }
            if progress:
                progress(
                    wallet,
                    wallet.last_check_status,
                    wallet.last_check_error,
                )

        pending = next_pending

    for wallet_id, (wallet, results) in pending.items():
        _save_results(wallet, results, "failed", _error_summary(results))
        summaries[wallet.id] = {
            "wallet": wallet,
            "status": "failed",
            "error": wallet.last_check_error,
            "results": results,
        }
        if progress:
            progress(wallet, "failed", wallet.last_check_error)

    return list(summaries.values())