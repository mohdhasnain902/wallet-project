from django import forms
from django.contrib import admin
from django.db import models
from django.db.models import Sum
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from django.utils.html import format_html

from .checking_parallel import check_wallets_with_retry
from .models import AppConfig, ApiCredential, Balance, Wallet, WalletAddress
from .seed_crypto import decrypt_api_key, decrypt_seed, encrypt_api_key


class WalletAddressInline(admin.TabularInline):
    model = WalletAddress
    extra = 0
    fields = ("chain", "address", "derivation_path", "account_index", "is_primary")
    readonly = ("address",)


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = (
        "label",
        "is_watch_only",
        "seed_hash_short",
        "last_check_status",
        "last_checked_at",
        "total_usd",
        "balances_link",
        "reveal_link",
    )
    search_fields = ("label", "seed_hash", "addresses__address")
    list_filter = ("last_check_status", "is_watch_only")
    inlines = [WalletAddressInline]
    actions = ["check_selected_wallets"]
    exclude = ("is_test",)

    def get_urls(self):
        custom = [
            path(
                "<int:object_id>/reveal/",
                self.admin_site.admin_view(self.reveal_seed),
                name="dashboard_wallet_reveal",
            ),
        ]
        return custom + super().get_urls()

    def reveal_seed(self, request, object_id):
        wallet = get_object_or_404(Wallet, pk=object_id)
        if request.method == "POST" and request.POST.get("confirm"):
            seed = decrypt_seed(wallet.seed_encrypted) if wallet.seed_encrypted else ""
            response = render(
                request,
                "admin/dashboard/reveal.html",
                {"wallet": wallet, "seed": seed},
            )
        else:
            response = render(
                request,
                "admin/dashboard/reveal_confirm.html",
                {"wallet": wallet},
            )
        # Decrypted seeds must not be cached by browsers or proxies.
        response["Cache-Control"] = "no-store, max-age=0"
        response["Pragma"] = "no-cache"
        return response

    def seed_hash_short(self, obj):
        return obj.seed_hash[:10] if obj.seed_hash else "-"

    seed_hash_short.short_description = "Seed hash"

    def total_usd(self, obj):
        total = (
            Balance.objects.filter(wallet_address__wallet=obj)
            .exclude(usd=None)
            .aggregate(total=Sum("usd"))["total"]
        )
        return f"${total:,.2f}" if total is not None else "-"

    total_usd.short_description = "Total USD"

    def balances_link(self, obj):
        url = reverse("admin:dashboard_balance_changelist") + (f"?q={obj.label}")
        return format_html('<a href="{}">Balances</a>', url)

    balances_link.short_description = "Balances"

    def reveal_link(self, obj):
        if obj.is_watch_only:
            return format_html('<span class="muted">Watch-only</span>')
        url = reverse("admin:dashboard_wallet_reveal", args=[obj.pk])
        return format_html('<a href="{}">Reveal seed</a>', url)

    reveal_link.short_description = "Seed"

    def check_selected_wallets(self, request, queryset):
        config = AppConfig.get()
        summaries = check_wallets_with_retry(
            list(queryset),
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
        self.message_user(
            request,
            f"Checked {len(summaries)} wallet(s): {completed} completed, "
            f"{failed} failed, {retrying} retry pending.",
        )

    check_selected_wallets.short_description = "Check selected wallets"


@admin.register(AppConfig)
class AppConfigAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WalletAddress)
class WalletAddressAdmin(admin.ModelAdmin):
    list_display = ("wallet", "chain", "address", "derivation_path", "account_index")
    search_fields = ("wallet__label", "address", "derivation_path")
    list_filter = ("chain",)


@admin.register(Balance)
class BalanceAdmin(admin.ModelAdmin):
    list_display = ("wallet_address", "chain", "asset", "amount", "usd", "status")
    list_filter = ("chain", "asset", "status")
    search_fields = ("wallet_address__wallet__label", "asset")


class ApiCredentialForm(forms.ModelForm):
    """Form for ApiCredential with a plain-text key input.

    The key is encrypted on save into encrypted_key; the raw value is
    never stored or redisplayed.
    """

    api_key_plain = forms.CharField(
        required=False,
        label="API key",
        help_text="Stored encrypted (Fernet). Leave blank to keep the existing key.",
    )

    class Meta:
        model = ApiCredential
        fields = (
            "provider",
            "label",
            "api_key_plain",
            "enabled",
            "priority",
            "chains",
            "quota_limit",
            "quota_used",
        )

    def save(self, commit=True):
        credential = super().save(commit=False)
        raw = self.cleaned_data.get("api_key_plain") or ""
        if raw:
            credential.encrypted_key = encrypt_api_key(raw)
        if commit:
            credential.save()
        return credential


@admin.register(ApiCredential)
class ApiCredentialAdmin(admin.ModelAdmin):
    form = ApiCredentialForm
    list_display = (
        "provider",
        "label",
        "enabled",
        "priority",
        "quota_used",
        "last_used_at",
        "last_error",
    )
    list_filter = ("provider", "enabled")
    search_fields = ("label",)
    fields = (
        "provider",
        "label",
        "api_key_plain",
        "enabled",
        "priority",
        "chains",
        "quota_limit",
        "quota_used",
    )

    def has_add_permission(self, request):
        return True

    def encrypted_key_display(self, obj):
        """Show whether a key is stored, without revealing it."""
        return "stored (encrypted)" if obj.encrypted_key else "not set"

    encrypted_key_display.short_description = "API key"
