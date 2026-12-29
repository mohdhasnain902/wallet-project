import csv
import os
import signal
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .checking_parallel import check_wallets_with_retry
from .derivation import derive_addresses
from .forms import AppConfigForm
from .imports import detect_csv_kind, import_address_csv, import_seed_csv
from .wallet_core import NATIVE_SYMBOLS, display_decimals
from .models import (
    AppConfig,
    Balance,
    BalanceHistory,
    ContinuousRunnerState,
    RunnerState,
    Wallet,
    WalletAddress,
)
from .seed_crypto import (
    decrypt_seed,
    encrypt_seed,
    generate_seed_alternating,
    seed_hash,
)
from .verification import verify_wallets

staff_required = user_passes_test(
    lambda user: user.is_staff,
    login_url="/admin/login/",
)


def _pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# USD value at or above which a funded wallet counts as "worth moving";
# anything with crypto below this is grouped as "dust".
WORTH_MOVING_USD = Decimal("10")


def _status_label(status):
    return {
        "funded": "Funded",
        "empty": "Empty",
        "partial": "Partial",
        "never": "Not checked",
        "error": "Error",
        "checking": "Checking",
        "retry_pending": "Retry pending",
        "completed_funded": "Completed · funded",
        "completed_empty": "Completed · empty",
        "failed": "Failed",
    }.get(status, status.replace("_", " ").title())


def _status_class(status):
    return {
        "funded": "ok",
        "empty": "muted",
        "partial": "warn",
        "never": "muted",
        "error": "error",
        "checking": "warn",
        "retry_pending": "warn",
        "completed_funded": "ok",
        "completed_empty": "muted",
        "failed": "error",
    }.get(status, "muted")


def _csv_text(value):
    """Neutralize CSV formula injection for text cells."""
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _display_amount(amount, asset):
    if amount is None:
        return "-"
    decimals = display_decimals(asset)
    text = f"{amount:,.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _build_rows(wallets_qs=None):
    if wallets_qs is None:
        wallets_qs = Wallet.objects.all()
    wallets = list(wallets_qs.order_by("-created_at"))
    rows = []
    for wallet in wallets:
        balances = list(
            Balance.objects.filter(wallet_address__wallet=wallet).select_related(
                "wallet_address"
            )
        )
        grouped = {}
        error_count = 0
        for balance in balances:
            if balance.amount is None or balance.status == "error":
                error_count += 1
                continue
            key = (balance.chain, balance.asset)
            item = grouped.get(key)
            if item is None:
                item = {
                    "chain": balance.chain,
                    "asset": balance.asset,
                    "asset_display": (
                        NATIVE_SYMBOLS.get(balance.chain, balance.asset)
                        if balance.asset == "native"
                        else balance.asset
                    ),
                    "amount": Decimal("0"),
                    "usd": Decimal("0"),
                    "has_price": False,
                    "status": balance.status,
                    "addresses": 0,
                }
                grouped[key] = item
            item["amount"] += balance.amount
            if balance.usd is not None:
                item["usd"] += balance.usd
                item["has_price"] = True
            item["addresses"] += 1
            if balance.status != "ok":
                item["status"] = balance.status

        holdings = list(grouped.values())
        for item in holdings:
            item["display_amount"] = _display_amount(item["amount"], item["asset"])
            item["usd_display"] = (
                f"${item['usd']:,.2f}" if item["has_price"] else "—"
            )
        holdings.sort(
            key=lambda item: (
                not item["has_price"],
                -item["usd"],
                -item["amount"],
                item["chain"],
                item["asset"],
            )
        )
        nonzero = [item for item in holdings if item["amount"] > 0]
        zeros = [item for item in holdings if item["amount"] == 0]
        missing_price = sum(
            1
            for item in holdings
            if item["amount"] > 0 and not item["has_price"]
        )
        total_usd = sum((item["usd"] for item in holdings if item["has_price"]), Decimal("0"))

        rows.append(
            {
                "wallet": wallet,
                "status_label": _status_label(wallet.last_check_status),
                "status_class": _status_class(wallet.last_check_status),
                "last_checked_display": (
                    wallet.last_checked_at.strftime("%Y-%m-%d %H:%M UTC")
                    if wallet.last_checked_at
                    else "—"
                ),
                "total_usd": total_usd,
                "total_usd_display": f"${total_usd:,.2f}",
                "holdings": nonzero,
                "zero_holdings": zeros,
                "zero_count": len(zeros),
                "error_count": error_count,
                "missing_price": missing_price,
                "last_check_error": wallet.last_check_error,
                "seed_hash_short": wallet.seed_hash[:10] if wallet.seed_hash else "—",
            }
        )

    rows.sort(
        key=lambda row: (
            -(row["total_usd"] > 0),
            -row["total_usd"],
            row["wallet"].label.lower(),
        )
    )
    return rows


def _group_funded(rows):
    """Group funded wallets by value: worth-moving (>= $10) vs dust.

    Within each group, chains are broken out with per-chain totals and counts.
    """
    groups = {
        "worth_moving": [],
        "dust": [],
    }
    for row in rows:
        if row["total_usd"] > 0:
            groups["worth_moving" if row["total_usd"] >= WORTH_MOVING_USD else "dust"].append(row)

    result = []
    for key, label, description in (
        (
            "worth_moving",
            "Worth moving",
            f"Funded wallets valued at ${WORTH_MOVING_USD:,.0f} or more — these are the ones worth sweeping into your own wallet.",
        ),
        (
            "dust",
            "Dust",
            "Funded wallets under $10 — small balances, still yours to claim.",
        ),
    ):
        wallets = groups[key]
        chain_totals = {}
        for row in wallets:
            for item in row["holdings"]:
                entry = chain_totals.setdefault(
                    item["chain"],
                    {"chain": item["chain"], "total_usd": Decimal("0"), "positions": 0},
                )
                if item["has_price"]:
                    entry["total_usd"] += item["usd"]
                entry["positions"] += 1
        chains = sorted(
            chain_totals.values(), key=lambda item: item["total_usd"], reverse=True
        )
        for item in chains:
            item["total_usd_display"] = f"${item['total_usd']:,.2f}"
        result.append(
            {
                "key": key,
                "label": label,
                "description": description,
                "wallets": wallets,
                "wallet_count": len(wallets),
                "group_total": sum((row["total_usd"] for row in wallets), Decimal("0")),
                "chains": chains,
            }
        )
    return result


@staff_required
def dashboard_view(request):
    state = RunnerState.get()
    config = AppConfig.get()
    continuous_state = ContinuousRunnerState.get()
    continuous_alive = continuous_state.is_running and _pid_alive(
        continuous_state.pid
    )
    continuous_heartbeat_age = (
        int((timezone.now() - continuous_state.last_heartbeat).total_seconds())
        if continuous_state.last_heartbeat
        else None
    )
    continuous_stale = (
        continuous_state.is_running
        and continuous_heartbeat_age is not None
        and continuous_heartbeat_age > 300
    )
    include_samples = request.GET.get("include_samples") == "1"
    wallets_qs = Wallet.objects.all()
    if not include_samples:
        wallets_qs = wallets_qs.filter(is_test=False)
    all_rows = _build_rows(wallets_qs)
    paginator = Paginator(all_rows, max(1, int(config.wallet_page_size)))
    page_obj = paginator.get_page(request.GET.get("page"))

    funded_count = sum(1 for row in all_rows if row["total_usd"] > 0)
    never_count = sum(
        1
        for row in all_rows
        if row["wallet"].last_check_status == "never"
    )
    completed_count = sum(
        1
        for row in all_rows
        if row["wallet"].last_check_status.startswith("completed_")
    )
    failed_count = sum(
        1
        for row in all_rows
        if row["wallet"].last_check_status == "failed"
    )
    retry_count = sum(
        1
        for row in all_rows
        if row["wallet"].last_check_status == "retry_pending"
    )
    checking_count = sum(
        1
        for row in all_rows
        if row["wallet"].last_check_status == "checking"
    )
    grand_total = sum((row["total_usd"] for row in all_rows), Decimal("0"))

    funded_groups = _group_funded(all_rows)
    worth_moving_count = funded_groups[0]["wallet_count"]
    dust_count = funded_groups[1]["wallet_count"]

    chain_totals_map = {}
    for row in all_rows:
        for item in row["holdings"] + row["zero_holdings"]:
            entry = chain_totals_map.setdefault(
                item["chain"],
                {
                    "chain": item["chain"],
                    "total_usd": Decimal("0"),
                    "positions": 0,
                    "funded_positions": 0,
                },
            )
            if item["has_price"]:
                entry["total_usd"] += item["usd"]
            entry["positions"] += 1
            if item["amount"] > 0:
                entry["funded_positions"] += 1
    chain_totals = sorted(
        chain_totals_map.values(),
        key=lambda item: item["total_usd"],
        reverse=True,
    )
    for item in chain_totals:
        item["total_usd_display"] = f"${item['total_usd']:,.2f}"

    heartbeat_age = None
    if state.last_heartbeat:
        heartbeat_age = int(
            (timezone.now() - state.last_heartbeat).total_seconds()
        )
    runner_alive = state.is_running and _pid_alive(state.pid)
    heartbeat_stale = (
        runner_alive
        and heartbeat_age is not None
        and heartbeat_age > max(60, state.interval_seconds * 2)
    )

    context = {
        "state": state,
        "runner_alive": runner_alive,
        "continuous_state": continuous_state,
        "continuous_alive": continuous_alive,
        "continuous_stale": continuous_stale,
        "heartbeat_age": heartbeat_age,
        "heartbeat_stale": heartbeat_stale,
        "rows": page_obj,
        "page_obj": page_obj,
        "total_wallets": len(all_rows),
        "funded_count": funded_count,
        "never_count": never_count,
        "completed_count": completed_count,
        "failed_count": failed_count,
        "retry_count": retry_count,
        "checking_count": checking_count,
        "generated_count": Wallet.objects.filter(notes="Generated wallet").count(),
        "include_samples": include_samples,
        "hidden_count": Wallet.objects.filter(is_test=True).count(),
        "page_prefix": "include_samples=1&" if include_samples else "",
        "grand_total": grand_total,
        "grand_total_display": f"${grand_total:,.2f}",
        "chain_totals": chain_totals,
        "funded_groups": funded_groups,
        "worth_moving_count": worth_moving_count,
        "dust_count": dust_count,
        "worth_moving_threshold": WORTH_MOVING_USD,
        "generation_limit": config.generation_limit,
        "max_generation": config.generation_limit,
    }
    return render(request, "dashboard/dashboard.html", context)


@staff_required
def history_view(request):
    qs = BalanceHistory.objects.select_related("wallet_address__wallet")
    wallet_id = request.GET.get("wallet", "").strip()
    chain = request.GET.get("chain", "").strip()
    asset = request.GET.get("asset", "").strip()

    if wallet_id.isdigit():
        qs = qs.filter(wallet_address__wallet__id=int(wallet_id))
    if chain:
        qs = qs.filter(chain=chain)
    if asset:
        qs = qs.filter(asset=asset)

    paginator = Paginator(qs, 100)
    page_obj = paginator.get_page(request.GET.get("page"))
    entries = []
    for row in page_obj:
        entries.append(
            {
                "captured_display": row.captured_at.strftime(
                    "%Y-%m-%d %H:%M UTC"
                ),
                "wallet": row.wallet_address.wallet,
                "chain": row.chain,
                "asset": row.asset,
                "amount_display": _display_amount(row.amount, row.asset),
                "usd_display": (
                    f"${row.usd:,.2f}" if row.usd is not None else "—"
                ),
                "status": row.status,
            }
        )

    params = request.GET.copy()
    params.pop("page", None)
    query_string = params.urlencode()
    page_prefix = f"{query_string}&" if query_string else ""

    context = {
        "entries": entries,
        "page_obj": page_obj,
        "page_prefix": page_prefix,
        "wallets": Wallet.objects.order_by("label"),
        "chains": list(
            qs.values_list("chain", flat=True).distinct().order_by("chain")
        ),
        "assets": list(
            qs.values_list("asset", flat=True).distinct().order_by("asset")[:300]
        ),
        "filters": {
            "wallet": wallet_id,
            "chain": chain,
            "asset": asset,
        },
        "total_entries": paginator.count,
    }
    return render(request, "dashboard/history.html", context)


@staff_required
def export_csv(request):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    filename = f"wallet-balances-{timezone.now():%Y%m%d-%H%M%S}.csv"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "wallet",
            "watch_only",
            "chain",
            "asset",
            "amount",
            "usd",
            "status",
            "last_checked_at",
        ]
    )
    balances = Balance.objects.select_related("wallet_address__wallet").order_by(
        "wallet_address__wallet__label",
        "chain",
        "asset",
    )
    for balance in balances:
        wallet = balance.wallet_address.wallet
        writer.writerow(
            [
                _csv_text(wallet.label),
                "yes" if wallet.is_watch_only else "no",
                _csv_text(balance.chain),
                _csv_text(balance.asset),
                "" if balance.amount is None else f"{balance.amount:.18f}",
                "" if balance.usd is None else f"{balance.usd:.2f}",
                balance.status,
                (
                    wallet.last_checked_at.strftime("%Y-%m-%d %H:%M:%S UTC")
                    if wallet.last_checked_at
                    else ""
                ),
            ]
        )
    return response


@staff_required
def import_csv(request):
    if request.method == "POST":
        uploaded = request.FILES.get("csv_file")
        if not uploaded:
            messages.error(request, "Choose a CSV file first.")
            return render(request, "dashboard/upload.html")
        if uploaded.size > 2 * 1024 * 1024:
            messages.error(request, "CSV is too large (2 MB limit).")
            return render(request, "dashboard/upload.html")

        try:
            text = uploaded.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.error(request, "CSV must be UTF-8 text.")
            return render(request, "dashboard/upload.html")

        do_check = request.POST.get("do_check") == "on"
        kind = detect_csv_kind(text)
        try:
            if kind == "seed":
                result = import_seed_csv(text, do_check=do_check)
            elif kind == "address":
                result = import_address_csv(text, do_check=do_check)
            else:
                raise ValueError(
                    "CSV needs a seed phrase column, or chain and address columns."
                )
        except Exception as exc:
            messages.error(request, str(exc))
            return render(request, "dashboard/upload.html")

        return render(
            request,
            "dashboard/upload.html",
            {"result": result, "filename": uploaded.name},
        )

    return render(request, "dashboard/upload.html")


@staff_required
def start_checking(request):
    state = RunnerState.get()
    if state.is_running and _pid_alive(state.pid):
        messages.info(request, "Automatic checking is already running.")
        return redirect("dashboard:dashboard")

    if state.pid and not _pid_alive(state.pid):
        state.pid = None

    log_path = Path(settings.BASE_DIR) / "wallet_worker.log"
    try:
        with open(log_path, "a", encoding="utf-8") as log_handle:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(Path(settings.BASE_DIR) / "manage.py"),
                    "wallet_worker",
                ],
                cwd=settings.BASE_DIR,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except Exception as exc:
        messages.error(request, f"Could not start the checker: {exc}")
        return redirect("dashboard:dashboard")

    state.is_running = True
    state.pid = process.pid
    state.last_started = timezone.now()
    state.last_heartbeat = timezone.now()
    state.last_run_status = "starting"
    state.save()

    time.sleep(1)
    if process.poll() is not None:
        state.is_running = False
        state.pid = None
        state.last_run_status = f"exited with code {process.returncode}"
        state.save()
        messages.error(
            request,
            "The checker exited immediately. See wallet_worker.log for details.",
        )
    else:
        messages.success(request, "Automatic checking started.")
    return redirect("dashboard:dashboard")


@staff_required
def stop_checking(request):
    state = RunnerState.get()
    pid = state.pid
    if pid and _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.25)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    state.is_running = False
    state.pid = None
    state.last_run_status = "stopped"
    Wallet.objects.filter(last_check_status="checking").update(
        last_check_status="retry_pending",
        last_check_error="Checking was stopped before finishing.",
    )
    state.save()
    messages.success(request, "Automatic checking stopped.")
    return redirect("dashboard:dashboard")


@staff_required
def start_continuous(request):
    state = ContinuousRunnerState.get()
    if state.is_running and _pid_alive(state.pid):
        if state.stop_requested:
            messages.info(
                request,
                "Continuous is finishing existing wallets. Wait for it to stop before starting a new run.",
            )
        else:
            messages.info(request, "Continuous checking is already running.")
        return redirect("dashboard:dashboard")

    # Clear stale/stopped state before starting a new run.
    state.is_running = False
    state.pid = None
    state.stop_requested = False
    state.current_wallet = ""
    state.last_run_status = "idle"
    state.save()

    log_path = Path(settings.BASE_DIR) / "wallet_continuous.log"
    try:
        with open(log_path, "a", encoding="utf-8") as log_handle:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(Path(settings.BASE_DIR) / "manage.py"),
                    "wallet_continuous",
                ],
                cwd=settings.BASE_DIR,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except Exception as exc:
        messages.error(request, f"Could not start continuous checking: {exc}")
        return redirect("dashboard:dashboard")

    state.is_running = True
    state.pid = process.pid
    state.current_wallet = ""
    state.stop_requested = False
    state.last_started = timezone.now()
    state.last_heartbeat = timezone.now()
    state.last_run_status = "starting"
    state.save()

    time.sleep(1)
    if process.poll() is not None:
        state.is_running = False
        state.pid = None
        state.last_run_status = f"exited with code {process.returncode}"
        state.save()
        messages.error(
            request,
            "Continuous checking exited immediately. See wallet_continuous.log.",
        )
    else:
        messages.success(request, "Continuous checking started.")
    return redirect("dashboard:dashboard")


@staff_required
def stop_continuous(request):
    state = ContinuousRunnerState.get()
    if state.is_running and _pid_alive(state.pid):
        if not state.stop_requested:
            state.stop_requested = True
            state.last_run_status = "finishing"
            state.save()
            messages.success(
                request,
                "Stop requested: no new wallets will be created. The runner will finish the current wallet and check the remaining unfinished wallets, then stop.",
            )
        else:
            messages.info(request, "Continuous is already finishing existing wallets.")
    else:
        if state.is_running or state.stop_requested:
            state.is_running = False
            state.pid = None
            state.stop_requested = False
            state.current_wallet = ""
            state.last_run_status = "idle"
            state.save()
        messages.info(request, "Continuous checking is not running.")
    return redirect("dashboard:dashboard")


@staff_required
def verify_wallets_view(request):
    ok, bad = verify_wallets()
    if bad:
        details = "; ".join(
            f"{item['label']}: {', '.join(item['reasons'])}" for item in bad[:5]
        )
        if len(bad) > 5:
            details += f" ... and {len(bad) - 5} more"
        messages.error(
            request,
            f"Wallet verification failed for {len(bad)} wallet(s): {details}",
        )
    else:
        messages.success(
            request,
            f"Verified {ok} wallet(s): real BIP39 seeds and matching addresses.",
        )
    return redirect("dashboard:dashboard")


@staff_required
def generate_seeds(request):
    config = AppConfig.get()
    default_count = config.generation_limit
    max_count = config.generation_limit
    if max_count < 1:
        messages.error(
            request,
            "Generation limit must be at least 1. Update it on the Settings page.",
        )
        return render(
            request,
            "dashboard/generate.html",
            {
                "default_count": 1,
                "max_count": 1,
                "recent": Wallet.objects.filter(notes="Generated wallet")
                .order_by("-created_at")[:5],
            },
        )
    if request.method == "POST":
        try:
            count = int(request.POST.get("count", ""))
        except (TypeError, ValueError):
            count = 0
        if not 1 <= count <= max_count:
            messages.error(
                request,
                f"Choose between 1 and {max_count} seed phrases.",
            )
            return render(
                request,
                "dashboard/generate.html",
                {"default_count": default_count, "max_count": max_count},
            )

        stamp = timezone.now().strftime("%Y%m%d-%H%M%S-%f")
        created = []
        for index in range(1, count + 1):
            # Alternate 12-word and 24-word seeds across the batch.
            phrase = generate_seed_alternating(index - 1)
            wallet = Wallet.objects.create(
                label=f"GEN-{stamp}-{index:02d}",
                seed_encrypted=encrypt_seed(phrase),
                seed_hash=seed_hash(phrase),
                is_test=False,
                notes="Generated wallet",
            )
            for derived in derive_addresses(phrase, config.account_scan_count):
                WalletAddress.objects.get_or_create(
                    wallet=wallet,
                    chain=derived.chain,
                    address=derived.address,
                    defaults={
                        "derivation_path": derived.path,
                        "account_index": derived.account_index,
                    },
                )
            created.append(wallet)

        summaries = check_wallets_with_retry(
            created,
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
        completed = counts.get("completed_funded", 0) + counts.get(
            "completed_empty", 0
        )
        failed = counts.get("failed", 0)
        retrying = counts.get("retry_pending", 0)
        if failed or retrying:
            messages.warning(
                request,
                f"Generated {len(created)} wallet(s): {completed} completed, "
                f"{failed} failed, {retrying} retry pending. "
                "Check the dashboard for details.",
            )
        else:
            messages.success(
                request,
                f"Generated and checked {len(created)} wallet(s). "
                "Use Reveal seed to view a phrase.",
            )
        return redirect("dashboard:dashboard")

    recent = Wallet.objects.filter(notes="Generated wallet").order_by("-created_at")[:5]
    return render(
        request,
        "dashboard/generate.html",
        {
            "default_count": default_count,
            "max_count": max_count,
            "recent": recent,
        },
    )


@staff_required
def config_view(request):
    config = AppConfig.get()
    if request.method == "POST":
        form = AppConfigForm(request.POST, instance=config)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                "Settings saved. New checks will use these values; "
                "a running check pass finishes with the values it started with.",
            )
            return redirect("dashboard:config")
        messages.error(request, "Please fix the errors below.")
    else:
        form = AppConfigForm(instance=config)
    return render(request, "dashboard/config.html", {"form": form, "config": config})


@staff_required
def reveal_seed(request, pk):
    wallet = get_object_or_404(Wallet, pk=pk)
    seed = ""
    if request.method == "POST" and request.POST.get("confirm") == "1":
        if wallet.seed_encrypted:
            seed = decrypt_seed(wallet.seed_encrypted)
    response = render(
        request,
        "dashboard/reveal.html",
        {"wallet": wallet, "seed": seed, "confirmed": bool(seed)},
    )
    response["Cache-Control"] = "no-store"
    return response