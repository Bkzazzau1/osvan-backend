from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.timezone import now

from core.models import Wallet, Transaction, VirtualAccount, WebhookLog  # type: ignore
from .brails_client import BrailsClient, BrailsError

logger = logging.getLogger(__name__)

# Defaults / settings
DEFAULT_BANK = getattr(settings, "BRAILS_DEFAULT_BANK", "safehaven").lower()  # 'safehaven' | 'providus'
DEFAULT_CURRENCY = getattr(settings, "BRAILS_VA_CURRENCY", "NGN").upper()


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _client() -> Optional[BrailsClient]:
    try:
        return BrailsClient()
    except Exception as e:
        logger.warning("Brails client unavailable: %s", e)
        return None


def _profile(user) -> Any:
    """
    Try common profile attribute names: user.profile, user.userprofile, etc.
    """
    for attr in ("profile", "userprofile", "profile_obj"):
        if hasattr(user, attr):
            return getattr(user, attr)
    return None


def _get_profile_value(p, *names: str, default: str = "") -> str:
    if not p:
        return default
    for n in names:
        try:
            v = getattr(p, n, None)
            if v:
                return str(v)
        except Exception:
            pass
    return default


def _fmt_dob(p) -> Optional[str]:
    """
    Try to format date_of_birth as YYYY-MM-DD if present.
    """
    for n in ("date_of_birth", "dob", "birth_date"):
        v = getattr(p, n, None) if p else None
        if v:
            try:
                return v.strftime("%Y-%m-%d")
            except Exception:
                try:
                    # already a string?
                    return str(v)
                except Exception:
                    pass
    return None


# ─────────────────────────────────────────────────────────────
# Virtual Accounts
# ─────────────────────────────────────────────────────────────
def create_virtual_account(user) -> Dict[str, Any]:
    """
    Create a Brails NGN Virtual Account for the user.
    Requires KYC details present on the user profile:
      - BVN
      - phone number
      - date of birth (if bank='providus')
    Stores/updates a local VirtualAccount row for quick lookup.
    """
    cli = _client()
    if not cli:
        return {"error": "Brails not configured"}

    # Pull KYC from profile
    p = _profile(user)
    first = (getattr(user, "first_name", "") or "").strip() or getattr(user, "username", "User")
    last = (getattr(user, "last_name", "") or "").strip() or "Customer"
    email = (getattr(user, "email", "") or "").strip()
    bvn = _get_profile_value(p, "bvn")
    phone = _get_profile_value(p, "phone", "phone_number", "msisdn")
    bank = DEFAULT_BANK

    if not bvn or not phone:
        return {"error": "Missing KYC: BVN and phone are required to open a virtual account."}

    dob = _fmt_dob(p)
    if bank == "providus" and not dob:
        return {"error": "dateOfBirth is required when bank is 'providus'."}

    # Use a stable reference per user (id scoped)
    reference = f"va-{user.id}"

    try:
        resp = cli.create_virtual_account(
            firstName=first,
            lastName=last,
            bvn=bvn,
            customerEmail=email or f"user{user.id}@example.com",
            reference=reference,
            bank=bank,
            phoneNumber=phone,
            dateOfBirth=dob,
            idempotency_key=reference,
        )
        # Normalize useful fields
        data = resp.get("data", resp) if isinstance(resp, dict) else resp
        acct_name = data.get("accountName") or f"{first} {last}".strip()
        acct_number = data.get("accountNumber")
        bank_name = data.get("bankName") or bank
        currency = data.get("currency") or DEFAULT_CURRENCY

        if not acct_number:
            return {"error": "Provider did not return an accountNumber.", "payload": data}

        # Upsert local record
        va, _ = VirtualAccount.objects.update_or_create(
            user=user,
            account_number=acct_number,
            defaults={
                "account_name": acct_name,
                "bank_name": bank_name,
                "provider": "brails",
                "currency": currency,
                "reference": reference,
            },
        )

        return {
            "account_name": va.account_name,
            "account_number": va.account_number,
            "bank_name": va.bank_name,
            "currency": va.currency,
            "reference": va.reference,
        }

    except BrailsError as e:
        logger.error("create_virtual_account: provider error %s", e)
        return {"error": "Provider error", "status": e.status, "payload": e.payload}
    except Exception as e:
        logger.exception("create_virtual_account: unexpected error")
        return {"error": str(e)}


def get_virtual_account_details(user) -> Dict[str, Any]:
    """
    Return the user’s VA details from our DB if present.
    If missing, return a friendly error instructing to create one.
    """
    va = (
        VirtualAccount.objects.filter(user=user)
        .order_by("-created_at")
        .first()
    )
    if not va:
        return {"error": "No virtual account found for user. Create one first."}

    return {
        "account_name": va.account_name,
        "account_number": va.account_number,
        "bank_name": va.bank_name,
        "currency": va.currency,
        "reference": va.reference,
    }


# ─────────────────────────────────────────────────────────────
# Webhook: wallet funded via VA
# Expected payload (examples vary by provider):
# {
#   "status": "success",
#   "reference": "COLL-xyz",          # unique reference
#   "amount": "1200.50",
#   "currency": "NGN",
#   "user_id": 42,                     # or "user_reference": "42"
#   "narration": "Funding via VA",
#   ...
# }
# ─────────────────────────────────────────────────────────────
def check_wallet_funding_status(data: Dict[str, Any]) -> Dict[str, Any]:
    status_val = (data.get("status") or "").lower()
    reference = str(data.get("reference") or data.get("ref") or "")
    currency = str(data.get("currency") or DEFAULT_CURRENCY).upper()
    narration = str(data.get("narration") or "Wallet funded via virtual account")

    # parse amount safely
    try:
        amount = Decimal(str(data.get("amount")))
        if amount <= 0:
            raise ValueError
    except Exception:
        return {"error": "Invalid amount in webhook."}

    # resolve user
    User = get_user_model()
    user = None
    uid = data.get("user_id") or data.get("userId") or data.get("user_reference") or data.get("customerId")
    if uid:
        try:
            user = User.objects.get(id=int(uid))
        except Exception:
            user = None

    if not user:
        # Fallback by email if provided
        email = data.get("email") or data.get("customerEmail")
        if email:
            try:
                user = User.objects.get(email=str(email).strip())
            except Exception:
                user = None

    if not user:
        return {"error": "User not found in webhook payload."}

    # Credit wallet only on confirmed success
    if status_val not in ("success", "completed", "paid"):
        _log_webhook("brails", "va_funding", reference, data, status="ignored", error="status not successful")
        return {"error": "Funding not successful"}

    # Apply credit
    try:
        wallet, _ = Wallet.objects.get_or_create(user=user, currency_code=currency)
        wallet.balance = (wallet.balance or Decimal("0")) + amount  # type: ignore[assignment]
        wallet.save(update_fields=["balance"])

        # Record fiat transaction (uses your model fields)
        Transaction.objects.create(
            wallet=wallet,
            tx_type="add",
            amount=amount,
            currency=currency,
            description=f"{narration} (ref: {reference})" if reference else narration,
        )

        _log_webhook("brails", "va_funding", reference, data, status="processed")
        return {"message": "Wallet funded successfully", "wallet_balance": str(wallet.balance)}
    except Exception as e:
        _log_webhook("brails", "va_funding", reference, data, status="error", error=str(e))
        return {"error": str(e)}


# ─────────────────────────────────────────────────────────────
# Internal: webhook audit log
# ─────────────────────────────────────────────────────────────
def _log_webhook(provider: str, event_type: str, reference: str, payload: Dict[str, Any], *, status: str, error: Optional[str] = None):
    try:
        WebhookLog.objects.create(  # type: ignore[call-arg]
            provider=provider,
            event_type=event_type,
            reference=reference or None,
            payload=payload,
            status=status,
            error=error,
        )
    except Exception:
        # Don’t break webhook flow on logging errors
        logger.warning("WebhookLog write failed", exc_info=True)
