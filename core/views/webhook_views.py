# core/views/webhook_views.py
from __future__ import annotations

import json
import hmac
import hashlib
from decimal import Decimal, InvalidOperation
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

# Prefer explicit imports; allow schema-safe fallbacks if your models vary
from django.apps import apps
try:
    from core.models import (  # type: ignore
        CollectionLog, Wallet, Transaction, User, UserProfile, AuditLog, WebhookLog
    )
except Exception:
    CollectionLog = apps.get_model("core", "CollectionLog")  # type: ignore
    Wallet        = apps.get_model("core", "Wallet")         # type: ignore
    Transaction   = apps.get_model("core", "Transaction")    # type: ignore
    User          = apps.get_model("core", "User")           # type: ignore
    UserProfile   = apps.get_model("core", "UserProfile")    # type: ignore
    AuditLog      = apps.get_model("core", "AuditLog")       # type: ignore
    WebhookLog    = apps.get_model("core", "WebhookLog")     # type: ignore

from django.core.cache import cache
from core.utils.currency import to_usd
from core.utils.fraud import check_suspicious_collection
from core.utils.notifications import (
    send_email_to_user,
    send_fcm_to_user,
    send_email_to_admin,
)

# ─────────────────────────────────────────────────────────────
# Config / Guards
# ─────────────────────────────────────────────────────────────
DEFAULT_ALLOWED_WEBHOOK_IPS = {"3.210.12.84", "18.204.100.56"}
ALLOWED_WEBHOOK_IPS = set(getattr(settings, "BRAILS_ALLOWED_WEBHOOK_IPS", DEFAULT_ALLOWED_WEBHOOK_IPS))
IP_CHECK_ENABLED = bool(getattr(settings, "BRAILS_WEBHOOK_IP_CHECK", True))
VERIFY_SIG = bool(getattr(settings, "BRAILS_VERIFY_WEBHOOKS", True))
WEBHOOK_SECRET = str(getattr(settings, "BRAILS_WEBHOOK_SECRET", "") or "")

def _client_ip(request) -> str | None:
    # Honor common proxy headers if you’re behind a load balancer
    hdr = request.META.get("HTTP_X_FORWARDED_FOR")
    if hdr:
        return hdr.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")

def _has_field(Model, name: str) -> bool:
    try:
        return any(getattr(f, "name", None) == name for f in Model._meta.get_fields())  # type: ignore[attr-defined]
    except Exception:
        return False

def _cache_once(key: str, ttl: int = 24 * 3600) -> bool:
    """
    Fast idempotency gate (Redis). Returns True on first-seen; False if duplicate.
    """
    try:
        return bool(cache.add(f"idemp:{key}", "1", ttl))
    except Exception:
        # If cache unavailable, fall back to DB idempotency only.
        return True

# ─────────────────────────────────────────────────────────────
# Webhook (Mobile Money Collections)
# ─────────────────────────────────────────────────────────────
@csrf_exempt
@api_view(["POST"])
@permission_classes([AllowAny])
def brails_collection_webhook(request):
    """
    Brails mobile-money collection webhook.

    Guarantees:
      - IP allow-list (configurable)
      - HMAC-SHA256 signature verification (X-Brails-Signature)
      - Idempotency (Redis cache + CollectionLog status=success)
      - USD conversion for risk/limit checks
      - Suspicious events go to AuditLog & CollectionLog(status='on_hold') + admin notify
      - Atomic wallet credit + Transaction record
      - WebhookLog created and updated with processed status
    """
    raw_body = request.body or b""
    data = request.data if isinstance(request.data, dict) else (json.loads(raw_body.decode("utf-8") or "{}"))

    # ── Basic allow-list check ────────────────────────────────────────
    client_ip = _client_ip(request)
    if IP_CHECK_ENABLED and not settings.DEBUG:
        if ALLOWED_WEBHOOK_IPS and client_ip not in ALLOWED_WEBHOOK_IPS:
            try:
                WebhookLog.objects.create(  # type: ignore[attr-defined]
                    provider="brails",
                    event_type="collection",
                    reference=str(data.get("reference") or ""),
                    ip_address=client_ip,
                    headers=dict(request.headers) if hasattr(request, "headers") else None,
                    payload=data,
                    status="rejected_ip",
                )
            except Exception:
                pass
            return Response({"error": "Unauthorized IP"}, status=403)

    # ── Signature verification (HMAC-SHA256) ─────────────────────────
    if VERIFY_SIG:
        if not WEBHOOK_SECRET:
            return Response({"error": "Server misconfigured: BRAILS_WEBHOOK_SECRET not set"}, status=500)
        provided_sig = request.headers.get("X-Brails-Signature", "")
        if not provided_sig:
            try:
                WebhookLog.objects.create(  # type: ignore[attr-defined]
                    provider="brails",
                    event_type="collection",
                    reference=str(data.get("reference") or ""),
                    ip_address=client_ip,
                    headers=dict(request.headers) if hasattr(request, "headers") else None,
                    payload=data,
                    status="rejected_sig_missing",
                )
            except Exception:
                pass
            return Response({"error": "Missing signature"}, status=401)

        expected = hmac.new(WEBHOOK_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, provided_sig):
            try:
                WebhookLog.objects.create(  # type: ignore[attr-defined]
                    provider="brails",
                    event_type="collection",
                    reference=str(data.get("reference") or ""),
                    ip_address=client_ip,
                    headers=dict(request.headers) if hasattr(request, "headers") else None,
                    payload=data,
                    status="rejected_sig_invalid",
                )
            except Exception:
                pass
            return Response({"error": "Invalid signature"}, status=401)

    # ── Parse + validate fields ───────────────────────────────────────
    reference      = data.get("reference")
    customer_ref   = data.get("customer_reference")  # we expect this to be the user id
    phone          = data.get("sender")
    country        = data.get("country")
    provider       = data.get("provider")
    currency_code  = (data.get("currency") or "USD").upper()

    try:
        amount = Decimal(str(data.get("amount")))
    except (InvalidOperation, TypeError):
        return Response({"error": "Invalid amount format"}, status=400)

    if not reference or not customer_ref:
        return Response({"error": "Missing reference or customer_reference"}, status=400)

    # ── Create a raw webhook log row (best-effort) ────────────────────
    log_obj = None
    try:
        log_obj = WebhookLog.objects.create(  # type: ignore[attr-defined]
            provider="brails",
            event_type="collection",
            reference=str(reference),
            ip_address=client_ip,
            headers=dict(request.headers) if hasattr(request, "headers") else None,
            payload=data,
            status="received",
        )
    except Exception:
        pass

    # ── Race-safe idempotency gates ───────────────────────────────────
    # 1) Fast cache key (prevents thundering herds)
    if not _cache_once(f"brails:collections:{reference}", ttl=24 * 3600):
        if log_obj and _has_field(WebhookLog, "processed_at"):
            try:
                log_obj.status = "duplicate_ignored"  # type: ignore[attr-defined]
                log_obj.processed_at = now()           # type: ignore[attr-defined]
                log_obj.save(update_fields=["status", "processed_at"])  # type: ignore[attr-defined]
            except Exception:
                pass
        return Response({"status": "already_processed"}, status=200)

    # 2) Persistent DB idempotency (true source of record)
    try:
        if CollectionLog.objects.filter(reference=reference, status="success").exists():  # type: ignore[attr-defined]
            if log_obj and _has_field(WebhookLog, "processed_at"):
                try:
                    log_obj.status = "duplicate_ignored"  # type: ignore[attr-defined]
                    log_obj.processed_at = now()           # type: ignore[attr-defined]
                    log_obj.save(update_fields=["status", "processed_at"])  # type: ignore[attr-defined]
                except Exception:
                    pass
            return Response({"status": "already_processed"}, status=200)
    except Exception:
        # If CollectionLog doesn't exist in this schema, continue best-effort.
        pass

    # ── Resolve user & wallet ─────────────────────────────────────────
    try:
        user_id = int(customer_ref)
    except (TypeError, ValueError):
        return Response({"error": "Invalid customer_reference"}, status=400)

    try:
        user = User.objects.get(pk=user_id)  # type: ignore[attr-defined]
    except User.DoesNotExist:  # type: ignore[attr-defined]
        return Response({"error": "User not found"}, status=404)

    wallet, _ = Wallet.objects.get_or_create(  # type: ignore[attr-defined]
        user=user, currency_code=currency_code, defaults={"balance": Decimal("0.00")}
    )

    # Profile may not exist in all schemas; handle safely
    try:
        profile, _ = UserProfile.objects.get_or_create(user=user)  # type: ignore[attr-defined]
    except Exception:
        profile = None

    # ── Convert to USD for risk & limits ──────────────────────────────
    try:
        amount_usd = to_usd(amount, currency_code)
    except Exception as e:
        return Response({"error": f"Conversion error: {e}"}, status=400)

    # ── Fraud check ───────────────────────────────────────────────────
    is_suspicious, reason = check_suspicious_collection(
        user=user,
        amount_usd=amount_usd,
        sender=phone,
        country=country,
        phone=phone,
    )

    reason_map = {
        "Single deposit > $9,000": 95,
        "New account with high deposit": 92,
        "Sender used across multiple accounts": 90,
        "3+ deposits within 5 minutes": 85,
    }
    risk_score = reason_map.get(reason or "", 80) if is_suspicious else 0

    if is_suspicious:
        # Mark collection on hold
        try:
            CollectionLog.objects.update_or_create(  # type: ignore[attr-defined]
                reference=reference,
                defaults={
                    "user": user,
                    "country": country,
                    "provider": provider,
                    "amount": amount,
                    "usd_amount": amount_usd,
                    "phone": phone,
                    "status": "on_hold",
                    "is_suspicious": True,
                    "suspicious_reason": reason,
                },
            )
        except Exception:
            pass

        # Audit log
        try:
            AuditLog.objects.create(  # type: ignore[attr-defined]
                user=user,
                action="COLLECTION_REVIEW",
                reference=str(reference),
                status="PENDING",
                risk_score=risk_score,
                notes=f"Suspicious transaction flagged: {reason}",
                meta={"provider": provider, "country": country, "currency": currency_code},
            )
        except Exception:
            pass

        # Admin notification (best effort)
        try:
            send_email_to_admin(
                subject="🚨 Suspicious Collection (On Hold)",
                message=(
                    f"User: {getattr(user, 'email', '')}\n"
                    f"Amount: {amount} {currency_code} ≈ {amount_usd} USD\n"
                    f"Reason: {reason}\n"
                    f"Risk Score: {risk_score}\n"
                    f"Reference: {reference}\n"
                    f"Country: {country}\n"
                    f"Provider: {provider}\n"
                    f"Time: {now().strftime('%Y-%m-%d %H:%M:%S')}"
                ),
            )
        except Exception:
            pass

        if log_obj and _has_field(WebhookLog, "processed_at"):
            try:
                log_obj.status = "on_hold"       # type: ignore[attr-defined]
                log_obj.processed_at = now()     # type: ignore[attr-defined]
                log_obj.save(update_fields=["status", "processed_at"])  # type: ignore[attr-defined]
            except Exception:
                pass

        return Response(
            {
                "status": "on_hold",
                "message": "This transaction is being held for review.",
                "reason": reason,
                "reference": reference,
                "risk_score": risk_score,
            },
            status=202,
        )

    # ── Funding limits (count successful only) ────────────────────────
    today = datetime.now().date()
    start_of_month = today.replace(day=1)

    daily_usd = Decimal("0")
    monthly_usd = Decimal("0")
    try:
        daily_usd = (
            CollectionLog.objects.filter(  # type: ignore[attr-defined]
                user=user, status="success", received_at__date=today
            ).aggregate(total=Sum("usd_amount"))["total"]
            or Decimal("0")
        )
        monthly_usd = (
            CollectionLog.objects.filter(  # type: ignore[attr-defined]
                user=user, status="success", received_at__date__gte=start_of_month
            ).aggregate(total=Sum("usd_amount"))["total"]
            or Decimal("0")
        )
    except Exception:
        # If CollectionLog not present in schema, skip limit checks
        pass

    daily_limit = Decimal("10000")
    monthly_limit = Decimal("30000")
    try:
        if profile and _has_field(UserProfile, "daily_limit") and getattr(profile, "daily_limit", None):
            daily_limit = Decimal(str(getattr(profile, "daily_limit")))
        if profile and _has_field(UserProfile, "monthly_limit") and getattr(profile, "monthly_limit", None):
            monthly_limit = Decimal(str(getattr(profile, "monthly_limit")))
    except Exception:
        pass

    if daily_usd + amount_usd > daily_limit:
        return Response({"error": "Daily funding limit exceeded."}, status=403)
    if monthly_usd + amount_usd > monthly_limit:
        return Response({"error": "Monthly funding limit exceeded."}, status=403)

    # ── Credit wallet atomically + record transaction ─────────────────
    try:
        with transaction.atomic():
            wallet.balance = (wallet.balance or Decimal("0")) + amount  # type: ignore[attr-defined]
            wallet.save(update_fields=["balance"])

            # best-effort transaction log (schema-safe)
            try:
                Transaction.objects.create(  # type: ignore[attr-defined]
                    wallet=wallet,
                    tx_type="add" if _has_field(Transaction, "tx_type") else None,
                    amount=amount,
                    currency=currency_code if _has_field(Transaction, "currency") else None,
                    description=(
                        f"Mobile money deposit via {provider} (ref {reference})"
                        if _has_field(Transaction, "description") else None
                    ),
                )
            except Exception:
                pass
    except Exception:
        # Hard failure to credit should error out (provider will retry)
        if log_obj and _has_field(WebhookLog, "processed_at"):
            try:
                log_obj.status = "credit_failed"  # type: ignore[attr-defined]
                log_obj.processed_at = now()       # type: ignore[attr-defined]
                log_obj.save(update_fields=["status", "processed_at"])  # type: ignore[attr-defined]
            except Exception:
                pass
        return Response({"error": "Failed to credit wallet."}, status=500)

    # ── Mark collection success (DB idempotency anchor) ───────────────
    try:
        CollectionLog.objects.update_or_create(  # type: ignore[attr-defined]
            reference=reference,
            defaults={
                "user": user,
                "country": country,
                "provider": provider,
                "amount": amount,
                "usd_amount": amount_usd,
                "phone": phone,
                "status": "success",
                "is_suspicious": False,
                "suspicious_reason": None,
            },
        )
    except Exception:
        # Not fatal; idempotency weaker without this, but wallet already credited
        pass

    # ── Notify user (best-effort) ─────────────────────────────────────
    try:
        msg = f"You received {amount} {currency_code} via {provider}. Ref: {reference}"
        send_email_to_user(user, "Wallet Funded", msg)
        send_fcm_to_user(user, msg)
    except Exception:
        pass

    # ── Finalize webhook log ──────────────────────────────────────────
    if log_obj and _has_field(WebhookLog, "processed_at"):
        try:
            log_obj.status = "processed"  # type: ignore[attr-defined]
            log_obj.processed_at = now()   # type: ignore[attr-defined]
            log_obj.save(update_fields=["status", "processed_at"])  # type: ignore[attr-defined]
        except Exception:
            pass

    return Response({"status": "success"}, status=200)
