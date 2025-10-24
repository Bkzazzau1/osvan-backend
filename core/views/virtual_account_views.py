# core/views/virtual_account_views.py
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional
import hmac
import hashlib
import json

import requests
from django.conf import settings
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth import get_user_model
from django.db import transaction as dbtx
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.decorators import api_view, permission_classes

from core.models import VirtualAccount, Wallet, Transaction
from core.serializers import VirtualAccountSerializer

User = get_user_model()

# ----------------------------- Brails config -----------------------------
BRAILS_BASE_URL = getattr(settings, "BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1")
BRAILS_SECRET   = getattr(settings, "BRAILS_SECRET_KEY", "")
BRAILS_WEBHOOK_SECRET = getattr(settings, "BRAILS_WEBHOOK_SECRET", None)  # optional signing

def _brails_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Authorization": f"Bearer {BRAILS_SECRET}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    return s

# ----------------------------- Helpers -----------------------------------
def _parse_amount(raw: Any) -> Decimal:
    if raw in (None, ""):
        raise InvalidOperation("empty amount")
    amt = Decimal(str(raw))
    if amt <= 0:
        raise ValueError("non-positive")
    return amt

def _ensure_ngn_wallet(user: User) -> Wallet:
    wallet, _ = Wallet.objects.get_or_create(
        user=user,
        currency_code="NGN",
        defaults={"balance": Decimal("0")}
    )
    return wallet

def _safe_user_full_name(user: User) -> Optional[str]:
    fn = getattr(user, "first_name", None) or ""
    ln = getattr(user, "last_name", None) or ""
    full = f"{fn} {ln}".strip()
    return full or None

def _safe_user_email(user: User) -> Optional[str]:
    return getattr(user, "email", None)

def _model_field_names(model) -> set[str]:
    return {f.name for f in model._meta.get_fields()}

def _filtered_defaults_for_va(payload: Dict[str, Any]) -> Dict[str, Any]:
    allowed = _model_field_names(VirtualAccount)
    return {k: v for k, v in payload.items() if k in allowed}

def _map_brails_va_to_defaults(payload: dict[str, Any], user: User) -> Dict[str, Any]:
    bank_name = (
        payload.get("bankName")
        or payload.get("bank_name")
        or payload.get("provider")
        or "BRAILS"
    )
    account_name = (
        payload.get("accountName")
        or payload.get("account_name")
        or _safe_user_full_name(user)
        or _safe_user_email(user)
        or "Osvan User"
    )
    account_number = (
        payload.get("accountNumber")
        or payload.get("account_number")
        or payload.get("number")
        or ""
    )
    bank_code = payload.get("bankCode") or payload.get("bank_code") or ""

    superset = {
        "provider": bank_name,
        "bank_name": bank_name,
        "account_name": account_name,
        "account_number": account_number,
        "bank_code": bank_code,
        "currency": "NGN",
        "meta": payload,
    }
    return _filtered_defaults_for_va(superset)

def _va_response_shape(va: VirtualAccount) -> dict:
    has = _model_field_names(VirtualAccount)

    provider = getattr(va, "provider", None)
    if not provider and "bank_name" in has:
        provider = getattr(va, "bank_name", None)
    provider = provider or "BRAILS"

    body = {
        "provider": provider,
        "account_name": getattr(va, "account_name", ""),
        "account_number": getattr(va, "account_number", ""),
    }

    if "bank_code" in has:
        body["bank_code"] = getattr(va, "bank_code", "") or ""
    if "meta" in has:
        body["meta"] = getattr(va, "meta", {}) or {}

    return body

def _verify_webhook_signature(raw_body: bytes, header_sig: Optional[str]) -> bool:
    """Optional: HMAC SHA256 verification if BRAILS_WEBHOOK_SECRET is set."""
    if not BRAILS_WEBHOOK_SECRET:
        return True
    if not header_sig:
        return False
    digest = hmac.new(
        BRAILS_WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256
    ).hexdigest()
    # some providers prefix "sha256="; accept either raw or prefixed
    return header_sig == digest or header_sig == f"sha256={digest}"

# ----------------------------- Views --------------------------------------
class VirtualAccountView(APIView):
    """
    NGN Virtual Account (Nigeria-only)
    GET  -> return user's VA if exists
    POST -> ensure NGN wallet; fetch or create VA from Brails; save locally (schema-safe)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        va = VirtualAccount.objects.filter(user=request.user).first()
        if not va:
            return Response({"detail": "Virtual account not found."}, status=404)
        return Response(_va_response_shape(va))

    def post(self, request):
        # Ensure NGN wallet exists for the user
        _ensure_ngn_wallet(request.user)

        existing = VirtualAccount.objects.filter(user=request.user).first()
        if existing:
            return Response(_va_response_shape(existing))

        s = _brails_session()

        # Try listing and matching by user id/email (tenants differ)
        try:
            r = s.get(f"{BRAILS_BASE_URL}/virtual-accounts", timeout=20)
            r.raise_for_status()
            payload = r.json()
        except requests.RequestException as e:
            return Response({"detail": f"VA lookup failed: {e}"}, status=202)

        items = payload.get("data") or payload
        uid = str(getattr(request.user, "id", ""))

        user_email = _safe_user_email(request.user)
        match = None
        for x in (items or []):
            if (
                str(x.get("customerId") or "") == uid
                or str(x.get("customer_id") or "") == uid
                or str(x.get("customerReference") or "") == uid
                or str(x.get("customer_reference") or "") == uid
                or (user_email and str(x.get("email") or "") == user_email)
            ):
                match = x
                break

        # Creation endpoint (uncomment when tenant allows creating directly)
        # if not match:
        #     try:
        #         create = s.post(
        #             f"{BRAILS_BASE_URL}/virtual-accounts",
        #             json={
        #                 "customerId": uid,
        #                 "customerName": _safe_user_full_name(request.user) or "Osvan User",
        #                 "currency": "NGN",
        #             },
        #             timeout=20,
        #         )
        #         create.raise_for_status()
        #         cp = create.json()
        #         match = cp.get("data") or cp
        #     except requests.RequestException:
        #         pass

        if not match:
            return Response({"detail": "Virtual account not issued yet. Please try again later."}, status=202)

        defaults = _map_brails_va_to_defaults(match, request.user)
        va, _ = VirtualAccount.objects.update_or_create(
            user=request.user,
            defaults=defaults,
        )
        return Response(_va_response_shape(va), status=201)

class AdminVirtualAccountList(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        qs = VirtualAccount.objects.all().order_by("-id")
        serializer = VirtualAccountSerializer(qs, many=True)
        return Response(serializer.data)

@csrf_exempt
@api_view(["POST"])
@permission_classes([])  # AllowAny; add network/IP allowlist if possible
def brails_webhook(request):
    """
    Expected payload variants (tenants differ):
    {
      "account_number": "0123456789",
      "amount": "5000.00",
      "currency": "NGN",
      "customer_reference": "123",   # maps to our user.id
      "reference": "BRAILS_REF_ABC123",
      "narration": "Deposit from John Doe",
      "bank_name": "Providus Bank"
    }
    """
    raw = request.body or b""
    sig = request.headers.get("X-Brails-Signature")  # if provider sends a signature header
    if not _verify_webhook_signature(raw, sig):
        return Response({"error": "invalid signature"}, status=401)

    try:
        data: Dict[str, Any] = request.data or json.loads(raw.decode("utf-8"))
    except Exception:
        return Response({"error": "invalid JSON"}, status=400)

    try:
        acct_no = data.get("account_number") or data.get("accountNumber")
        ref     = data.get("reference") or data.get("tx_ref") or data.get("id") or ""
        amt_raw = data.get("amount")
        curr    = (data.get("currency") or "NGN").upper()
        customer_ref = data.get("customer_reference") or data.get("customerReference")

        if not acct_no:
            return Response({"error": "missing account_number"}, status=400)

        # Find VA first (preferred)
        va = VirtualAccount.objects.filter(account_number=acct_no).first()

        user: Optional[User] = None
        if va:
            user = va.user
        elif customer_ref:
            try:
                user = User.objects.get(id=str(customer_ref))
            except User.DoesNotExist:
                user = None

        if not user:
            return Response({"error": "user not found for this VA/webhook"}, status=404)

        try:
            amt = _parse_amount(amt_raw)
        except (InvalidOperation, ValueError):
            return Response({"error": "invalid amount"}, status=400)

        if curr != "NGN":
            return Response({"error": f"unsupported currency {curr}"}, status=400)

        # Atomic balance update to avoid race conditions on concurrent deposits
        with dbtx.atomic():
            wallet = _ensure_ngn_wallet(user)
            # Optional stronger idempotency if you have a unique reference field
            # Try meta/reference if exists, else fall back to description contains
            tx_qs = Transaction.objects.filter(wallet=wallet, tx_type="add", currency="NGN")
            has_meta = "meta" in _model_field_names(Transaction)
            has_reference = "reference" in _model_field_names(Transaction)

            if ref:
                if has_reference:
                    if tx_qs.filter(reference=ref).exists():
                        return Response({"status": "duplicate_ignored"}, status=200)
                elif has_meta:
                    if tx_qs.filter(meta__reference=ref).exists():
                        return Response({"status": "duplicate_ignored"}, status=200)
                else:
                    if tx_qs.filter(description__icontains=f"VA REF:{ref}").exists():
                        return Response({"status": "duplicate_ignored"}, status=200)

            # Lock row while updating to prevent lost updates
            wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
            wallet.balance = (wallet.balance or Decimal("0")) + amt
            wallet.save(update_fields=["balance"])

            narr = data.get("narration") or "Top-up via Virtual Account"

            tx_kwargs = dict(
                wallet=wallet,
                tx_type="add",
                amount=amt,
                currency="NGN",
                description=f"{narr} | VA {acct_no}" + (f" | VA REF:{ref}" if ref else ""),
            )
            if has_reference and ref:
                tx_kwargs["reference"] = ref
            if has_meta:
                tx_kwargs["meta"] = data

            Transaction.objects.create(**tx_kwargs)

        return Response({"status": "success"}, status=200)

    except Exception as e:
        return Response({"error": str(e)}, status=400)
