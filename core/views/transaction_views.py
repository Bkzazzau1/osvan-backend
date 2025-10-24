# core/views/transaction_views.py  — PATCH

from __future__ import annotations
from datetime import datetime
from itertools import chain
from typing import Any, Dict, List, cast

from django.db.models import Q
from django.utils.timezone import now
from django.utils.dateparse import parse_datetime

from rest_framework import status, generics
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from core.models import Transaction
from core.models_crypto import CryptoTransaction
from core.serializers import TransactionSerializer
from core.serializers_crypto import CryptoTransactionSerializer


def _has_field(Model, name: str) -> bool:
    try:
        return any(getattr(f, "name", None) == name for f in Model._meta.get_fields())
    except Exception:
        return False


# NEW: unify payload for Flutter (single shape)
def _normalize_tx(item: Dict[str, Any]) -> Dict[str, Any]:
    """
    Returns a unified dict the Flutter app expects:

      id: str
      type: str          (credit|debit|send|receive) – best-effort from source
      amount: float
      currency: str      (e.g., NGN, USD, USDT)
      created_at: ISO8601
      narration: str|None
      category: 'fiat'|'crypto'
    """
    out: Dict[str, Any] = {}

    # id
    out["id"] = str(item.get("id") or item.get("pk") or "")

    # ---- type
    # prefer explicit fields if present
    t_candidates = [
        item.get("type"),
        item.get("direction"),
        item.get("txn_type"),
        item.get("kind"),
        item.get("status_type"),
        item.get("action"),  # sometimes crypto uses 'send'/'receive'
    ]
    t = next((str(v).lower() for v in t_candidates if v), "transaction")
    # map a few common values to debit/credit label family
    if t in {"out", "debit", "send", "withdraw"}:
        t = "debit"
    elif t in {"in", "credit", "receive", "deposit", "topup"}:
        t = "credit"
    out["type"] = t

    # ---- amount
    amt = item.get("amount")
    if amt is None:
        amt = item.get("amount_major")  # if you have separate major/minor
    try:
        out["amount"] = float(amt)
    except Exception:
        # try minor units
        minor = item.get("amount_minor")
        out["amount"] = (float(minor) / 100.0) if isinstance(minor, (int, float)) else 0.0

    # ---- currency
    out["currency"] = (
        item.get("currency")
        or item.get("currency_code")
        or item.get("ticker")       # e.g., USDT
        or item.get("fiat_currency")
        or ""
    )

    # ---- narration / description
    out["narration"] = (
        item.get("narration")
        or item.get("description")
        or item.get("memo")
        or None
    )

    # ---- created_at (ISO8601)
    # crypto often: createdAt, timestamp; fiat often: created_at or date+time
    dt = (
        item.get("created_at")
        or item.get("createdAt")
        or item.get("timestamp")
        or item.get("created")
    )
    if isinstance(dt, str):
        parsed = parse_datetime(dt)
        if parsed:
            out["created_at"] = parsed.isoformat()
        else:
            out["created_at"] = dt  # leave as-is
    elif isinstance(dt, datetime):
        out["created_at"] = dt.isoformat()
    else:
        # try fiat date+time strings: 'YYYY-MM-DD' + 'HH:MM AM/PM'
        d, tme = item.get("date"), item.get("time")
        if isinstance(d, str) and isinstance(tme, str):
            try:
                out["created_at"] = datetime.strptime(f"{d} {tme}", "%Y-%m-%d %I:%M %p").isoformat()
            except Exception:
                out["created_at"] = now().isoformat()
        elif isinstance(d, str):
            try:
                out["created_at"] = datetime.strptime(d, "%Y-%m-%d").isoformat()
            except Exception:
                out["created_at"] = now().isoformat()
        else:
            out["created_at"] = now().isoformat()

    # keep category if caller already set it
    if "category" in item:
        out["category"] = item["category"]

    return out


class TransactionListView(generics.ListAPIView):
    """
    GET /api/v1/transactions/?include=all|fiat|crypto&limit=100&offset=0&order=desc
    # also supports page/page_size (translated to limit/offset)
    """
    permission_classes = [IsAuthenticated]

    def list(self, request, *args, **kwargs):
        user = request.user
        include = (request.query_params.get("include") or "all").lower()
        order = (request.query_params.get("order") or "desc").lower()

        # --- accept both styles
        page = request.query_params.get("page")
        page_size = request.query_params.get("page_size")

        try:
            if page and page_size:
                page_i = max(int(page), 1)
                size_i = max(int(page_size), 1)
                limit = size_i
                offset = (page_i - 1) * size_i
            else:
                limit = int(request.query_params.get("limit") or 100)
                offset = int(request.query_params.get("offset") or 0)
        except Exception:
            return Response({"error": "Invalid pagination values"}, status=status.HTTP_400_BAD_REQUEST)

        include_fiat = include in ("all", "fiat")
        include_crypto = include in ("all", "crypto")

        # ----- Fiat -----
        fiat_serialized: List[Dict[str, Any]] = []
        if include_fiat:
            fiat_qs = (
                Transaction.objects
                .select_related("wallet")
                .filter(wallet__user=user)
            )
            fiat_ser = TransactionSerializer(fiat_qs, many=True)
            fiat_serialized = cast(List[Dict[str, Any]], list(fiat_ser.data))
            for tx in fiat_serialized:
                tx["category"] = "fiat"

        # ----- Crypto -----
        crypto_serialized: List[Dict[str, Any]] = []
        if include_crypto:
            crypto_qs = CryptoTransaction.objects.all()
            if _has_field(CryptoTransaction, "sender") and _has_field(CryptoTransaction, "receiver"):
                crypto_qs = crypto_qs.filter(Q(sender=user) | Q(receiver=user))
            elif _has_field(CryptoTransaction, "user"):
                crypto_qs = crypto_qs.filter(user=user)
            else:
                crypto_qs = crypto_qs.filter(sender=user) if _has_field(CryptoTransaction, "sender") else crypto_qs.none()

            crypto_ser = CryptoTransactionSerializer(crypto_qs, many=True)
            crypto_serialized = cast(List[Dict[str, Any]], list(crypto_ser.data))
            for tx in crypto_serialized:
                tx["category"] = "crypto"

        # ----- Merge -----
        all_tx: List[Dict[str, Any]] = list(chain(fiat_serialized, crypto_serialized))

        # ----- Sort by best-effort date key -----
        def _sort_key(item: Dict[str, Any]):
            v = item.get("createdAt") or item.get("created_at") or item.get("timestamp") or item.get("created")
            if isinstance(v, str):
                dt = parse_datetime(v)
                if dt:
                    return dt
            d, tme = item.get("date"), item.get("time")
            if isinstance(d, str) and isinstance(tme, str):
                try:
                    return datetime.strptime(f"{d} {tme}", "%Y-%m-%d %I:%M %p")
                except Exception:
                    pass
            if isinstance(d, str):
                try:
                    return datetime.strptime(d, "%Y-%m-%d")
                except Exception:
                    pass
            return now()

        all_tx.sort(key=_sort_key, reverse=(order != "asc"))

        # ----- Normalize -> unified shape for Flutter -----
        unified = [_normalize_tx(x) for x in all_tx]

        # ----- Paginate -----
        total = len(unified)
        start = max(offset, 0)
        end = max(start + max(limit, 0), start)
        page_items = unified[start:end]

        # Provide DRF-style extras when page/page_size used
        next_url = prev_url = None
        if page and page_size:
            page_i = max(int(page), 1)
            size_i = max(int(page_size), 1)
            # naive next/prev calculation (caller usually increments page)
            if end < total:
                next_url = f"?page={page_i+1}&page_size={size_i}&include={include}&order={order}"
            if start > 0:
                prev_url = f"?page={max(page_i-1,1)}&page_size={size_i}&include={include}&order={order}"

        return Response(
            {
                "count": total,
                "next": next_url,
                "previous": prev_url,
                "offset": start,
                "limit": end - start,
                "results": page_items,
            },
            status=status.HTTP_200_OK,
        )
