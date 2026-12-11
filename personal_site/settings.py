"""Django settings. State lives in the SQLite file managed by app/database.py, not the Django ORM."""

import logging  # noqa: F401
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.getenv("DJANGO_DEBUG", "").lower() in {"1", "true", "yes"}
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or secrets.token_urlsafe(50)  # nothing is signed
ALLOWED_HOSTS = [h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", "*").split(",") if h.strip()]

INSTALLED_APPS = ["django.contrib.staticfiles", "page.apps.PageConfig"]

# No CSRF middleware: there are no cookies or sessions. POST endpoints require a JSON
# content type (forces a CORS preflight) and, when ADMIN_TOKEN is set, a token header.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "personal_site.urls"
WSGI_APPLICATION = "personal_site.wsgi.application"
ASGI_APPLICATION = "personal_site.asgi.application"

DATABASES: dict = {}
TEMPLATES: list = []

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticroot"
WHITENOISE_USE_FINDERS = True  # serve straight from static/ so a local run works without collectstatic

DATA_UPLOAD_MAX_MEMORY_SIZE = 4 * 1024 * 1024  # a short audio clip as base64
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
