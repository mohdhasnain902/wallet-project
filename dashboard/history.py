from django.utils import timezone

from .models import BalanceHistory


def record_history(wallet, rows):
    """Append history rows only for positions that changed.

    The latest row per wallet address/chain/asset is compared with the new
    row. Unchanged positions are not repeated, so the history stays a change
    log instead of growing with every 15-minute check.
    """
    latest = {}
    for row in BalanceHistory.objects.filter(
        wallet_address__wallet=wallet
    ).only(
        "id",
        "wallet_address_id",
        "chain",
        "asset",
        "amount",
        "usd",
        "status",
    ):
        latest[
            (row.wallet_address_id, row.chain, row.asset)
        ] = row

    captured_at = timezone.now()
    created = 0
    for row in rows:
        key = (row.wallet_address_id, row.chain, row.asset)
        old = latest.get(key)
        if (
            old is not None
            and old.amount == row.amount
            and old.usd == row.usd
            and old.status == row.status
        ):
            continue
        BalanceHistory.objects.create(
            wallet_address_id=row.wallet_address_id,
            chain=row.chain,
            asset=row.asset,
            amount=row.amount,
            usd=row.usd,
            status=row.status,
            captured_at=captured_at,
        )
        created += 1
    return created