from .base import *  # noqa: F401,F403
import os

# ---------- Core ----------
DEBUG = True
ALLOWED_HOSTS = ["*"]

# Wide-open CORS for local dev
CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOWED_ORIGINS = []
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = list({
    "accept",
    "accept-language",
    "authorization",
    "content-type",
    "origin",
    "user-agent",
    "x-requested-with",
    "x-skip-auth",
    "idempotency-key",
    "x-public-key",
})
CORS_EXPOSE_HEADERS = list({"content-disposition"})

# ---------- Database (SQLite for dev) ----------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",  # noqa: F405
    }
}

# ---------- DRF throttles (merge, don't clobber base keys) ----------
_rates = REST_FRAMEWORK.get("DEFAULT_THROTTLE_RATES", {}).copy()  # noqa: F405
_rates.update({
    "anon": os.getenv("DRF_THROTTLE_ANON", "200/min"),
    "user": os.getenv("DRF_THROTTLE_USER", "1000/min"),
})
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = _rates  # noqa: F405

# ---------- Email (console for dev) ----------
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# ---------- Providers: Brails ONLY (no Bitnob in dev) ----------
BRAILS_BASE_URL = os.getenv("BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1").rstrip("/")

# For local testing, you may set these in your env; we keep empty defaults to avoid hardcoding secrets.
BRAILS_MASTER_KEY     = os.getenv("BRAILS_MASTER_KEY", "").strip()
BRAILS_SECRET_KEY     = os.getenv("BRAILS_SECRET_KEY", "").strip()
BRAILS_PUBLIC_KEY     = os.getenv("BRAILS_PUBLIC_KEY", "").strip()
BRAILS_WEBHOOK_SECRET = os.getenv("BRAILS_WEBHOOK_SECRET", "").strip()
BRAILS_VERIFY_WEBHOOKS = os.getenv("BRAILS_VERIFY_WEBHOOKS", "false").lower() == "true"  # often off in dev

# ---------- Crypto defaults ----------
DEFAULT_CRYPTO_NETWORK = os.getenv("DEFAULT_CRYPTO_NETWORK", "TRON").upper()
