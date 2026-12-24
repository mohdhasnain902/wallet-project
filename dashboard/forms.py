from django import forms

from .models import AppConfig


class AppConfigForm(forms.ModelForm):
    class Meta:
        model = AppConfig
        fields = (
            "generation_limit",
            "auto_check_interval_seconds",
            "wallets_per_run",
            "check_max_workers",
            "check_task_retries",
            "check_deferred_retries",
            "check_deferred_task_retries",
            "check_retry_delay_seconds",
            "check_deferred_delay_seconds",
            "wallet_page_size",
            "account_scan_count",
        )
        widgets = {
            "check_retry_delay_seconds": forms.NumberInput(attrs={"step": "0.1", "min": 0}),
            "check_deferred_delay_seconds": forms.NumberInput(attrs={"step": "0.1", "min": 0}),
        }