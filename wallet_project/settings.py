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
# The background worker skips generated/test wallets by default. The generation
# view checks them immediately. Set to 1 to include them in automatic runs.
CHECK_TEST_WALLETS = os.environ.get("CHECK_TEST_WALLETS", "0") == "1"
AUTO_CHECK_INTERVAL_SECONDS = max(60, int(os.environ.get("AUTO_CHECK_INTERVAL_SECONDS", "900")))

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