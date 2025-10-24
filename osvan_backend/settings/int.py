import os
from pathlib import Path
from .base import *  # noqa: F401,F403

DEBUG = False

ALLOWED_HOSTS = [h for h in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h]

# CORS: looser than prod, tighter than dev
CORS_ALLOW_ALL_ORIGINS = os.getenv("CORS_ALLOW_ALL_ORIGINS", "False") == "True"
CORS_ALLOWED_ORIGINS = [o for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o]
CSRF_TRUSTED_ORIGINS = [o for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

# DB: Postgres if provided; otherwise sqlite fallback in project root
if os.getenv("DB_NAME"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME"),
            "USER": os.getenv("DB_USER"),
            "PASSWORD": os.getenv("DB_PASSWORD"),
            "HOST": os.getenv("DB_HOST", "localhost"),
            "PORT": os.getenv("DB_PORT", "5432"),
        }
    }
else:
    BASE_DIR = Path(__file__).resolve().parent.parent.parent  # noqa: F405
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db_int.sqlite3",
        }
    }

# Email: console by default (avoid accidental sends)
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")

# DRF throttles (middle ground) — merge, don't clobber base keys
_rates = REST_FRAMEWORK.get("DEFAULT_THROTTLE_RATES", {}).copy()  # noqa: F405
_rates.update({
    "anon": os.getenv("DRF_THROTTLE_ANON", "100/min"),
    "user": os.getenv("DRF_THROTTLE_USER", "500/min"),
})
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = _rates  # noqa: F405

# Webhook secret (optional here; prod should set it)
BITNOB_WEBHOOK_SECRET = os.getenv("BITNOB_WEBHOOK_SECRET", "")
