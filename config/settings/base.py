"""Gemeinsame Einstellungen. Alle Zugangsdaten kommen aus der Laufzeitumgebung."""

import os
from pathlib import Path

import django_stubs_ext
from environs import Env

from config.features import features
from config.platform_hosts import platform_hosts, upstream_host

django_stubs_ext.monkeypatch()

env = Env()
env.read_env()

FEATURES = features(
    slim=env.bool("STATICHUB_SLIM", default=False),
    profiles=os.environ.get("STATICHUB_PROFILES"),
    workers=env.str("STATICHUB_WORKERS", default="deployment,purge"),
)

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
    "apps.editor",
    "apps.releases",
    "apps.portal",
    "apps.ops",
    "apps.previews",
    "apps.reviews",
    "apps.functions",
    "apps.stats",
    "apps.nodes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.previews.middleware.HostRoutingMiddleware",
    "apps.portal.middleware.FeatureGate",
    "apps.portal.middleware.EditorUploadLimit",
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
                "apps.portal.context.navigation",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": env.dj_db_url("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = False
# Ein Verbindungsaufbau dauert länger als die meisten Abfragen.
DATABASES["default"]["CONN_MAX_AGE"] = 60
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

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
ADMIN_HOST, API_HOST, PREVIEW_BASE_DOMAIN = platform_hosts(os.environ)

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

# Betrieb: Caddy und interne Endpunkte
INTERNAL_TOKEN = env.str("STATICHUB_INTERNAL_TOKEN", default="")
DJANGO_UPSTREAM = env.str("STATICHUB_UPSTREAM", default="127.0.0.1:8000")
CADDY_BIN = env.str("STATICHUB_CADDY_BIN", default="")
CADDY_CONFIG_PATH = Path(
    env.str("STATICHUB_CADDY_CONFIG", default=str(BASE_DIR / "var" / "caddy" / "Caddyfile"))
)
# Adresse der Caddy-Admin-Schnittstelle (`host:port`) für den Betrieb in getrennten Containern.
# Leer: Caddy läuft lokal und wird über `localhost:2019` neu geladen.
CADDY_ADMIN = env.str("STATICHUB_CADDY_ADMIN", default="")
CADDY_AUTO_SYNC = env.bool("STATICHUB_CADDY_AUTO_SYNC", default=False)
CADDY_RELEASE_ROOT = env.str("STATICHUB_CADDY_RELEASE_ROOT", default=str(RELEASE_ROOT))
CADDY_STATIC_ROOT = env.str("STATICHUB_CADDY_STATIC_ROOT", default=str(STATIC_ROOT))
CADDY_ACCESS_LOG = env.str("STATICHUB_ACCESS_LOG", default="/var/log/statichub/access.log")
# Zugriffe der Auslieferungsknoten, neben dem Log von Caddy.
NODE_ACCESS_LOG = str(Path(CADDY_ACCESS_LOG).with_name("nodes.log"))
ACME_EMAIL = env.str("STATICHUB_ACME_EMAIL", default="admin@example.net")
# Leer: Standard von Caddy. Für Tests zum Beispiel das Staging-Verzeichnis von Let's Encrypt.
ACME_DIRECTORY = env.str("STATICHUB_ACME_DIRECTORY", default="")

# Eingang für Auslieferungsknoten, eingeschaltet über das Compose-Zusatzfile
NODES_ENABLED = env.bool("STATICHUB_NODES_ENABLED", default=False)
NODE_SYNC_UPSTREAM = env.str("STATICHUB_NODE_SYNC_UPSTREAM", default="node-sync:8000")
CADDY_DATA_ROOT = Path(env.str("STATICHUB_CADDY_DATA", default="/caddy-data"))

# Plattform-Hosts und alle Draft-Subdomains sind immer erlaubt. Der Upstream-Host
# (`django` im Container-Betrieb) ist nötig, weil Caddy die TLS-Freigabe direkt dort
# abfragt. Von außen ist er nicht erreichbar, Caddy bedient nur eigene Hostnamen.
for _host in (ADMIN_HOST, API_HOST, "." + PREVIEW_BASE_DOMAIN, upstream_host(DJANGO_UPSTREAM)):
    if _host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_host)

# Draft-Vorschau: so baut das Portal die Links auf die feste Draft-Domain
PREVIEW_SCHEME = env.str("STATICHUB_PREVIEW_SCHEME", default="https")
PREVIEW_PORT = env.str("STATICHUB_PREVIEW_PORT", default="")

# Dynamische Funktionen
# Schlüssel für Secrets (Fernet, 32 Byte url-safe base64). Bewusst getrennt von DB und Repo.
SECRETS_KEY = env.str("STATICHUB_SECRETS_KEY", default="")
FUNCTIONS_DEFAULT_RATE_LIMIT = env.int("STATICHUB_FUNCTIONS_RATE_LIMIT", default=10)
FUNCTIONS_MAX_BODY_BYTES = env.int("STATICHUB_FUNCTIONS_MAX_BODY_BYTES", default=64 * 1024)
FUNCTIONS_MAIL_MAX_ATTEMPTS = env.int("STATICHUB_FUNCTIONS_MAIL_MAX_ATTEMPTS", default=3)
FUNCTIONS_JOB_STALE_SECONDS = env.int("STATICHUB_FUNCTIONS_JOB_STALE_SECONDS", default=300)
FUNCTIONS_SMTP_HOST = env.str("STATICHUB_SMTP_HOST", default="127.0.0.1")
FUNCTIONS_SMTP_PORT = env.int("STATICHUB_SMTP_PORT", default=1025)
FUNCTIONS_SMTP_TIMEOUT = env.int("STATICHUB_SMTP_TIMEOUT", default=15)
# STARTTLS ist für jeden Mailserver außerhalb dieser Maschine Pflicht. Nur lokale Testserver
# (Mailpit) laufen ohne. Im Produktivbetrieb auf true setzen (siehe pages/funktionen.md).
FUNCTIONS_SMTP_STARTTLS = env.bool("STATICHUB_SMTP_STARTTLS", default=False)
# Freigegebene Ziele für http_read (Hostnamen). Leer: keine Abfragen erlaubt.
FUNCTIONS_HTTP_ALLOWED_HOSTS: list[str] = env.list("STATICHUB_HTTP_ALLOWED_HOSTS", default=[])
# Nur für Tests und lokale Entwicklung: private Zieladressen erlauben.
FUNCTIONS_HTTP_ALLOW_PRIVATE = env.bool("STATICHUB_HTTP_ALLOW_PRIVATE", default=False)
FUNCTIONS_HTTP_MAX_REDIRECTS = 2

# Statistik (LogLynx, nur intern erreichbar)
LOGLYNX_URL = env.str("STATICHUB_LOGLYNX_URL", default="http://127.0.0.1:8080/api/v1")
LOGLYNX_TIMEOUT = env.float("STATICHUB_LOGLYNX_TIMEOUT", default=5.0)
STATS_CACHE_SECONDS = env.int("STATICHUB_STATS_CACHE_SECONDS", default=60)

# Visueller Review
REVIEW_ROOT = Path(env.str("STATICHUB_REVIEW_ROOT", default=str(BASE_DIR / "var" / "reviews")))
REVIEW_GATE_ENABLED = env.bool("STATICHUB_REVIEW_GATE", default=True)
REVIEW_MAX_PAGES = env.int("STATICHUB_REVIEW_MAX_PAGES", default=200)
REVIEW_MIN_DIFF_PIXELS = env.int("STATICHUB_REVIEW_MIN_DIFF_PIXELS", default=50)
REVIEW_PIXEL_TOLERANCE = env.int("STATICHUB_REVIEW_PIXEL_TOLERANCE", default=8)
REVIEW_PAGE_TIMEOUT_MS = env.int("STATICHUB_REVIEW_PAGE_TIMEOUT_MS", default=20000)
REVIEW_MAX_SHOT_HEIGHT = env.int("STATICHUB_REVIEW_MAX_SHOT_HEIGHT", default=16000)
# Externe Hosts, die der Review-Browser laden darf (Standard: keine, alles Externe wird blockiert)
REVIEW_ALLOWED_EXTERNAL_HOSTS: list[str] = env.list("STATICHUB_REVIEW_ALLOWED_HOSTS", default=[])
REVIEW_STALE_AFTER_SECONDS = env.int("STATICHUB_REVIEW_STALE_SECONDS", default=600)

ASYNC_DEPLOYMENTS = env.bool("STATICHUB_ASYNC_DEPLOYMENTS", default=False)
DEPLOY_UPSTREAM = env.str("STATICHUB_DEPLOY_UPSTREAM", default="")
RENDER_SOCKET = env.str("STATICHUB_RENDER_SOCKET", default="")
REVIEW_CACHE_VERSION = env.str("STATICHUB_REVIEW_CACHE_VERSION", default="1")

PREVIEW_TLS_MODE = env.str("STATICHUB_PREVIEW_TLS_MODE", default="on_demand")
DNS_PROVIDER = env.str("STATICHUB_DNS_PROVIDER", default="")

# Nur explizit freigegebene, vollständige API-Basisadressen.
EDITOR_ENDPOINTS: list[str] = env.list("STATICHUB_EDITOR_ENDPOINTS", default=[])
EDITOR_MEDIA_COUNT = env.int("STATICHUB_EDITOR_MEDIA_COUNT", default=20)
EDITOR_MEDIA_FILE_BYTES = env.int("STATICHUB_EDITOR_MEDIA_FILE_BYTES", default=20 * 1024 * 1024)
EDITOR_MEDIA_TOTAL_BYTES = env.int("STATICHUB_EDITOR_MEDIA_TOTAL_BYTES", default=100 * 1024 * 1024)
EDITOR_SOCKET = env.str("STATICHUB_EDITOR_SOCKET", default="/ipc/editor.sock")
HUGO_SOCKET = "/hugo/hugo.sock"
HUGO_BUILD_SOCKET = "/hugo-build/hugo.sock"

# Alles geht nach stderr und damit ins Docker-Log. Ohne diese Angaben meldet Django
# Serverfehler bei DEBUG=False nur per E-Mail an ADMINS.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "apps": {"level": "INFO"},
        "django": {"handlers": [], "level": "INFO", "propagate": True},
        # 404 und 401 gehören zum normalen Betrieb, Serverfehler erscheinen mit Traceback.
        "django.request": {"level": "ERROR"},
    },
}
