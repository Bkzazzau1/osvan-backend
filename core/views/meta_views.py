# core/views/meta_views.py
from __future__ import annotations

from typing import Optional, Dict, Any, List
from django.conf import settings
from django.core.cache import cache
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status

from core.services.brails_meta_service import (
    list_payout_countries,
    get_beneficiary_schema,
)

# TTL: prefer settings.META_CACHE_TTL, fallback to 24h
CACHE_TTL = int(getattr(settings, "META_CACHE_TTL", 60 * 60 * 24))  # seconds


def _as_bool(v: Optional[str]) -> bool:
    if v is None:
        return False
    return str(v).strip().lower() in {"1", "true", "yes", "y"}

def _normalize_method(method: str) -> str:
    m = (method or "").strip().lower()
    if m in {"bank", "banktransfer", "bank-transfer"}:
        return "bank_transfer"
    if m in {"momo", "mobilemoney", "mobile-money"}:
        return "mobile_money"
    return m

def _normalize_country(code: str) -> str:
    return (code or "").strip().upper()


class PayoutCountriesView(APIView):
    """
    GET /api/v1/meta/payout-countries/?refresh=1

    Response:
    {
      "countries": [
        {"code": "NG", "name": "Nigeria", "methods": ["bank_transfer", "mobile_money"]},
        ...
      ],
      "source": "cache|live"
    }
    """
    permission_classes = [AllowAny]

    def get(self, request):
        refresh = _as_bool(request.query_params.get("refresh"))
        cache_key = "meta:payout_countries:v1"

        if not refresh:
            cached = cache.get(cache_key)
            if cached:
                return Response({"countries": cached, "source": "cache"})

        try:
            data = list_payout_countries()  # expected to return a list
        except Exception as e:
            # If upstream fails and we have a cache, serve it
            cached = cache.get(cache_key)
            if cached:
                return Response({"countries": cached, "source": "cache"}, status=status.HTTP_200_OK)
            return Response({"error": str(e)}, status=status.HTTP_502_BAD_GATEWAY)

        # Normalize shape just in case provider fields differ
        normed: List[Dict[str, Any]] = []
        for c in (data or []):
            if not isinstance(c, dict):
                continue
            code = _normalize_country(c.get("code") or c.get("country") or "")
            name = (c.get("name") or c.get("country_name") or code).strip()
            methods_raw = c.get("methods") or c.get("payout_methods") or []
            methods = sorted({ _normalize_method(m) for m in methods_raw if isinstance(m, str) })
            if code:
                normed.append({"code": code, "name": name, "methods": methods or ["bank_transfer"]})

        cache.set(cache_key, normed, CACHE_TTL)
        return Response({"countries": normed, "source": "live"})


class BeneficiarySchemaView(APIView):
    """
    GET /api/v1/meta/beneficiary-schema/?country=NG&method=bank_transfer&refresh=1

    Response:
    {
      "country": "NG",
      "method": "bank_transfer",
      "fields": [{name,label,type,required,...}],
      "source": "cache|live"
    }
    """
    permission_classes = [AllowAny]

    def get(self, request):
        country_raw = request.query_params.get("country")
        method_raw = request.query_params.get("method")
        refresh = _as_bool(request.query_params.get("refresh"))

        if not country_raw or not method_raw:
            return Response(
                {"error": "country and method are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        country = _normalize_country(country_raw)
        method = _normalize_method(method_raw)

        cache_key = f"meta:beneficiary_schema:v1:{country}:{method}"

        if not refresh:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(
                    {"country": country, "method": method, "fields": cached, "source": "cache"},
                    status=status.HTTP_200_OK,
                )

        try:
            fields = get_beneficiary_schema(country, method)  # should return a list (or dict with "fields")
        except Exception as e:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(
                    {"country": country, "method": method, "fields": cached, "source": "cache"},
                    status=status.HTTP_200_OK,
                )
            return Response({"error": str(e)}, status=status.HTTP_502_BAD_GATEWAY)

        # Accept either a plain list or {"fields": [...]}
        fields_list = []
        if isinstance(fields, dict) and "fields" in fields:
            fields_list = fields.get("fields") or []
        elif isinstance(fields, list):
            fields_list = fields

        # Normalize each field
        norm_fields: List[Dict[str, Any]] = []
        for f in (fields_list or []):
            if not isinstance(f, dict):
                continue
            name = (f.get("name") or f.get("key") or "").strip()
            label = (f.get("label") or f.get("title") or name.replace("_", " ").title()).strip()
            ftype = (f.get("type") or "string").strip().lower()
            required = bool(f.get("required", True))
            # preserve extra keys without clobbering normalized ones
            extra = {k: v for k, v in f.items() if k not in {"name", "key", "label", "title", "type", "required"}}
            norm_fields.append({"name": name, "label": label, "type": ftype, "required": required, **extra})

        cache.set(cache_key, norm_fields, CACHE_TTL)
        return Response(
            {"country": country, "method": method, "fields": norm_fields, "source": "live"},
            status=status.HTTP_200_OK,
        )
