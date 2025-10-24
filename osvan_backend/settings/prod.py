from .base import *  # import everything from base
import os
import dj_database_url
from pathlib import Path

DEBUG = False

# Parse DB from env if provided; otherwise fall back to base/SQLite
BASE_DIR = Path(__file__).resolve().parent.parent
_db_url = os.environ.get("DATABASE_URL")
if _db_url:
    DATABASES = {
        "default": dj_database_url.parse(_db_url, conn_max_age=60),
    }
else:
    # fallback to base DATABASES if it exists; else SQLite file
    try:
        DATABASES = {"default": DATABASES["default"]}  # from base.py
    except Exception:
        DATABASES = {
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": BASE_DIR / "db_int.sqlite3",
            }
        }

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

ALLOWED_HOSTS = os.environ.get(
    "ALLOWED_HOSTS", "fintech.osvan.africa,127.0.0.1,localhost"
).split(",")

CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get(
    "CSRF_TRUSTED_ORIGINS", "https://fintech.osvan.africa"
).split(",") if o]

CORS_ALLOWED_ORIGIN_REGEXES = [r for r in os.environ.get(
    "CORS_ALLOWED_ORIGIN_REGEXES", ""
).split(",") if r]

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/1"),
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
    }
}

STATIC_ROOT = BASE_DIR / "staticfiles"
# === SimpleJWT lifetime tuning (prod) ===
from datetime import timedelta
try:
    SIMPLE_JWT
except NameError:
    SIMPLE_JWT = {}
SIMPLE_JWT.update({
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
})
# --- CORS: allow local Flutter web dev ---
# Keep explicit prod origins AND allow localhost dev servers on any port
CORS_ALLOW_ALL_ORIGINS = False
try:
    CORS_ALLOWED_ORIGINS
except NameError:
    CORS_ALLOWED_ORIGINS = []
# Your prod web origin should already be here; keep it:
if 'https://fintech.osvan.africa' not in CORS_ALLOWED_ORIGINS:
    CORS_ALLOWED_ORIGINS.append('https://fintech.osvan.africa')

# Allow http://localhost:<port> and http://127.0.0.1:<port> in dev
CORS_ALLOWED_ORIGIN_REGEXES = [
    r"^http://localhost(:\d+)?$",
    r"^http://127\.0\.0\.1(:\d+)?$",
]
