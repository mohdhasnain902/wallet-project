"""
Django settings for the wallet project.

Secrets are loaded from .env (RPC keys, if any) and .env.dashboard
(Django secret key and seed-encryption key). Neither file is committed.
"""

import os
from pathlib import Path

import dotenv
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

dotenv.load_dotenv(BASE_DIR / ".env")
dotenv.load_dotenv(BASE_DIR / ".env.dashboard")


def env(name, default=None):
    return os.environ.get(name, default)


SECRET_KEY=os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY is missing. Create .env.dashboard with a Django secret key."
    )

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get(
        "ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0"
    ).split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "wallet_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "wallet_project.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/admin/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/admin/login/"

# Seed generation: the form is limited to 1-5. This setting sets the default.
SEED_GENERATION_LIMIT = max(1, min(5, int(os.environ.get("SEED_GENERATION_LIMIT", "5"))))
# The background worker skips sample wallets (is_test=True) by default.
# Generated wallets are normal wallets and are checked automatically.
CHECK_TEST_WALLETS = os.environ.get("CHECK_TEST_WALLETS", "0") == "1"
AUTO_CHECK_INTERVAL_SECONDS = max(60, int(os.environ.get("AUTO_CHECK_INTERVAL_SECONDS", "900")))

# Parallel checking: one wallet at a time, its networks checked concurrently.
CHECK_MAX_WORKERS = max(1, min(16, int(os.environ.get("CHECK_MAX_WORKERS", "6"))))
# Retries per network check during the main wallet pass.
CHECK_TASK_RETRIES = max(0, min(5, int(os.environ.get("CHECK_TASK_RETRIES", "2"))))
# Retry rounds after all wallets have been processed, for wallets with errors.
CHECK_DEFERRED_RETRIES = max(0, min(5, int(os.environ.get("CHECK_DEFERRED_RETRIES", "2"))))
# Retries per network check in each deferred round.
CHECK_DEFERRED_TASK_RETRIES = max(0, min(5, int(os.environ.get("CHECK_DEFERRED_TASK_RETRIES", "1"))))
CHECK_RETRY_DELAY_SECONDS = max(0.0, float(os.environ.get("CHECK_RETRY_DELAY_SECONDS", "2")))
CHECK_DEFERRED_DELAY_SECONDS = max(0.0, float(os.environ.get("CHECK_DEFERRED_DELAY_SECONDS", "5")))

# Local HTTP development. If you put this behind HTTPS, set these to True.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False

SEED_ENCRYPTION_KEY = os.environ.get("SEED_ENCRYPTION_KEY", "")
if not SEED_ENCRYPTION_KEY:
    raise ImproperlyConfigured(
        "SEED_ENCRYPTION_KEY is missing. Create .env.dashboard with a Fernet key."
    )

try:
    from cryptography.fernet import Fernet

    Fernet(SEED_ENCRYPTION_KEY)
except Exception as exc:  # pragma: no cover
    raise ImproperlyConfigured(
        "SEED_ENCRYPTION_KEY is not a valid Fernet key."
    ) from exc