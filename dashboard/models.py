from django.db import models


class Wallet(models.Model):
    label = models.CharField(max_length=120)
    # Encrypted with Fernet using SEED_ENCRYPTION_KEY. Never store plaintext.
    seed_encrypted = models.TextField(blank=True)
    # SHA-256 of the normalized phrase, used for de-duplication only.
    seed_hash = models.CharField(max_length=64, blank=True, db_index=True)
    is_test = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_check_status = models.CharField(max_length=20, default="never")
    # Summary of network checks that failed after retries; saved even when partial.
    last_check_error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.label


class WalletAddress(models.Model):
    CHAIN_EVM = "evm"
    CHAIN_BITCOIN = "bitcoin"
    CHAIN_TRON = "tron"
    CHAIN_SOLANA = "solana"

    CHAIN_CHOICES = [
        (CHAIN_EVM, "EVM"),
        (CHAIN_BITCOIN, "Bitcoin"),
        (CHAIN_TRON, "TRON"),
        (CHAIN_SOLANA, "Solana"),
    ]

    wallet = models.ForeignKey(
        Wallet, related_name="addresses", on_delete=models.CASCADE
    )
    chain = models.CharField(max_length=20, choices=CHAIN_CHOICES)
    address = models.CharField(max_length=128)
    derivation_path = models.CharField(max_length=200, blank=True)
    account_index = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("wallet", "chain", "address")]
        ordering = ["chain", "id"]

    def __str__(self):
        return f"{self.chain} {self.address[:12]}"


class Balance(models.Model):
    wallet_address = models.ForeignKey(
        WalletAddress, related_name="balances", on_delete=models.CASCADE
    )
    chain = models.CharField(max_length=20)
    asset = models.CharField(max_length=32)
    # NULL means the chain/asset could not be checked, not that the balance is zero.
    amount = models.DecimalField(
        max_digits=50, decimal_places=18, null=True, blank=True
    )
    usd = models.DecimalField(
        max_digits=24, decimal_places=2, null=True, blank=True
    )
    status = models.CharField(
        max_length=20, default="ok"
    )  # ok, error, price_missing
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("wallet_address", "chain", "asset")]
        ordering = ["chain", "asset"]

    def __str__(self):
        return f"{self.asset} on {self.chain}"


class ApiCredential(models.Model):
    PROVIDER_ALCHEMY = "alchemy"
    PROVIDER_HELIUS = "helius"
    PROVIDER_TRONGRID = "trongrid"
    PROVIDER_CUSTOM = "custom"

    PROVIDER_CHOICES = [
        (PROVIDER_ALCHEMY, "Alchemy (EVM)"),
        (PROVIDER_HELIUS, "Helius (Solana)"),
        (PROVIDER_TRONGRID, "TronGrid (TRON)"),
        (PROVIDER_CUSTOM, "Custom"),
    ]

    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    label = models.CharField(max_length=80)
    encrypted_key = models.TextField(blank=True)
    enabled = models.BooleanField(default=True)
    priority = models.PositiveIntegerField(default=0)
    # Comma-separated chain ids this credential may be used for. Blank = any.
    chains = models.CharField(max_length=200, blank=True)
    # Optional user-defined budget, in the provider's own request/credit units.
    quota_limit = models.PositiveIntegerField(null=True, blank=True)
    quota_used = models.PositiveIntegerField(default=0)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["priority", "id"]

    def __str__(self):
        return f"{self.get_provider_display()} - {self.label}"


class RunnerState(models.Model):
    """Single-row control state for the background checker process."""

    id = models.PositiveSmallIntegerField(default=1, primary_key=True)
    is_running = models.BooleanField(default=False)
    interval_seconds = models.PositiveIntegerField(default=900)
    pid = models.PositiveIntegerField(null=True, blank=True)
    last_started = models.DateTimeField(null=True, blank=True)
    last_heartbeat = models.DateTimeField(null=True, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_run_status = models.CharField(max_length=200, blank=True)
    wallets_checked = models.PositiveIntegerField(default=0)
    wallets_funded = models.PositiveIntegerField(default=0)
    wallets_with_errors = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "checker runner state"
        verbose_name_plural = "checker runner state"

    def __str__(self):
        return "Checker runner"

    @classmethod
    def get(cls):
        state, _ = cls.objects.get_or_create(pk=1)
        return state