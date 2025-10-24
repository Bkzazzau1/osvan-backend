# core/views/send_money_view.py
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import requests
from django.conf import settings
from django.db import transaction
from django.utils.timezone import now
from django.contrib.auth.hashers import check_password
from django.apps import apps

from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response

# Prefer direct imports; fall back to apps.get_model for editor/lint tolerance
try:
    from core.models import Wallet, Transaction, MoneyTransfer, UserProfile  # type: ignore
except Exception:
    Wallet = apps.get_model("core", "Wallet")            # type: ignore
    Transaction = apps.get_model("core", "Transaction")  # type: ignore
    MoneyTransfer = apps.get_model("core", "MoneyTransfer")  # type: ignore
    UserProfile = apps.get_model("core", "UserProfile")  # type: ignore

from core.serializers import MoneyTransferSerializer
from core.services.brails_meta_service import (
    BRAILS_PAYOUT_COUNTRIES,
    get_beneficiary_schema,
)
from core.utils.fees import calc_total_fee


# ─────────────────────────────────────────────────────────────
# Tiny helpers
# ─────────────────────────────────────────────────────────────
def q2(x: Decimal) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def _has_field(Model, field: str) -> bool:
    try:
        return any(getattr(f, "name", None) == field for f in Model._meta.get_fields())  # type: ignore[attr-defined]
    except Exception:
        return False

def _filter_create_kwargs(Model, **kwargs) -> dict:
    """Return only kwargs that are real fields on Model."""
    return {k: v for k, v in kwargs.items() if _has_field(Model, k) and v is not None}

def _require_fields(data: dict, method: str) -> tuple[bool, str]:
    if method == "Bank Transfer":
        req = ("account_name", "account_number", "bank_name")
    elif method == "Mobile Money":
        req = ("full_name", "mobile_number", "provider")
    else:
        return False, "Unsupported transfer method."
    miss = [f for f in req if not data.get(f)]
    return (False, f"Missing required field(s): {', '.join(miss)}") if miss else (True, "")

def _check_pin(user, pin: str | None) -> bool:
    """
    Validates user's 4-digit send PIN.
    Supports either:
      - UserProfile.pin_hash (Django hashed)
      - UserProfile.pin      (plain string)  ← tolerated for legacy
      - If neither exists → allow (non-blocking)
    """
    try:
        prof = UserProfile.objects.filter(user=user).first() if UserProfile else None  # type: ignore[attr-defined]
        if not prof:
            return True

        # Hashed PIN case
        if _has_field(UserProfile, "pin_hash"):
            pin_hash = getattr(prof, "pin_hash", "") or ""
            if not pin_hash:
                return True
            if not pin:
                return False
            return check_password(str(pin), pin_hash)

        # Plain PIN fallback
        if _has_field(UserProfile, "pin"):
            stored = getattr(prof, "pin", "") or ""
            if not stored:
                return True
            return (str(pin or "") == str(stored))

        # No recognized field → do not block
        return True
    except Exception:
        return True


# ─────────────────────────────────────────────────────────────
# Brails client helpers
# ─────────────────────────────────────────────────────────────
def _brails_base() -> str:
    base = getattr(settings, "BRAILS_BASE_URL", "") or "https://sandboxapi.onbrails.com/api/v1"
    return base.rstrip("/")

def _brails_headers(extra: dict | None = None) -> dict:
    secret = getattr(settings, "BRAILS_SECRET_KEY", "") or ""
    headers = {
        "Authorization": f"Bearer {secret}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if extra:
        headers.update(extra)
    return headers

def _resolve_bank_code(country: str, currency: str, bank_name: str) -> str | None:
    """
    Resolve bankCode from bankName using Brails bank list.
    """
    if not bank_name:
        return None
    try:
        resp = requests.get(
            f"{_brails_base()}/beneficiaries/banklist/{country}/{currency}",
            headers=_brails_headers(),
            timeout=20,
        )
        data = resp.json() if resp.content else {}
        if resp.ok and data.get("status") and isinstance(data.get("data"), list):
            for b in data["data"]:
                if str(b.get("bankName", "")).lower() == bank_name.lower():
                    code = str(b.get("bankCode", "")).strip()
                    return code or None
    except Exception:
        pass
    return None

def _dispatch_to_provider(*, method: str, country: str, currency: str, amount: Decimal, payload: dict) -> dict:
    """
    Calls Brails: add beneficiary -> initiate payout -> finalize payout.
    Returns:
      {"ok": True, "provider_ref": transaction_id, "status": "<brails_status>", "beneficiary_id": "..."}
      or {"ok": False, "error": "...", "where": "beneficiary|initiate|finalize"}
    """
    # Config sanity
    secret = getattr(settings, "BRAILS_SECRET_KEY", "") or ""
    if not secret:
        return {"ok": False, "error": "Brails API key missing in settings", "where": "config"}

    base = _brails_base()
    headers = _brails_headers(
        {"Idempotency-Key": payload.get("idempotency_key") or payload.get("reference") or uuid4().hex}
    )

    # Destination (BANK or MOBILEMONEY)
    dest_type = "BANK" if method.lower().startswith("bank") else "MOBILEMONEY"

    # Try resolve bankCode if not provided
    bank_code = (payload.get("bank_code") or "").strip()
    bank_name = (payload.get("bank_name") or "").strip()
    if dest_type == "BANK" and not bank_code and bank_name:
        resolved = _resolve_bank_code(country, currency, bank_name)
        if resolved:
            bank_code = resolved

    if dest_type == "BANK":
        destination = {
            "type": "BANK",
            "accountName": payload.get("account_name"),
            "accountNumber": payload.get("account_number"),
            "bankCode": bank_code or payload.get("bank_code") or "",
        }
    else:
        destination = {
            "type": "MOBILEMONEY",
            "accountName": payload.get("full_name"),
            "accountNumber": payload.get("mobile_number"),
            "network": payload.get("provider"),
        }

    # 1) Add Beneficiary
    try:
        ben_body = {
            "currency": currency,                         # payout currency (from BRAILS_PAYOUT_COUNTRIES)
            "reference": payload.get("reference") or f"BNF-{uuid4().hex[:12]}",
            "country": country,
            "callbackUrl": getattr(settings, "BRAILS_CALLBACK_URL", "") or None,
            "destination": destination,
            "customerEmail": payload.get("customer_email") or payload.get("email") or "",
        }
        ben_body = {k: v for k, v in ben_body.items() if v not in (None, "")}
        r = requests.post(f"{base}/beneficiaries", json=ben_body, headers=headers, timeout=30)
        j = r.json() if r.content else {}
        if not r.ok or not j.get("status"):
            msg = j.get("message") or "Add beneficiary failed"
            return {"ok": False, "error": msg, "where": "beneficiary", "detail": j}
        beneficiary_id = (j.get("data") or {}).get("id")
        if not beneficiary_id:
            return {"ok": False, "error": "Missing beneficiary id from provider", "where": "beneficiary"}
    except Exception as e:
        return {"ok": False, "error": f"Beneficiary error: {e}", "where": "beneficiary"}

    # 2) Initiate Payout
    try:
        init_body = {
            "amount": float(amount),  # send as decimal number
            "reference": payload.get("reference") or f"TRF-{uuid4().hex[:12]}",
            "customerEmail": payload.get("customer_email") or payload.get("email") or "",
            "description": payload.get("narration") or f"Payout via {dest_type}",
            "beneficiaryId": beneficiary_id,
            "sourceWalletCurrency": payload.get("source_wallet_currency") or payload.get("wallet_currency") or "USD",
            "callbackUrl": getattr(settings, "BRAILS_CALLBACK_URL", "") or None,
        }
        init_body = {k: v for k, v in init_body.items() if v not in (None, "")}
        r = requests.post(f"{base}/wallets/payout/initialize", json=init_body, headers=headers, timeout=30)
        j = r.json() if r.content else {}
        if not r.ok or not j.get("status"):
            msg = j.get("message") or "Payout initiate failed"
            return {"ok": False, "error": msg, "where": "initiate", "detail": j}
        tx_id = (j.get("data") or {}).get("id")
        if not tx_id:
            return {"ok": False, "error": "Missing transaction id from provider", "where": "initiate"}
    except Exception as e:
        return {"ok": False, "error": f"Initiate error: {e}", "where": "initiate"}

    # 3) Finalize Payout
    try:
        fin_body = {"transactionId": tx_id}
        r = requests.post(f"{base}/wallets/payout/finalize", json=fin_body, headers=headers, timeout=30)
        j = r.json() if r.content else {}
        if not r.ok or not j.get("status"):
            msg = j.get("message") or "Payout finalize failed"
            return {"ok": False, "error": msg, "where": "finalize", "detail": j}
        provider_status = (j.get("data") or {}).get("status") or "pending"
        return {"ok": True, "provider_ref": tx_id, "status": provider_status, "beneficiary_id": beneficiary_id}
    except Exception as e:
        return {"ok": False, "error": f"Finalize error: {e}", "where": "finalize"}


# ─────────────────────────────────────────────────────────────
# Estimate endpoint (backward-compatible)
# ─────────────────────────────────────────────────────────────
class TransferEstimateView(APIView):
    """
    GET /transfer/estimate/?country=GH&method=Mobile%20Money&amount=200&wallet_currency=USD
    """
    permission_classes = [AllowAny]

    def get(self, request):
        country = (request.query_params.get("country") or "").upper().strip()
        method = (request.query_params.get("method") or "").strip()
        wallet_currency = (request.query_params.get("wallet_currency") or "").upper().strip()
        amount_raw = request.query_params.get("amount")

        if not all([country, method, wallet_currency, amount_raw]):
            return Response({"error": "country, method, wallet_currency, and amount are required"}, status=400)

        try:
            amount = q2(Decimal(str(amount_raw)))
            if amount <= 0:
                raise ValueError
        except Exception:
            return Response({"error": "Invalid amount"}, status=400)

        meta = BRAILS_PAYOUT_COUNTRIES.get(country)
        if not meta:
            return Response({"error": f"Payout not supported for {country}"}, status=400)

        if method not in meta.get("methods", []):
            return Response({"error": f"{method} not supported for {country}", "supported_methods": meta.get("methods", [])}, status=400)

        min_amt = Decimal(str(meta["min"]))
        max_amt = Decimal(str(meta["max"]))
        payout_ccy = meta["currency"].upper()

        # FX stub (1:1) just for estimate; fee computed on payout amount
        fx_fee = q2(amount * Decimal("0.00"))
        payout_amount = amount
        platform_fee = calc_total_fee(payout_amount, country, method)
        total_deduction = q2(amount + fx_fee + platform_fee)

        return Response({
            "country": country,
            "method": method,
            "wallet_currency": wallet_currency,
            "payout_currency": payout_ccy,
            "limits": {"min": str(min_amt), "max": str(max_amt)},
            "amounts": {"entered_amount_wallet_ccy": str(amount), "payout_amount": str(payout_amount)},
            "fees": {
                "platform_fee": str(platform_fee),
                "fx_fee": str(fx_fee),
                "total_deduction_in_wallet_ccy": str(total_deduction),
            },
            "fx": {"rate_applied": "1.0000"},
            "fields": get_beneficiary_schema(country, method),
        }, status=200)


# ─────────────────────────────────────────────────────────────
# Send endpoint (schema-tolerant; Brails-integrated)
# ─────────────────────────────────────────────────────────────
class SendMoneyView(APIView):
    """
    POST /transfer/send/
    Body:
    {
      "country": "GH",
      "method": "Mobile Money",
      "currency": "USD",
      "amount": "200",
      "pin": "1234",
      // Bank:
      "account_name": "...", "account_number": "...", "bank_name": "...", "bank_code": "optional",
      // MoMo:
      "full_name": "...", "mobile_number": "...", "provider": "...",
      "narration": "optional",
      "idempotency_key": "uuid",
      "customer_email": "user@example.com"
    }
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        d = request.data

        country = (d.get("country") or "").upper().strip()
        method = (d.get("method") or "").strip()
        wallet_ccy = (d.get("currency") or "").upper().strip()
        amount_raw = d.get("amount")
        narration = (d.get("narration") or "").strip()
        idem_key = (request.headers.get("Idempotency-Key") or d.get("idempotency_key") or "").strip()

        if not all([country, method, wallet_ccy, amount_raw]):
            return Response({"error": "country, method, currency, and amount are required"}, status=400)

        try:
            amount = q2(Decimal(str(amount_raw)))
            if amount <= 0:
                raise ValueError
        except Exception:
            return Response({"error": "Invalid amount"}, status=400)

        meta = BRAILS_PAYOUT_COUNTRIES.get(country)
        if not meta:
            return Response({"error": f"Payout not supported for {country}"}, status=400)

        if method not in meta.get("methods", []):
            return Response({"error": f"{method} not supported for {country}", "supported_methods": meta.get("methods", [])}, status=400)

        min_amt = Decimal(str(meta["min"]))
        max_amt = Decimal(str(meta["max"]))
        if amount < min_amt or amount > max_amt:
            return Response({"error": "Amount outside allowed limits", "limits": {"min": str(min_amt), "max": str(max_amt)}}, status=400)

        payout_ccy = meta["currency"].upper()

        ok_req, msg = _require_fields(d, method)
        if not ok_req:
            return Response({"error": msg}, status=400)

        if not _check_pin(request.user, d.get("pin")):
            return Response({"error": "Invalid or missing PIN"}, status=403)

        # Idempotency (your own)
        if idem_key and MoneyTransfer:
            old = MoneyTransfer.objects.filter(user=request.user, idempotency_key=idem_key).first()  # type: ignore[attr-defined]
            if old:
                return Response({
                    "message": "Transfer already processed",
                    "transfer": MoneyTransferSerializer(old).data,
                    "idempotent": True
                }, status=200)

        # Wallet
        try:
            wallet = Wallet.objects.select_for_update().get(user=request.user, currency_code=wallet_ccy)  # type: ignore[attr-defined]
        except Exception:
            return Response({"error": "Wallet not found for this currency"}, status=404)

        # FX stub: 1:1 for now (you can wire real FX later)
        payout_amount = amount
        fx_fee = q2(Decimal("0.00"))
        rate_str = "1.0000"

        # Platform charges (admin-managed via TransferCharge)
        platform_fee = calc_total_fee(payout_amount, country, method)

        total_deduction = q2(amount + fx_fee + platform_fee)
        if wallet.balance < total_deduction:
            return Response({
                "error": "Insufficient wallet balance",
                "balance": str(wallet.balance),
                "required": str(total_deduction)
            }, status=400)

        # Provider payload
        ref = f"TRF-{now().strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6].upper()}"
        provider_payload = {
            "idempotency_key": idem_key or ref,
            "reference": ref,
            "country": country,
            "method": method,
            "wallet_currency": wallet_ccy,
            "source_wallet_currency": wallet_ccy,  # internal wallet currency; Brails will convert from wallet currency if needed
            "payout_currency": payout_ccy,
            "narration": narration or f"Send money - {method}",
            "customer_email": d.get("customer_email") or getattr(request.user, "email", None),

            # bank
            "account_name": d.get("account_name"),
            "account_number": d.get("account_number"),
            "bank_name": d.get("bank_name"),
            "bank_code": d.get("bank_code"),

            # mobile money
            "full_name": d.get("full_name"),
            "mobile_number": d.get("mobile_number"),
            "provider": d.get("provider"),
        }

        try:
            with transaction.atomic():
                # Deduct funds eagerly (we'll refund on provider failure)
                wallet.balance = q2(wallet.balance - total_deduction)
                wallet.save(update_fields=["balance"])

                # Transaction row (only valid fields)
                tx_create = _filter_create_kwargs(
                    Transaction,
                    wallet=wallet,
                    tx_type="send",              # if model has tx_type
                    amount=amount,
                    fee=platform_fee if _has_field(Transaction, "fee") else None,
                    currency=wallet_ccy if _has_field(Transaction, "currency") else None,
                    description=narration or f"Sent to {meta['country']} via {method}",
                    reference=ref if _has_field(Transaction, "reference") else None,
                    status="pending" if _has_field(Transaction, "status") else None,
                    created_at=now() if _has_field(Transaction, "created_at") else None,
                )
                tx = Transaction.objects.create(**tx_create)  # type: ignore[call-arg]

                # Transfer row (only valid fields)
                tr_create = _filter_create_kwargs(
                    MoneyTransfer,
                    user=request.user,
                    wallet=wallet if _has_field(MoneyTransfer, "wallet") else None,
                    country=country,
                    method=method,
                    currency=payout_ccy if _has_field(MoneyTransfer, "currency") else None,
                    amount=payout_amount,
                    fee=platform_fee if _has_field(MoneyTransfer, "fee") else None,
                    total_deduction=total_deduction if _has_field(MoneyTransfer, "total_deduction") else None,
                    fx_fee=fx_fee if _has_field(MoneyTransfer, "fx_fee") else None,
                    fx_rate=rate_str if _has_field(MoneyTransfer, "fx_rate") else None,
                    account_name=d.get("account_name", "") if _has_field(MoneyTransfer, "account_name") else None,
                    account_number=d.get("account_number", "") if _has_field(MoneyTransfer, "account_number") else None,
                    bank_name=d.get("bank_name", "") if _has_field(MoneyTransfer, "bank_name") else None,
                    mobile_number=d.get("mobile_number", "") if _has_field(MoneyTransfer, "mobile_number") else None,
                    full_name=d.get("full_name", "") if _has_field(MoneyTransfer, "full_name") else None,
                    provider=d.get("provider", "") if _has_field(MoneyTransfer, "provider") else None,
                    status="pending" if _has_field(MoneyTransfer, "status") else None,
                    reference=ref if _has_field(MoneyTransfer, "reference") else None,
                    narration=narration if _has_field(MoneyTransfer, "narration") else None,
                    idempotency_key=idem_key or None if _has_field(MoneyTransfer, "idempotency_key") else None,
                    meta_min=str(min_amt) if _has_field(MoneyTransfer, "meta_min") else None,
                    meta_max=str(max_amt) if _has_field(MoneyTransfer, "meta_max") else None,
                )
                transfer = MoneyTransfer.objects.create(**tr_create)  # type: ignore[call-arg]

                # Provider call (Brails)
                disp = _dispatch_to_provider(
                    method=method, country=country, currency=payout_ccy, amount=payout_amount, payload=provider_payload
                )
                if not disp.get("ok"):
                    # Refund on failure
                    wallet.refresh_from_db()
                    wallet.balance = q2(wallet.balance + total_deduction)
                    wallet.save(update_fields=["balance"])

                    # Mark tx failed if field exists
                    if _has_field(Transaction, "status"):
                        tx.status = "failed"  # type: ignore[attr-defined]
                        tx.save(update_fields=["status"])  # type: ignore[call-arg]

                    # transfer.provider_error/status if present
                    tr_updates = {}
                    if _has_field(MoneyTransfer, "status"):
                        tr_updates["status"] = "failed"
                    if _has_field(MoneyTransfer, "provider_error"):
                        tr_updates["provider_error"] = disp.get("error", "Provider error")
                    if tr_updates:
                        for k, v in tr_updates.items():
                            setattr(transfer, k, v)
                        transfer.save(update_fields=list(tr_updates.keys()))

                    return Response({"error": "Transfer failed", "reason": disp.get("error", "Unknown error")}, status=502)

                # Success finalize
                provider_status = disp.get("status", "pending")
                provider_ref = disp.get("provider_ref")

                # We keep Transaction as completed (funds already deducted locally)
                if _has_field(Transaction, "status"):
                    tx.status = "completed"  # type: ignore[attr-defined]
                    tx.save(update_fields=["status"])  # type: ignore[call-arg]

                tr_updates = {}
                if _has_field(MoneyTransfer, "status"):
                    tr_updates["status"] = provider_status
                if _has_field(MoneyTransfer, "provider_reference"):
                    tr_updates["provider_reference"] = provider_ref
                if _has_field(MoneyTransfer, "completed_at") and provider_status == "completed":
                    tr_updates["completed_at"] = now()
                if tr_updates:
                    for k, v in tr_updates.items():
                        setattr(transfer, k, v)
                    transfer.save(update_fields=list(tr_updates.keys()))

        except Exception as e:
            return Response({"error": "Internal error", "detail": str(e)}, status=500)

        # Optional notifications
        try:
            from core.utils.notifications import send_email_to_user, send_fcm_to_user
            send_fcm_to_user(request.user, f"Transfer {ref} submitted ({provider_status}).")
            send_email_to_user(request.user, "Transfer Receipt", f"Your transfer {ref} status: {provider_status}.")
        except Exception:
            pass

        return Response({
            "message": "Transfer submitted",
            "reference": ref,
            "provider_status": provider_status,  # typically 'pending' right after finalize
            "payout": {"amount": str(payout_amount), "currency": payout_ccy},
            "fees": {
                "platform_fee": str(platform_fee),
                "fx_fee": str(fx_fee),
                "total_deduction_wallet_ccy": str(total_deduction),
            },
            "limits": {
                "country": meta["country"],
                "currency": payout_ccy,
                "min": str(min_amt),
                "max": str(max_amt),
            },
            "transfer": MoneyTransferSerializer(transfer).data,
        }, status=200)
