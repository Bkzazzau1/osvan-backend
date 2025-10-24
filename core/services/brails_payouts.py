# core/services/brails_payouts.py
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import logging
import requests
from requests.adapters import HTTPAdapter, Retry

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Settings & defaults
# ---------------------------------------------------------------------------
BRAILS_BASE_URL: str = getattr(settings, "BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1")
BRAILS_SECRET: str = getattr(settings, "BRAILS_SECRET_KEY", "")
META_CACHE_TTL: int = int(getattr(settings, "META_CACHE_TTL", 300))  # seconds (5m default)

# Endpoint paths (adjust if your tenant uses different routes)
ROUTE_PAYOUT_COUNTRIES = "/payouts/countries"         # e.g., GET {base}/payouts/countries
ROUTE_BENEFICIARY_SCHEMAS = "/payouts/beneficiaries"  # e.g., GET {base}/payouts/beneficiaries?country=NG&method=bank_transfer

# ---------------------------------------------------------------------------
# HTTP session with retries/timeouts
# ---------------------------------------------------------------------------
def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Authorization": f"Bearer {BRAILS_SECRET}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    retries = Retry(
        total=3,
        backoff_factor=0.3,
        status_forcelist=(429, 502, 503, 504),
        allowed_methods=["GET", "POST"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retries)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s

def _timeout() -> Tuple[float, float]:
    # (connect, read) seconds
    return (5.0, 15.0)

# ---------------------------------------------------------------------------
# Fallbacks (used if Brails is unavailable)
# ---------------------------------------------------------------------------
_FALLBACK_COUNTRIES: List[Dict[str, Any]] = [
    {"code": "NG", "name": "Nigeria", "methods": ["bank_transfer"]},
    {"code": "GH", "name": "Ghana", "methods": ["mobile_money", "bank_transfer"]},
    {"code": "KE", "name": "Kenya", "methods": ["mobile_money", "bank_transfer"]},
]

_FALLBACK_SCHEMAS: Dict[Tuple[str, str], Dict[str, Any]] = {
    ("NG", "bank_transfer"): {
        "fields": [
            {"name": "account_number", "label": "Account Number", "type": "string", "required": True},
            {"name": "bank_code", "label": "Bank Code", "type": "string", "required": True},
            {"name": "account_name", "label": "Account Name", "type": "string", "required": False},
        ]
    },
    ("GH", "mobile_money"): {
        "fields": [
            {"name": "mobile_number", "label": "Mobile Number", "type": "string", "required": True},
            {"name": "provider", "label": "Provider", "type": "string", "required": True},
            {"name": "full_name", "label": "Full Name", "type": "string", "required": False},
        ]
    },
    ("KE", "mobile_money"): {
        "fields": [
            {"name": "mobile_number", "label": "Mobile Number", "type": "string", "required": True},
            {"name": "full_name", "label": "Full Name", "type": "string", "required": False},
        ]
    },
}

# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------
def normalize_method(method: str) -> str:
    m = (method or "").strip().lower()
    # aliases common across providers
    if m in {"bank", "banktransfer", "bank-transfer"}:
        return "bank_transfer"
    if m in {"momo", "mobilemoney", "mobile-money"}:
        return "mobile_money"
    return m

def normalize_country(code: str) -> str:
    return (code or "").strip().upper()

# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------
def _cache_get(key: str) -> Optional[Any]:
    try:
        return cache.get(key)
    except Exception:
        return None

def _cache_set(key: str, value: Any, ttl: int = META_CACHE_TTL) -> None:
    try:
        cache.set(key, value, ttl)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def get_payout_countries(refresh: bool = False) -> Dict[str, Any]:
    """
    Returns:
      {"countries": [...], "source": "brails|cache|fallback"}
    """
    cache_key = "meta:payout_countries"
    if not refresh:
        cached = _cache_get(cache_key)
        if cached:
            return {"countries": cached, "source": "cache"}

    try:
        s = _session()
        r = s.get(f"{BRAILS_BASE_URL}{ROUTE_PAYOUT_COUNTRIES}", timeout=_timeout())
        if r.ok:
            payload = r.json()
            # Normalize expected shape:
            # Accept either {"data":[...]} or flat [...]
            raw = payload.get("data") if isinstance(payload, dict) else None
            countries = raw if isinstance(raw, list) else (payload if isinstance(payload, list) else [])
            # Normalize method naming to our canonical names
            normed: List[Dict[str, Any]] = []
            for c in countries:
                code = normalize_country(c.get("code") or c.get("country") or "")
                name = c.get("name") or c.get("country_name") or code
                methods_raw = c.get("methods") or c.get("payout_methods") or []
                methods = sorted({normalize_method(m) for m in methods_raw if isinstance(m, str)})
                if code:
                    normed.append({"code": code, "name": name, "methods": methods or ["bank_transfer"]})
            if normed:
                _cache_set(cache_key, normed)
                return {"countries": normed, "source": "brails"}
    except Exception as e:
        logger.warning("get_payout_countries: falling back due to %s", e)

    # Fallback
    _cache_set(cache_key, _FALLBACK_COUNTRIES)
    return {"countries": _FALLBACK_COUNTRIES, "source": "fallback"}

def get_beneficiary_schema(country: str, method: str, refresh: bool = False) -> Dict[str, Any]:
    """
    Returns:
      {"country": "NG", "method": "bank_transfer", "fields": [...], "source": "..."}
    """
    c = normalize_country(country)
    m = normalize_method(method)
    cache_key = f"meta:beneficiary:{c}:{m}"

    if not refresh:
        cached = _cache_get(cache_key)
        if cached:
            return {"country": c, "method": m, "fields": cached, "source": "cache"}

    # Try Brails
    try:
        s = _session()
        params = {"country": c, "method": m}
        r = s.get(f"{BRAILS_BASE_URL}{ROUTE_BENEFICIARY_SCHEMAS}", params=params, timeout=_timeout())
        if r.ok:
            payload = r.json()
            # Normalize to a "fields: []" list; accept common shapes
            data = payload.get("data") if isinstance(payload, dict) else None
            fields = data.get("fields") if isinstance(data, dict) else (
                payload.get("fields") if isinstance(payload, dict) else payload
            )
            # Ensure list
            fields_list = fields if isinstance(fields, list) else []
            # Minimal normalization of each field
            norm_fields: List[Dict[str, Any]] = []
            for f in fields_list:
                if not isinstance(f, dict):
                    continue
                norm_fields.append({
                    "name": f.get("name") or f.get("key") or "",
                    "label": f.get("label") or f.get("title") or (f.get("name") or "").replace("_", " ").title(),
                    "type": (f.get("type") or "string").lower(),
                    "required": bool(f.get("required", True)),
                    **({k: v for k, v in f.items() if k not in {"name", "label", "type", "required"}}),
                })
            if norm_fields:
                _cache_set(cache_key, norm_fields)
                return {"country": c, "method": m, "fields": norm_fields, "source": "brails"}
    except Exception as e:
        logger.warning("get_beneficiary_schema(%s,%s): falling back due to %s", c, m, e)

    # Fallback
    fallback = _FALLBACK_SCHEMAS.get((c, m), {"fields": []})
    fields = fallback.get("fields", [])
    _cache_set(cache_key, fields)
    return {"country": c, "method": m, "fields": fields, "source": "fallback"}
