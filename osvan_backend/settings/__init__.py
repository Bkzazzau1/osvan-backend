"""
Settings loader that composes base + environment-specific overrides.

Set DJANGO_ENV to one of: dev, prod, staging, int
"""

import os

# 1) Load base first
from .base import *  # noqa: F401, F403

# 2) Overlay env-specific WITHOUT re-importing base inside those files
ENV = os.getenv("DJANGO_ENV", "dev").lower()
_ENV_MAP = {"dev": "dev", "prod": "prod", "staging": "staging", "int": "int"}
_env_mod = _ENV_MAP.get(ENV)

if _env_mod:
    try:
        _mod = __import__(f"{__name__}.{_env_mod}", fromlist=["*"])
        for k in dir(_mod):
            if k.isupper():
                globals()[k] = getattr(_mod, k)
    except ImportError:
        # If module not present, fall back to base-only config
        pass

# 3) Ensure LOGGING exists, then apply LOG_LEVEL safely
DEFAULT_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
if not isinstance(globals().get("LOGGING"), dict):
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {"console": {"class": "logging.StreamHandler"}},
        "root": {"handlers": ["console"], "level": DEFAULT_LOG_LEVEL},
    }
else:
    try:
        LOGGING.setdefault("root", {}).setdefault("handlers", ["console"])
        LOGGING["root"]["level"] = DEFAULT_LOG_LEVEL
    except Exception:
        LOGGING["root"] = {"handlers": ["console"], "level": DEFAULT_LOG_LEVEL}

# 4) Provide SECRET_KEY fallback without tripping F405 on star-imports
if not globals().get("SECRET_KEY"):
    SECRET_KEY = (
        os.getenv("DJANGO_SECRET_KEY")
        or os.getenv("SECRET_KEY")
        or "dev-secret-change-me"
    )

# Optional: expose ENV for downstream code
DJANGO_ENV = ENV
