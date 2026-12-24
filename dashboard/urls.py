from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("generate/", views.generate_seeds, name="generate"),
    path("config/", views.config_view, name="config"),
    path("verify/", views.verify_wallets_view, name="verify_wallets"),
    path("history/", views.history_view, name="history"),
    path("export/", views.export_csv, name="export_csv"),
    path("import/", views.import_csv, name="import_csv"),
    path("start/", views.start_checking, name="start"),
    path("stop/", views.stop_checking, name="stop"),
    path("start-continuous/", views.start_continuous, name="start_continuous"),
    path("stop-continuous/", views.stop_continuous, name="stop_continuous"),
    path("wallet/<int:pk>/reveal/", views.reveal_seed, name="reveal"),
]