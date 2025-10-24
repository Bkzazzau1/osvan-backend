# core/views/crypto_views.py
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_DOWN
from datetime import timedelta
from typing import Any, Dict

from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.pagination import PageNumberPagination
from rest_framework.throttling import ScopedRateThrottle

from core.models_crypto import (
    Stablecoin,
    CryptoWallet,
    CryptoTransaction,
    UserCryptoAddress,
)
from core.serializers_crypto import CryptoTransactionSerializer
from core.services.crypto_provider import CryptoProvider


# ---------- Helpers ----------
def _dec(v: Any, default: str = "0") -> Decimal:
    """Safe Decimal conversion with a default fallback."""
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError):
        return Decimal(default)


def _user_has_address(user, addr: str) -> bool:
    """Check if the address belongs to the same user (prevent self-send)."""
    if not addr:
        return False
    return UserCryptoAddress.objects.filter(
        Q(user=user) & (Q(address__iexact=addr) | Q(wallet_address__iexact=addr))
    ).exists()


def _is_blacklisted(addr: str) -> bool:
    """Check if an address is blacklisted in our registry."""
    if not addr:
        return False
    return UserCryptoAddress.objects.filter(
        Q(address__iexact=addr) | Q(wallet_address__iexact=addr),
        Q(is_blacklisted=True) | Q(status__iexact="blacklisted")
    ).exists()


class _TxnPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


# ============================================================
# FE v1 ENDPOINTS (match Flutter CryptoService contract)
# ============================================================

class CryptoCoinsView(APIView):
    """
    GET /api/v1/crypto/coins
    -> { data: [{ticker, network, name}] }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_list"
    throttle_classes = [ScopedRateThrottle]

    def get(self, request):
        qs = Stablecoin.objects.filter(is_active=True).order_by("ticker", "network")
        data = [{"ticker": s.ticker, "network": s.network, "name": s.name} for s in qs]
        return Response({"data": data}, status=200)


class CryptoAddressView(APIView):
    """
    GET /api/v1/crypto/address?coin=USDT&chain=TRON
    -> { ticker, network, address, tag }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_receive"
    throttle_classes = [ScopedRateThrottle]

    def get(self, request):
        coin = str(request.query_params.get("coin") or request.query_params.get("ticker") or "USDT").upper()
        chain = str(request.query_params.get("chain") or "TRON").upper()

        # Generate (or return existing) address from provider
        prov = CryptoProvider(request.user)
        coin, chain, address, tag = prov.generate_address(coin, chain)

        # Upsert wallet & address registry
        w, _ = CryptoWallet.objects.get_or_create(
            user=request.user, ticker=coin, network=chain, defaults={"balance": Decimal("0")}
        )
        if hasattr(w, "address") and address and getattr(w, "address", None) != address:
            w.address = address
            w.save(update_fields=["address"])

        UserCryptoAddress.objects.get_or_create(
            user=request.user, ticker=coin, network=chain, address=address
        )

        return Response({"ticker": coin, "network": chain, "address": address, "tag": tag}, status=200)


class CryptoSendQuoteView(APIView):
    """
    POST /api/v1/crypto/send/quote
    { coin, chain, amount, to }
    -> { quote_id, platform_fee, network_fee, total_debit, expires_at }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_send"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        from uuid import uuid4

        coin = str(request.data.get("coin") or "USDT").upper()
        chain = str(request.data.get("chain") or "TRON").upper()
        to = str(request.data.get("to") or request.data.get("to_address") or "").strip()
        amount = _dec(request.data.get("amount"))

        if not to:
            return Response({"detail": "to is required"}, status=400)
        if amount <= 0:
            return Response({"detail": "amount must be > 0"}, status=400)

        # Fee policy (adjust later or fetch from provider):
        platform_fee = (amount * Decimal("0.008")).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)  # 0.8%
        network_fee = (Decimal("0.5") if chain == "TRON" else Decimal("1.0")).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
        total_debit = (amount + platform_fee + network_fee).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)

        quote_id = f"q_{uuid4().hex}"
        expires_at = now() + timedelta(minutes=2)

        # Keep small quote state in session (swap to Redis/DB later if needed)
        q: Dict[str, Dict[str, str]] = request.session.get("crypto_quotes") or {}
        q[quote_id] = {
            "coin": coin,
            "chain": chain,
            "to": to,
            "amount": str(amount),
            "platform_fee": str(platform_fee),
            "network_fee": str(network_fee),
            "total_debit": str(total_debit),
            "expires_at": expires_at.isoformat(),
        }
        request.session["crypto_quotes"] = q
        request.session.modified = True

        return Response(
            {
                "quote_id": quote_id,
                "platform_fee": str(platform_fee),
                "network_fee": str(network_fee),
                "total_debit": str(total_debit),
                "expires_at": expires_at.isoformat(),
            },
            status=200,
        )


class CryptoSendConfirmView(APIView):
    """
    POST /api/v1/crypto/send/confirm
    { quote_id, pin_or_bio }
    -> { status, ref }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_send"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        import datetime as _dt

        qid = str(request.data.get("quote_id") or request.data.get("quoteId") or "").strip()
        _pin = str(request.data.get("pin_or_bio") or request.data.get("pinOrBio") or "").strip()
        if not qid:
            return Response({"detail": "quote_id is required"}, status=400)

        quotes: Dict[str, Dict[str, str]] = request.session.get("crypto_quotes") or {}
        q = quotes.get(qid)
        if not q:
            return Response({"detail": "quote not found or expired"}, status=400)

        # Expiry check
        try:
            if _dt.datetime.fromisoformat(q["expires_at"]) < now():
                return Response({"detail": "quote expired"}, status=400)
        except Exception:
            pass

        coin, chain, to = q["coin"], q["chain"], q["to"]
        amount = Decimal(q["amount"])
        total_debit = Decimal(q["total_debit"])

        # Pre-flight checks
        if _is_blacklisted(to):
            return Response({"detail": "recipient address not allowed"}, status=403)
        if _user_has_address(request.user, to):
            return Response({"detail": "cannot send to your own address"}, status=400)

        # Debit wallet, create tx, then call provider
        with transaction.atomic():
            w = (
                CryptoWallet.objects
                .select_for_update()
                .filter(user=request.user, ticker=coin, network=chain)
                .first()
            )
            if not w:
                return Response({"detail": "wallet not found"}, status=404)

            bal = Decimal(str(w.balance))
            if bal < total_debit:
                return Response({"detail": "insufficient balance"}, status=400)

            w.balance = bal - total_debit
            w.save(update_fields=["balance"])

            tx = CryptoTransaction.objects.create(
                user=request.user,
                ticker=coin,
                network=chain,
                amount=amount,
                tx_type="send",
                status="processing",
                to_address=to,
                reference=f"SND_{request.user.id}_{qid[:8]}",
            )

        # Provider transfer with resilience
        status_out = "processing"
        try:
            ref = CryptoProvider(request.user).send(coin, chain, to, amount)
            if ref:
                tx.reference = ref
                status_out = "completed"  # keep as completed until webhook is added
        except Exception:
            # keep as 'processing' for later reconciliation
            ref = tx.reference

        tx.status = status_out
        tx.save(update_fields=["reference", "status"])

        # Consume quote
        try:
            quotes.pop(qid, None)
            request.session["crypto_quotes"] = quotes
            request.session.modified = True
        except Exception:
            pass

        return Response({"status": status_out.upper(), "ref": tx.reference}, status=200)


class CryptoBalancesFEView(APIView):
    """
    GET /api/v1/wallets/crypto-balances
    -> { data: [{ticker, network, balance, address}] }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_balances"
    throttle_classes = [ScopedRateThrottle]

    def get(self, request):
        items = []
        qs = CryptoWallet.objects.filter(user=request.user)
        for w in qs:
            addr = getattr(w, "address", None) or getattr(w, "wallet_address", None)
            items.append(
                {
                    "ticker": w.ticker,
                    "network": w.network,
                    "balance": str(w.balance),
                    "address": addr,
                }
            )
        return Response({"data": items}, status=200)


class CryptoTransactionsFEView(APIView):
    """
    GET /api/v1/crypto/transactions?ticker=USDT&type=receive&page=1&page_size=50
    -> paginated { count, next, previous, results: [CryptoTransactionSerializer] }
    """
    permission_classes = [IsAuthenticated]
    throttle_scope = "crypto_transactions"
    throttle_classes = [ScopedRateThrottle]

    def get(self, request):
        qs = CryptoTransaction.objects.filter(user=request.user)

        if (v := request.query_params.get("ticker")):
            qs = qs.filter(ticker__iexact=v)
        if (v := request.query_params.get("network")):
            qs = qs.filter(network__iexact=v)
        if (v := request.query_params.get("status")):
            qs = qs.filter(status__iexact=v)
        if (v := request.query_params.get("type")):
            qs = qs.filter(tx_type__iexact=v)

        qs = qs.order_by("-created_at")
        paginator = _TxnPagination()
        page = paginator.paginate_queryset(qs, request)
        data = CryptoTransactionSerializer(page, many=True).data
        return paginator.get_paginated_response(data)
