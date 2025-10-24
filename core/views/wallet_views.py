# core/views/wallet_views.py
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional, Set

# --- extra std/third-party imports (safe even if not used immediately)
import json
import requests

from django.conf import settings
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt  # noqa: F401
from django.utils.decorators import method_decorator  # noqa: F401
from django.db import transaction as dbtx  # noqa: F401
from django.contrib.auth import get_user_model
from core.services.brails_client import BrailsClient, BrailsError  # noqa: F401

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny  # noqa: F401

from core.utils.idempotency import idempotent  # ✅ idempotent decorator

from core.models import Wallet, Transaction, Card

# --- 4a) Crypto models may be optional in some deployments (guarded import) ---
try:
    from core.models_crypto import CryptoWallet, CryptoTransaction
    CRYPTO_ENABLED = True
except Exception:
    CRYPTO_ENABLED = False
    CryptoWallet = None  # type: ignore
    CryptoTransaction = None  # type: ignore

from core.serializers import WalletSerializer
from core.utils.wallet_transfers import convert_for_wallet_action

# If you have it in your project; harmless if kept imported but unused now.
try:
    from core.models import VirtualAccount  # type: ignore # noqa: F401
except Exception:
    VirtualAccount = None  # type: ignore


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def _parse_amount(raw):
    if raw in (None, ""):
        raise InvalidOperation("empty amount")
    amt = Decimal(str(raw))
    if amt <= 0:
        raise ValueError("non-positive")
    return amt


def _crypto_defaults(request):
    # network can be sent by FE; otherwise use settings.DEFAULT_CRYPTO_NETWORK or TRON
    net = (request.data.get("network") or getattr(settings, "DEFAULT_CRYPTO_NETWORK", "TRON")).upper()
    return {"network": net}


# Brails session scaffolding (ready for use when needed)
User = get_user_model()
BRAILS_BASE = getattr(settings, "BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1")
BRAILS_KEY = getattr(settings, "BRAILS_SECRET_KEY", "")


def _brails_session():
    s = requests.Session()
    s.headers.update(
        {
            "Authorization": f"Bearer {BRAILS_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
    )
    return s


# Allow creating only the currencies you requested
SUPPORTED_CREATE = {"GBP", "EUR", "CNY", "GHS", "XOF"}
_ALIAS_MAP = {
    "RMB": "CNY",
    "CFA": "XOF",
    "CFA_NIGER": "XOF",
}


def _normalize_currency(code: str) -> str:
    c = (code or "").upper()
    return _ALIAS_MAP.get(c, c)


# -------- VirtualAccount model field helpers (schema-safe) --------
def _va_has_model() -> bool:
    return VirtualAccount is not None


def _va_field_names() -> Set[str]:
    if not _va_has_model():
        return set()
    # Only concrete fields (exclude relations)
    return {f.name for f in VirtualAccount._meta.fields}  # type: ignore[attr-defined]


def _va_can_field(name: str) -> bool:
    return name in _va_field_names()


def _va_defaults(provider: str, account_name: str, account_number: str, bank_code: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build defaults for update_or_create guarded by actual model fields.
    """
    d: Dict[str, Any] = {}
    if _va_can_field("provider"):
        d["provider"] = provider
    if _va_can_field("account_name"):
        d["account_name"] = account_name
    if _va_can_field("account_number"):
        d["account_number"] = account_number
    if _va_can_field("bank_code"):
        d["bank_code"] = bank_code
    if _va_can_field("meta"):
        d["meta"] = meta
    return d


def _va_response_dict(va: Any) -> Dict[str, Any]:
    """
    Build response dict from a VirtualAccount instance without assuming fields exist.
    """
    res: Dict[str, Any] = {
        "provider": getattr(va, "provider", None),
        "account_name": getattr(va, "account_name", None),
        "account_number": getattr(va, "account_number", None),
    }
    # Optional fields with safe fallbacks
    res["bank_code"] = getattr(va, "bank_code", "") if _va_can_field("bank_code") else ""
    res["meta"] = getattr(va, "meta", {}) if _va_can_field("meta") else {}
    return res


# ---------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------
class WalletListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        wallets = Wallet.objects.filter(user=request.user)
        serializer = WalletSerializer(wallets, many=True)
        return Response(serializer.data)


class CreateWalletView(APIView):
    """
    POST { "currency": "GBP|EUR|RMB|CNY|GHS|CFA|CFA_NIGER|XOF" }
    - RMB will be normalized to CNY
    - CFA/CFA_NIGER will be normalized to XOF (CFA – Niger Republic)
    Returns: wallet JSON + {"created": bool}
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        code_raw = request.data.get("currency")
        code = _normalize_currency(code_raw)
        if not code:
            return Response({"error": "currency is required"}, status=400)

        if code not in SUPPORTED_CREATE:
            return Response(
                {"error": f"Unsupported currency '{code_raw}'. Allowed: {sorted(SUPPORTED_CREATE)}"},
                status=400,
            )

        wallet, created = Wallet.objects.get_or_create(
            user=request.user,
            currency_code=code,
            defaults={"balance": Decimal("0")},
        )
        data = WalletSerializer(wallet).data
        data["created"] = created
        return Response(data, status=201 if created else 200)


class AddMoneyView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent (funding)
    @idempotent()
    def post(self, request):
        currency = (request.data.get("currency") or "").upper()
        amount_raw = request.data.get("amount")
        description = request.data.get("description", "")

        if not currency or amount_raw in (None, ""):
            return Response({"error": "Currency and amount are required."}, status=400)

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount format."}, status=400)

        wallet = Wallet.objects.filter(user=request.user, currency_code=currency).first()
        if not wallet:
            return Response({"error": "Wallet not found for this currency."}, status=404)

        wallet.balance += amount
        wallet.save(update_fields=["balance"])

        Transaction.objects.create(
            wallet=wallet,
            tx_type="add",
            amount=amount,
            currency=currency,
            description=description,
        )

        return Response(
            {
                "message": "Wallet funded successfully.",
                "new_balance": str(wallet.balance),
            }
        )


class WalletToCardTransferView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        wallet_currency = (request.data.get("currency") or "").upper()
        card_id = request.data.get("card_id")
        amount_raw = request.data.get("amount")

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount."}, status=400)

        wallet = Wallet.objects.filter(user=request.user, currency_code=wallet_currency).first()
        if not wallet:
            return Response({"error": "Wallet not found."}, status=404)

        card = Card.objects.filter(id=card_id, user=request.user).first()
        if not card:
            return Response({"error": "Card not found."}, status=404)

        try:
            converted_amount, fee, total_deduction = convert_for_wallet_action(
                wallet.currency_code, "USD", amount, usd_card_only=True
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=400)

        if wallet.balance < total_deduction:
            return Response({"error": "Insufficient wallet balance."}, status=400)

        wallet.balance -= total_deduction
        card.balance += converted_amount
        wallet.save(update_fields=["balance"])
        card.save(update_fields=["balance"])

        # Represent as a send from this wallet
        Transaction.objects.create(
            wallet=wallet,
            tx_type="send",
            amount=amount,
            currency=wallet.currency_code,
            description=f"Transfer to card {card_id} (converted to USD {converted_amount}, fee: {fee})",
        )

        return Response(
            {
                "message": "Transfer to card successful.",
                "wallet_new_balance": str(wallet.balance),
                "card_new_balance": str(card.balance),
                "converted_amount_usd": str(converted_amount),
                "fee": str(fee),
            }
        )


class CardToWalletTransferView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        wallet_currency = (request.data.get("currency") or "").upper()
        card_id = request.data.get("card_id")
        amount_raw = request.data.get("amount")

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount."}, status=400)

        wallet = Wallet.objects.filter(user=request.user, currency_code=wallet_currency).first()
        if not wallet:
            return Response({"error": "Wallet not found."}, status=404)

        card = Card.objects.filter(id=card_id, user=request.user).first()
        if not card:
            return Response({"error": "Card not found."}, status=404)

        try:
            converted_amount, fee, total_deduction = convert_for_wallet_action(
                "USD", wallet.currency_code, amount, usd_card_only=True
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=400)

        if card.balance < total_deduction:
            return Response({"error": "Insufficient card balance."}, status=400)

        card.balance -= total_deduction
        wallet.balance += converted_amount
        card.save(update_fields=["balance"])
        wallet.save(update_fields=["balance"])

        # Wallet received funds
        Transaction.objects.create(
            wallet=wallet,
            tx_type="receive",
            amount=converted_amount,
            currency=wallet.currency_code,
            description=f"Received from card {card_id} (converted from USD {amount}, fee: {fee})",
        )

        return Response(
            {
                "message": "Transfer from card successful.",
                "wallet_new_balance": str(wallet.balance),
                "card_new_balance": str(card.balance),
                "converted_amount": str(converted_amount),
                "fee": str(fee),
            }
        )


class WalletTransferView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        from_currency = (request.data.get("from_currency") or "").upper()
        to_currency = (request.data.get("to_currency") or "").upper()
        amount_raw = request.data.get("amount")

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount."}, status=400)

        from_wallet = Wallet.objects.filter(user=request.user, currency_code=from_currency).first()
        to_wallet = Wallet.objects.filter(user=request.user, currency_code=to_currency).first()
        if not from_wallet or not to_wallet:
            return Response({"error": "Wallet not found."}, status=404)

        try:
            amount_converted, fee, total_deduction = convert_for_wallet_action(
                from_currency, to_currency, amount
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=400)

        if from_wallet.balance < total_deduction:
            return Response({"error": "Insufficient balance."}, status=400)

        from_wallet.balance -= total_deduction
        to_wallet.balance += amount_converted
        from_wallet.save(update_fields=["balance"])
        to_wallet.save(update_fields=["balance"])

        # Represent as a conversion on the source wallet
        Transaction.objects.create(
            wallet=from_wallet,
            tx_type="convert",
            amount=amount,
            currency=from_currency,
            description=f"Transferred to {to_currency} wallet (converted: {amount_converted}, fee: {fee})",
        )

        return Response(
            {
                "message": "Wallet transfer successful",
                "from_wallet_balance": str(from_wallet.balance),
                "to_wallet_balance": str(to_wallet.balance),
                "converted_amount": str(amount_converted),
                "fee": str(fee),
            }
        )


class FiatToCryptoTransferView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        # --- 4b) Short-circuit if crypto module isn't enabled ---
        if not CRYPTO_ENABLED:
            return Response({"error": "crypto module not enabled"}, status=501)
        # Help the type checker: from here, crypto models are guaranteed available
        assert CryptoWallet is not None and CryptoTransaction is not None

        fiat_currency = (request.data.get("currency") or "").upper()
        crypto_ticker = (request.data.get("crypto_currency") or "").upper()
        amount_raw = request.data.get("amount")
        defaults = _crypto_defaults(request)
        network = defaults["network"]

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount."}, status=400)

        fiat_wallet = Wallet.objects.filter(user=request.user, currency_code=fiat_currency).first()
        if not fiat_wallet:
            return Response({"error": "Fiat wallet not found."}, status=404)

        try:
            amount_crypto, fee, total_deduction = convert_for_wallet_action(
                fiat_currency, crypto_ticker, amount
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=400)

        if fiat_wallet.balance < total_deduction:
            return Response({"error": "Insufficient balance."}, status=400)

        fiat_wallet.balance -= total_deduction
        fiat_wallet.save(update_fields=["balance"])

        crypto_wallet, _ = CryptoWallet.objects.get_or_create(
            user=request.user, ticker=crypto_ticker, network=network
        )
        crypto_wallet.balance += amount_crypto
        crypto_wallet.save(update_fields=["balance"])

        # Record fiat-side conversion
        Transaction.objects.create(
            wallet=fiat_wallet,
            tx_type="convert",
            amount=amount,
            currency=fiat_currency,
            description=f"Converted to {crypto_ticker} {amount_crypto} on {network}, fee: {fee}",
        )

        # Record crypto receive
        CryptoTransaction.objects.create(
            user=request.user,
            ticker=crypto_ticker,
            network=network,
            amount=amount_crypto,
            tx_type="receive",
            # status default 'processing' is fine
            review_status="auto_clear",
            review_note=f"From fiat conversion of {fiat_currency} {amount}",
        )

        return Response(
            {
                "message": "Fiat to crypto transfer successful",
                "fiat_wallet_balance": str(fiat_wallet.balance),
                "crypto_wallet_balance": str(crypto_wallet.balance),
                "converted_amount": str(amount_crypto),
                "network": network,
                "fee": str(fee),
            }
        )


class CryptoToFiatTransferView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        # --- 4b) Short-circuit if crypto module isn't enabled ---
        if not CRYPTO_ENABLED:
            return Response({"error": "crypto module not enabled"}, status=501)
        # Help the type checker: from here, crypto models are guaranteed available
        assert CryptoWallet is not None and CryptoTransaction is not None

        crypto_ticker = (request.data.get("crypto_currency") or "").upper()
        fiat_currency = (request.data.get("currency") or "").upper()
        amount_raw = request.data.get("amount")
        defaults = _crypto_defaults(request)
        network = defaults["network"]

        try:
            amount = _parse_amount(amount_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount."}, status=400)

        crypto_wallet = CryptoWallet.objects.filter(
            user=request.user, ticker=crypto_ticker, network=network
        ).first()
        if not crypto_wallet:
            return Response({"error": "Crypto wallet not found."}, status=404)

        try:
            amount_fiat, fee, total_deduction = convert_for_wallet_action(
                crypto_ticker, fiat_currency, amount
            )
        except ValueError as e:
            return Response({"error": str(e)}, status=400)

        if crypto_wallet.balance < total_deduction:
            return Response({"error": "Insufficient crypto balance."}, status=400)

        crypto_wallet.balance -= total_deduction
        crypto_wallet.save(update_fields=["balance"])

        fiat_wallet, _ = Wallet.objects.get_or_create(user=request.user, currency_code=fiat_currency)
        fiat_wallet.balance += amount_fiat
        fiat_wallet.save(update_fields=["balance"])

        # Record crypto send
        CryptoTransaction.objects.create(
            user=request.user,
            ticker=crypto_ticker,
            network=network,
            amount=amount,
            tx_type="send",
            review_status="auto_clear",
            review_note=f"Converted to {fiat_currency} {amount_fiat}, fee: {fee}",
        )

        # Record fiat receive
        Transaction.objects.create(
            wallet=fiat_wallet,
            tx_type="convert",
            amount=amount_fiat,
            currency=fiat_currency,
            description=f"From crypto conversion of {crypto_ticker} {amount} on {network}",
        )

        return Response(
            {
                "message": "Crypto to fiat transfer successful",
                "fiat_wallet_balance": str(fiat_wallet.balance),
                "crypto_wallet_balance": str(crypto_wallet.balance),
                "converted_amount": str(amount_fiat),
                "network": network,
                "fee": str(fee),
            }
        )
