import os
from pathlib import Path
from dotenv import load_dotenv
from datetime import timedelta

# ── Env & Paths ──────────────────────────────────────────────
# Load .env from the project root when running "python manage.py …"
load_dotenv()

# base.py is in: …/osvan_backend/osvan_backend/settings/base.py
# project root is three parents up
BASE_DIR = Path(__file__).resolve().parent.parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"

# Static & media
STATIC_DIR = BASE_DIR / "static"
STATICFILES_DIRS = [STATIC_DIR]
STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_URL = "/static/"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# ── Core Apps ────────────────────────────────────────────────
INSTALLED_APPS = [
    "jazzmin",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",

    "rest_framework",
    "corsheaders",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",

    # use AppConfig so admin hooks load exactly once
    "core.apps.CoreConfig",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "osvan_backend.urls"
WSGI_APPLICATION = "osvan_backend.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [TEMPLATES_DIR],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# ── Security & Auth ─────────────────────────────────────────
# Accept either DJANGO_SECRET_KEY or SECRET_KEY from env
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or os.getenv("SECRET_KEY") or "dev-only-secret-do-not-use-in-prod"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

ALLOWED_HOSTS = [h for h in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h]

# ── I18N ─────────────────────────────────────────────────────
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"  # keep DB/cron stable; convert to Africa/Lagos at the edge if needed
USE_I18N = True
USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── DB (PostgreSQL default) ─────────────────────────────────
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DJANGO_DB_NAME", "osvan"),
        "USER": os.getenv("DJANGO_DB_USER", "osvan"),
        "PASSWORD": os.getenv("DJANGO_DB_PASSWORD", ""),
        "HOST": os.getenv("DJANGO_DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("DJANGO_DB_PORT", "5432"),
        "CONN_MAX_AGE": 60,
        "ATOMIC_REQUESTS": False,
    }
}

# ── Cache (Redis) ───────────────────────────────────────────
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.getenv("REDIS_URL", "redis://127.0.0.1:6379/1"),
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
        "TIMEOUT": 300,  # seconds
    }
}

# Use cached DB sessions (fast + durable)
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

# ── DRF / JWT ────────────────────────────────────────────────
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "core.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",  # ✅ needed for throttle_scope
    ],
    # Full set of crypto throttle scopes expected by tests & views + card scopes
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("DRF_THROTTLE_ANON", "30/min"),
        "user": os.getenv("DRF_THROTTLE_USER", "120/min"),

        # crypto scopes
        "crypto_send": os.getenv("DRF_THROTTLE_CRYPTO_SEND", "30/min"),
        "crypto_transfer": os.getenv("DRF_THROTTLE_CRYPTO_TRANSFER", "30/min"),
        "crypto_receive": os.getenv("DRF_THROTTLE_CRYPTO_RECEIVE", "60/min"),
        "crypto_qr": os.getenv("DRF_THROTTLE_CRYPTO_QR", "60/min"),
        "crypto_list": os.getenv("DRF_THROTTLE_CRYPTO_LIST", "60/min"),
        "crypto_balances": os.getenv("DRF_THROTTLE_CRYPTO_BALANCES", "60/min"),
        "crypto_transactions": os.getenv("DRF_THROTTLE_CRYPTO_TXNS", "60/min"),
        "crypto_convert": os.getenv("DRF_THROTTLE_CRYPTO_CONVERT", "30/min"),
        "crypto_cashout": os.getenv("DRF_THROTTLE_CRYPTO_CASHOUT", "30/min"),
        "crypto_webhook": os.getenv("DRF_THROTTLE_CRYPTO_WEBHOOK", "300/min"),

        # ✅ cards
        "card_pin": os.getenv("DRF_THROTTLE_CARD_PIN", "3/min"),          # View PIN: max 3/min
        "card_freeze": os.getenv("DRF_THROTTLE_CARD_FREEZE", "5/min"),    # Freeze/Unfreeze combined scope
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(os.getenv("JWT_ACCESS_MINUTES", 60))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(os.getenv("JWT_REFRESH_DAYS", 7))),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# ── Email ───────────────────────────────────────────────────
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True") == "True"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "your@gmail.com")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "your-app-password")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@osvan.africa")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@osvan.africa")

# ── CORS ────────────────────────────────────────────────────
CORS_ALLOW_ALL_ORIGINS = os.getenv("CORS_ALLOW_ALL_ORIGINS", "True") == "True"
CORS_ALLOWED_ORIGINS = [o for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o]
# Optional regex support for dev (e.g., http://localhost:xxxx)
CORS_ALLOWED_ORIGIN_REGEXES = [r for r in os.getenv("CORS_ALLOWED_ORIGIN_REGEXES", "").split(",") if r]
CORS_ALLOW_CREDENTIALS = True

# Ensure FE can send/receive the Idempotency-Key header
CORS_ALLOW_HEADERS = list({
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "idempotency-key",  # ✅
})
CORS_EXPOSE_HEADERS = ["Idempotency-Key"]  # ✅ FE can read it from responses

# ── Providers (Brails ONLY) ─────────────────────────────────
BRAILS_BASE_URL = os.getenv("BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1").rstrip("/")
# Keys:
# - SECRET: server-to-server API key
# - MASTER/PUBLIC: include if your flows require them (VA/Collections client init, etc.)
BRAILS_SECRET_KEY     = os.getenv("BRAILS_SECRET_KEY", "")  # DO NOT hardcode in prod
BRAILS_MASTER_KEY     = os.getenv("BRAILS_MASTER_KEY", "")
BRAILS_PUBLIC_KEY     = os.getenv("BRAILS_PUBLIC_KEY", "")
# Webhook verification
BRAILS_WEBHOOK_SECRET = os.getenv("BRAILS_WEBHOOK_SECRET", "")
BRAILS_VERIFY_WEBHOOKS = os.getenv("BRAILS_VERIFY_WEBHOOKS", "True") == "True"

# Optional HTTP client knobs for Brails service layer (used by our requests session)
BRAILS_HTTP_CONNECT_TIMEOUT = float(os.getenv("BRAILS_HTTP_CONNECT_TIMEOUT", "3.05"))
BRAILS_HTTP_READ_TIMEOUT    = float(os.getenv("BRAILS_HTTP_READ_TIMEOUT", "10.0"))
BRAILS_HTTP_TOTAL_RETRIES   = int(os.getenv("BRAILS_HTTP_TOTAL_RETRIES", "3"))
BRAILS_HTTP_BACKOFF_FACTOR  = float(os.getenv("BRAILS_HTTP_BACKOFF_FACTOR", "0.4"))

# Default crypto network for conversions / addresses
DEFAULT_CRYPTO_NETWORK = os.getenv("DEFAULT_CRYPTO_NETWORK", "TRON").upper()

# Feature flag to avoid real provider calls in tests/dev unless disabled
USE_FAKE_CRYPTO = os.getenv("USE_FAKE_CRYPTO", "True") == "True"

# ── Control API fallback FX rates (used if DB ExchangeRate is empty) ─────────
# The /api/meta/app-config/ endpoint will prefer DB rates where from_currency=USD.
# If none exist, it will use this map: 1 USD = X <currency>.
EXCHANGE_RATES = {
    "USD": 1,
    "NGN": int(os.getenv("FX_USD_NGN", "1600")),
    "KES": int(os.getenv("FX_USD_KES", "128")),
    "UGX": int(os.getenv("FX_USD_UGX", "3800")),
    "GHS": int(os.getenv("FX_USD_GHS", "15")),
}

# ── Logging (console; switch to JSON with LOG_FORMAT=json) ───────────
LOG_FORMAT = os.getenv("LOG_FORMAT", "plain").lower()
if LOG_FORMAT == "json":
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "json": {
                "format": '{"time":"%(asctime)s","level":"%(levelname)s","name":"%(name)s","msg":"%(message)s"}'
            }
        },
        "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
        "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
    }
else:
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {"console": {"class": "logging.StreamHandler"}},
        "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
    }

# ── Jazzmin (optional cosmetics) ─────────────────────────────
JAZZMIN_SETTINGS = {
    "site_title": "Osvan Admin",
    "site_header": "Osvan Admin Dashboard",
    "site_brand": "Osvan",
    "welcome_sign": "Welcome to Osvan Control Center",
    "copyright": "© Osvan Services Limited",
    "site_logo": "img/osvan-logo.png",
    "login_logo": "img/osvan-logo.png",
    "site_icon": "img/osvan-icon.png",
    "topmenu_links": [
        {"name": "Dashboard", "url": "admin:index", "permissions": ["auth.view_user"]},
        {"app": "core"},
    ],
    "usermenu_links": [{"name": "View site", "url": "/", "new_window": True}],
    "show_sidebar": True,
    "navigation_expanded": True,
    "related_modal_active": True,
    "icons": {
        "auth": "fas fa-users-cog",
        "core.TransferCharge": "fas fa-percent",
        "core.Card": "fas fa-credit-card",
        "core.Wallet": "fas fa-wallet",
        "core.Transaction": "fas fa-receipt",
        "core.MoneyTransfer": "fas fa-paper-plane",
        "core.ExchangeRate": "fas fa-chart-line",
        "core.CryptoWallet": "fas fa-coins",
        "core.BillPayment": "fas fa-file-invoice-dollar",
    },
    "custom_links": {
        "core": [
            {"name": "Payout Countries", "url": "/api/meta/payout-countries/", "icon": "fas fa-globe", "new_window": True}
        ]
    },
    "order_with_respect_to": ["core", "auth", "sessions"],
    "show_ui_builder": False,
}
JAZZMIN_UI_TWEAKS = {
    "theme": "cosmo",
    "dark_mode_theme": "darkly",
    "navbar": "navbar-dark bg-primary",
    "sidebar": "sidebar-dark-primary",
    "brand_color": "navbar-dark bg-primary",
    "accent": "accent-lightblue",
    "no_navbar_border": True,
    "footer_fixed": True,
    "sidebar_fixed": True,
    "navbar_fixed": True,
    "actions_sticky_top": True,
}
