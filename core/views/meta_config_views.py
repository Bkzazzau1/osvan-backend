from __future__ import annotations
from typing import Dict, Optional

from django.conf import settings
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.models import FeatureFlag, AppSetting, ConversionSettings, ExchangeRate


def _get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    try:
        return AppSetting.objects.get(key=key).value
    except AppSetting.DoesNotExist:
        return default


def _get_flag(key: str, default: bool = False) -> bool:
    try:
        return FeatureFlag.objects.get(key=key).enabled
    except FeatureFlag.DoesNotExist:
        return default


def _rates_dict() -> Dict[str, str]:
    """
    Returns a dict like {"USD": "1", "NGN": "1600.0", ...}
    Prefers DB ExchangeRate rows where from_currency=USD.
    Falls back to settings.EXCHANGE_RATES (or {"USD": 1}).
    """
    out: Dict[str, str] = {}
    rows = ExchangeRate.objects.filter(from_currency__iexact="USD")
    if rows.exists():
        out["USD"] = "1"
        for r in rows:
            # normalize currency codes to upper and values to string
            out[r.to_currency.upper()] = str(r.rate)
        return out

    # Fallback to settings (optional simple seed)
    for k, v in getattr(settings, "EXCHANGE_RATES", {"USD": 1}).items():
        out[str(k).upper()] = str(v)
    return out


class AppConfigView(APIView):
    """
    Read-only control endpoint that the Flutter app can poll on startup.
    No auth required; only exposes non-sensitive toggles and defaults.
    """
    permission_classes = [AllowAny]

    def get(self, request):
        conv = ConversionSettings.objects.first()
        fee_pct = getattr(conv, "fee_percentage", 2.0)

        data = {
            # Feature toggles (controlled in Django Admin → FeatureFlag/AppSetting)
            "features": {
                "card_fund_enabled": _get_flag("card_fund_enabled", True),
                "card_withdraw_enabled": _get_flag("card_withdraw_enabled", True),
                "usd_card_only": (_get_setting("usd_card_only", "true") or "true").lower() == "true",
                # add more flags as needed:
                # "crypto_enabled": _get_flag("crypto_enabled", False),
                # "bills_enabled": _get_flag("bills_enabled", True),
            },

            # App defaults (values as strings to keep FE parsing simple)
            "defaults": {
                "default_card_currency": _get_setting("default_card_currency", "USD"),
                "min_close_balance_usd": _get_setting("min_close_balance_usd", "1.00"),
            },

            # Economics (conversion fee + basic FX table 1 USD = X <ccy>)
            "conversion": {
                "fee_percentage": fee_pct,
                "rates": _rates_dict(),
            },
        }
        return Response(data)
