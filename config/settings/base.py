"""Gemeinsame Einstellungen. Alle Zugangsdaten kommen aus der Laufzeitumgebung."""

from pathlib import Path

import django_stubs_ext
from environs import Env

django_stubs_ext.monkeypatch()

env = Env()
env.read_env()

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = env.str("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.domains",
    "apps.releases",
    "apps.portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.portal.middleware.PortalSecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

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

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": env.dj_db_url("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = False

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "de-de"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "var" / "static"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Eigene Hosts der Plattform (Platzhalter, echte Werte aus der Umgebung)
ADMIN_HOST = env.str("STATICHUB_ADMIN_HOST", default="admin.example.net")
API_HOST = env.str("STATICHUB_API_HOST", default="api.example.net")
REVIEW_HOST = env.str("STATICHUB_REVIEW_HOST", default="review.example.net")
PREVIEW_BASE_DOMAIN = env.str("STATICHUB_PREVIEW_DOMAIN", default="preview.example.net")

# Release-Speicher und Upload-Grenzen
RELEASE_ROOT = Path(env.str("STATICHUB_RELEASE_ROOT", default=str(BASE_DIR / "var" / "releases")))
UPLOAD_MAX_BYTES = env.int("STATICHUB_UPLOAD_MAX_BYTES", default=200 * 1024 * 1024)
UNPACKED_MAX_BYTES = env.int("STATICHUB_UNPACKED_MAX_BYTES", default=1024 * 1024 * 1024)
UNPACKED_MAX_FILE_BYTES = env.int("STATICHUB_UNPACKED_MAX_FILE_BYTES", default=200 * 1024 * 1024)
UNPACKED_MAX_FILES = env.int("STATICHUB_UNPACKED_MAX_FILES", default=20000)
MIN_FREE_BYTES = env.int("STATICHUB_MIN_FREE_BYTES", default=512 * 1024 * 1024)

# Portal
LOGIN_URL = "portal:login"
LOGIN_REDIRECT_URL = "portal:dashboard"
LOGOUT_REDIRECT_URL = "portal:login"
