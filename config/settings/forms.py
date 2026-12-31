"""Formulardienst eines Knotens. Ohne Datenbank, Sitzungen und Plattform-Secrets."""

from environs import Env

env = Env()

DEBUG = False
ROOT_URLCONF = "config.forms_urls"
INSTALLED_APPS: list[str] = []
MIDDLEWARE: list[str] = []
# Erreichbar nur für den Caddy des Knotens. Der Host-Header wird nicht verwendet.
ALLOWED_HOSTS = ["*"]
LANGUAGE_CODE = "de"
TIME_ZONE = "UTC"
USE_TZ = True

MASTER_HOST = env.str("STATICHUB_MASTER")
MASTER_PORT = env.int("STATICHUB_MASTER_PORT", default=8090)
NODE_TOKEN = env.str("STATICHUB_NODE_TOKEN")
QUEUE_ROOT = env.str("STATICHUB_QUEUE_ROOT", default="/queue")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "apps": {"level": "INFO"},
        "django": {"handlers": [], "level": "INFO", "propagate": True},
        "django.request": {"level": "ERROR"},
    },
}
