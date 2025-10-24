# core/utils/currency.py
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict
from django.conf import settings

try:
    from core.models import ExchangeRate  # DB model
except Exception:
    ExchangeRate = None  # type: ignore

SUPPORTED_CURRENCIES = {
    "NGN","USD","EUR","GBP","KES","GHS","UGX","XOF","XAF","RWF","CNY"  # include CNY
}

def _q2(x: Decimal) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def _db_rates() -> Dict[str, Decimal]:
    """
    Return a USD-pivot dict { "USD":1, "NGN":1600, ... } based on ExchangeRate rows,
    interpreting each row as 1 USD = X <currency>.
    """
    out: Dict[str, Decimal] = {}
    if not ExchangeRate:
        return out
    try:
        # Prefer normalized USD pivot in DB (from_currency='USD')
        rows = ExchangeRate.objects.filter(from_currency__iexact="USD")
        if not rows.exists():
            return out
        out["USD"] = Decimal("1")
        for r in rows:
            out[r.to_currency.upper()] = Decimal(str(r.rate))
        return out
    except Exception:
        return {}

def _settings_rates() -> Dict[str, Decimal]:
    raw = getattr(settings, "EXCHANGE_RATES", None)
    if not raw:
        raw = {"USD":1,"NGN":1600,"KES":128,"GHS":15.5,"UGX":3800,"XOF":610,"XAF":600,"EUR":0.92,"GBP":0.77,"RWF":1300,"CNY":7.2}
    return {k.upper(): Decimal(str(v)) for k, v in raw.items()}

def _get_rates() -> Dict[str, Decimal]:
    db = _db_rates()
    return db if db else _settings_rates()

def _require_currency(code: str):
    code = (code or "").upper()
    if code not in SUPPORTED_CURRENCIES:
        raise ValueError(f"Unsupported currency: {code}")
    return code

def to_usd(amount: Decimal, currency: str) -> Decimal:
    currency = _require_currency(currency)
    rates = _get_rates()
    if currency == "USD":
        return _q2(amount)
    if currency not in rates:
        raise ValueError(f"Missing rate for {currency}")
    return _q2(Decimal(str(amount)) / rates[currency])

def from_usd(usd_amount: Decimal, currency: str) -> Decimal:
    currency = _require_currency(currency)
    rates = _get_rates()
    if currency == "USD":
        return _q2(usd_amount)
    if currency not in rates:
        raise ValueError(f"Missing rate for {currency}")
    return _q2(Decimal(str(usd_amount)) * rates[currency])

def convert_amount(from_currency: str, to_currency: str, amount: Decimal) -> Decimal:
    from_currency = _require_currency(from_currency)
    to_currency = _require_currency(to_currency)
    amount = Decimal(str(amount))
    if amount < 0:
        raise ValueError("Amount must be >= 0")
    if from_currency == to_currency:
        return _q2(amount)
    usd = to_usd(amount, from_currency)
    return _q2(from_usd(usd, to_currency))
