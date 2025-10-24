from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

# ✅ crypto models live in models_crypto
from core.models_crypto import CryptoWallet, CryptoTransaction
# ✅ non-crypto logs live in models
from core.models import WebhookLog, AuditLog


# ───────────────────────────────────────────────────────────────────
# Helpers
# ───────────────────────────────────────────────────────────────────
def _model_has_field(Model, name: str) -> bool:
    try:
        return any(getattr(f, "name", None) == name for f in Model._meta.get_fields())
    except Exception:
        return False


def _read_header(request, *names):
    """Return the first existing header value among names (case-insensitive)."""
    for n in names:
        v = request.headers.get(n) or request.META.get(f"HTTP_{n.upper().replace('-', '_')}")
        if v:
            return v
    return None


def _verify_signature(request) -> bool:
    """
    HMAC SHA256 of raw body using BITNOB_WEBHOOK_SECRET.
    Tries common header names if provider name differs.
    """
    secret = getattr(settings, "BITNOB_WEBHOOK_SECRET", None)
    if not secret:
        # In dev, allow if no secret configured
        return True
    sig = _read_header(request, "X-Bitnob-Signature", "X-Webhook-Signature", "X-Signature")
    if not sig:
        return False
    try:
        mac = hmac.new(str(secret).encode("utf-8"), request.body, hashlib.sha256).hexdigest()
        sig_clean = str(sig).replace("sha256=", "").strip().lower()
        return hmac.compare_digest(mac.lower(), sig_clean)
    except Exception:
        return False


def _amount_from_payload(data) -> Decimal:
    """
    Parse amount from payload in a tolerant way:
      - data["amount"] as string/number
      - or minor units: amount_cents / amount_minor with decimals (default 6 for USDT)
      - or nested: {"amount": {"value": "...", "decimals": 6}}
    """
    def D(x): return Decimal(str(x))

    amt = data.get("amount")
    if isinstance(amt, dict):
        if "value" in amt:
            return D(amt["value"])
        if "minor" in amt and "decimals" in amt:
            return D(amt["minor"]) / (Decimal(10) ** int(amt["decimals"]))
    if amt is not None:
        return D(amt)

    if "amount_cents" in data:
        return D(data["amount_cents"]) / D(100)

    if "amount_minor" in data:
        decimals = int(data.get("decimals", 6))  # USDT default 6
        return D(data["amount_minor"]) / (Decimal(10) ** decimals)

    raise InvalidOperation("No amount in payload")


def _ticker_from_event_or_data(event: str, data: dict) -> str:
    cur = (data.get("currency") or data.get("asset") or "").upper()
    if cur:
        return cur
    e = (event or "").lower()
    if "usdt" in e:
        return "USDT"
    if "usdc" in e:
        return "USDC"
    return "USDT"


def _network_from_chain(chain: str) -> str:
    c = (chain or "").upper()
    if "TRON" in c or "TRX" in c or "TRC" in c:
        return "TRON"
    if "ETH" in c or "ERC" in c or "ETHEREUM" in c:
        return "ETHEREUM"
    if "BSC" in c or "BEP" in c or "BNB" in c:
        return "BSC"
    return c or "TRON"


def _get_wallet_by_address(addr: str):
    """Schema-safe address lookup (supports 'address' and/or 'wallet_address')."""
    if not addr:
        return None
    q = Q()
    if _model_has_field(CryptoWallet, "address"):
        q |= Q(address__iexact=addr)
    if _model_has_field(CryptoWallet, "wallet_address"):
        q |= Q(wallet_address__iexact=addr)
    if not q:
        return None
    return CryptoWallet.objects.filter(q).first()


def _set_coin(obj, value):
    if hasattr(obj, "ticker"):
        obj.ticker = value
    elif hasattr(obj, "coin"):
        obj.coin = value


def _tx_type_field_name():
    if hasattr(CryptoTransaction, "tx_type"):
        return "tx_type"
    if hasattr(CryptoTransaction, "type"):
        return "type"
    return None


def _set_tx_type(obj, value):
    f = _tx_type_field_name()
    if f:
        setattr(obj, f, value)


def _set_review(obj, status: str = None, note: str = None):
    if status and hasattr(obj, "review_status"):
        obj.review_status = status
    if note is not None and hasattr(obj, "review_note"):
        obj.review_note = (obj.review_note or "") + (f"\n{note}" if note else "")


# ───────────────────────────────────────────────────────────────────
# Webhook View
# ───────────────────────────────────────────────────────────────────
@method_decorator(csrf_exempt, name="dispatch")
class BitnobStablecoinWebhook(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        # 1) Verify signature
        if not _verify_signature(request):
            _safe_log("bitnob", request, ok=False, note="Invalid signature")
            return Response({"error": "invalid signature"}, status=400)

        # 2) Parse body
        try:
            payload = request.data or json.loads(request.body.decode("utf-8"))
        except Exception:
            _safe_log("bitnob", request, ok=False, note="Invalid JSON")
            return Response({"error": "invalid json"}, status=400)

        event = payload.get("event") or payload.get("type") or ""
        data = payload.get("data") or {}

        event_id = payload.get("id") or data.get("id") or data.get("eventId") or data.get("txid") or data.get("reference")
        client_ref = data.get("client_reference") or data.get("clientRef") or data.get("reference")
        tx_hash = data.get("tx_hash") or data.get("txid") or data.get("hash")
        address = data.get("address") or data.get("to_address") or data.get("receiver") or ""
        from_address = data.get("from_address") or data.get("sender") or ""
        chain = (data.get("chain") or data.get("network") or "").upper()
        network = _network_from_chain(chain)
        ticker = _ticker_from_event_or_data(event, data)

        # 3) Idempotency (only duplicates if already logged or tx is finalized)
        if _already_seen(event_id, tx_hash, client_ref):
            _safe_log("bitnob", request, ok=True, note="Duplicate ignored", payload=payload)
            return Response({"ok": True, "duplicate": True})

        # 4) Pull amount
        try:
            amount = _amount_from_payload(data)
            if amount <= 0:
                raise InvalidOperation
        except Exception:
            _safe_log("bitnob", request, ok=False, note="Amount parse failed", payload=payload)
            return Response({"error": "invalid amount"}, status=400)

        # 5) Route by event
        ev = (event or "").lower()
        try:
            if "receive" in ev and ("success" in ev or "confirmed" in ev or "completed" in ev):
                # Credit user wallet by deposit address
                wallet = _get_wallet_by_address(address)
                if not wallet:
                    # If the address isn't ours, acknowledge but record
                    _safe_log("bitnob", request, ok=True, note="Address not ours", payload=payload)
                    return Response({"ok": True})

                with transaction.atomic():
                    w = CryptoWallet.objects.select_for_update().get(pk=wallet.pk)
                    new_bal = (getattr(w, "balance", Decimal("0")) or Decimal("0")) + amount
                    if hasattr(w, "balance"):
                        w.balance = new_bal
                        w.save(update_fields=["balance"])

                    # Create receive tx (idempotent by tx_hash/client_ref if available)
                    tx = _find_existing_tx_for_inflow(w, tx_hash, client_ref, ticker, network)
                    if not tx:
                        tx = CryptoTransaction()
                        if _model_has_field(CryptoTransaction, "user"):
                            tx.user = w.user
                        if _model_has_field(CryptoTransaction, "wallet"):
                            setattr(tx, "wallet", w)  # type: ignore[attr-defined]  # ← ensure FK link when present
                        _set_coin(tx, ticker)
                        _set_tx_type(tx, "receive")
                        if _model_has_field(CryptoTransaction, "network"):
                            tx.network = network
                        tx.amount = amount
                        if _model_has_field(CryptoTransaction, "tx_hash") and tx_hash:
                            tx.tx_hash = tx_hash
                        if _model_has_field(CryptoTransaction, "reference") and client_ref:
                            tx.reference = client_ref
                        if _model_has_field(CryptoTransaction, "status"):
                            tx.status = "completed"
                        _set_review(tx, status="approved", note="[webhook] receive confirmed")
                        tx.save()

                _safe_log("bitnob", request, ok=True, note="receive.completed", payload=payload)
                return Response({"ok": True})

            elif "send" in ev and ("success" in ev or "completed" in ev):
                # Mark outgoing tx completed; do not rebalance (balance was debited on initiate)
                tx = _find_outgoing_by_ref_or_hash(client_ref, tx_hash)
                if not tx:
                    # Create minimal record if none exists (edge case: provider-initiated)
                    tx = CryptoTransaction()
                    w = _get_wallet_by_address(from_address) or _get_wallet_by_address(address)
                    if w and _model_has_field(CryptoTransaction, "user"):
                        tx.user = w.user
                    if w and _model_has_field(CryptoTransaction, "wallet"):
                        setattr(tx, "wallet", w)  # type: ignore[attr-defined]
                    _set_coin(tx, ticker)
                    _set_tx_type(tx, "send")
                    if _model_has_field(CryptoTransaction, "network"):
                        tx.network = network
                    tx.amount = amount
                    if _model_has_field(CryptoTransaction, "reference") and client_ref:
                        tx.reference = client_ref
                    if _model_has_field(CryptoTransaction, "tx_hash") and tx_hash:
                        tx.tx_hash = tx_hash
                if _model_has_field(CryptoTransaction, "status"):
                    tx.status = "completed"
                _set_review(tx, status="approved", note="[webhook] send completed")
                tx.save()

                _safe_log("bitnob", request, ok=True, note="send.completed", payload=payload)
                return Response({"ok": True})

            elif "send" in ev and ("failed" in ev or "error" in ev or "reversed" in ev):
                # Mark outgoing as failed and refund balance (by user + ticker/coin + network)
                tx = _find_outgoing_by_ref_or_hash(client_ref, tx_hash)
                if tx and _model_has_field(CryptoWallet, "user"):
                    with transaction.atomic():
                        # Determine correct coin field and value
                        coin_field = (
                            "ticker" if _model_has_field(CryptoWallet, "ticker") else (
                                "coin" if _model_has_field(CryptoWallet, "coin") else None
                            )
                        )
                        coin_value = getattr(tx, "ticker", None) or getattr(tx, "coin", None)

                        filt = {"user": getattr(tx, "user", None), "network": getattr(tx, "network", None)}
                        if coin_field and coin_value:
                            filt[coin_field] = coin_value

                        w = CryptoWallet.objects.select_for_update().filter(**filt).first()

                        if w and _model_has_field(CryptoWallet, "balance"):
                            w.balance = (getattr(w, "balance", Decimal("0")) or Decimal("0")) + (tx.amount or amount)
                            w.save(update_fields=["balance"])
                        if _model_has_field(CryptoTransaction, "status"):
                            tx.status = "failed"
                        _set_review(tx, status="rejected", note="[webhook] send failed → refunded")
                        tx.save()
                _safe_log("bitnob", request, ok=True, note="send.failed", payload=payload)
                return Response({"ok": True})

            else:
                # Unhandled event, still 200 to avoid retries; we log it
                _safe_log("bitnob", request, ok=True, note=f"Unhandled event: {event}", payload=payload)
                return Response({"ok": True, "ignored": True})

        except Exception as e:
            _safe_log("bitnob", request, ok=False, note=f"Exception: {e}", payload=payload)
            return Response({"error": "internal error"}, status=500)


# ───────────────────────────────────────────────────────────────────
# Internal helpers for idempotency & logging
# ───────────────────────────────────────────────────────────────────
def _already_seen(event_id, tx_hash, client_ref) -> bool:
    """
    Only treat as duplicate if we've logged the webhook before (WebhookLog),
    or if there's already a *finalized* transaction with this hash/reference.
    """
    # WebhookLog-based idempotency (use only fields that exist)
    try:
        if client_ref and _model_has_field(WebhookLog, "reference"):
            if WebhookLog.objects.filter(reference=client_ref).exists():
                return True
    except Exception:
        pass

    qs = CryptoTransaction.objects.all()
    has_status = _model_has_field(CryptoTransaction, "status")
    final_statuses = {"completed", "failed", "success", "reversed"}

    if tx_hash and _model_has_field(CryptoTransaction, "tx_hash"):
        q = qs.filter(tx_hash__iexact=tx_hash)
        if has_status:
            q = q.filter(status__in=final_statuses)
        if q.exists():
            return True

    if client_ref and _model_has_field(CryptoTransaction, "reference"):
        q = qs.filter(reference__iexact=client_ref)
        if has_status:
            q = q.filter(status__in=final_statuses)
        if q.exists():
            return True

    return False


def _find_outgoing_by_ref_or_hash(client_ref, tx_hash):
    qs = CryptoTransaction.objects.all()
    ftype = _tx_type_field_name()
    if ftype:
        qs = qs.filter(**{f"{ftype}__iexact": "send"})

    if client_ref and _model_has_field(CryptoTransaction, "reference"):
        t = qs.filter(reference__iexact=client_ref).first()
        if t:
            return t
        t = qs.filter(reference__icontains=client_ref).first()
        if t:
            return t

    if tx_hash and _model_has_field(CryptoTransaction, "tx_hash"):
        t = qs.filter(tx_hash__iexact=tx_hash).first()
        if t:
            return t

    return None


def _find_existing_tx_for_inflow(wallet, tx_hash, client_ref, ticker=None, network=None):
    """
    Schema-safe lookup for an already-recorded receive transaction relating to this wallet/user.
    Prefer matching by hash/reference; fall back to user+ticker+network if present.
    """
    qs = CryptoTransaction.objects.all()
    if _model_has_field(CryptoTransaction, "user"):
        qs = qs.filter(user=wallet.user)
    if ticker and _model_has_field(CryptoTransaction, "ticker"):
        qs = qs.filter(ticker=ticker)
    if network and _model_has_field(CryptoTransaction, "network"):
        qs = qs.filter(network=network)

    ftype = _tx_type_field_name()
    if ftype:
        qs = qs.filter(**{f"{ftype}__iexact": "receive"})

    if tx_hash and _model_has_field(CryptoTransaction, "tx_hash"):
        t = qs.filter(tx_hash__iexact=tx_hash).first()
        if t:
            return t
    if client_ref and _model_has_field(CryptoTransaction, "reference"):
        t = qs.filter(reference__iexact=client_ref).first()
        if t:
            return t
    return None


def _safe_log(provider, request, ok=True, note="", payload=None):
    """Write to WebhookLog/AuditLog using your actual schema; never raise."""
    try:
        # WebhookLog
        if WebhookLog:
            body_text = request.body.decode("utf-8", errors="ignore")
            sig = _read_header(request, "X-Bitnob-Signature", "X-Webhook-Signature", "X-Signature")
            evt = None
            ref = None
            try:
                evt = (payload or {}).get("event") or (payload or {}).get("type")
                data = (payload or {}).get("data") or {}
                ref = data.get("client_reference") or data.get("clientRef") or data.get("reference")
            except Exception:
                pass

            kwargs = {}
            if _model_has_field(WebhookLog, "provider"):
                kwargs["provider"] = provider
            if _model_has_field(WebhookLog, "event_type") and evt:
                kwargs["event_type"] = evt
            if _model_has_field(WebhookLog, "reference") and ref:
                kwargs["reference"] = ref
            if _model_has_field(WebhookLog, "signature"):
                kwargs["signature"] = sig or ""
            if _model_has_field(WebhookLog, "ip_address"):
                kwargs["ip_address"] = request.META.get("REMOTE_ADDR")
            if _model_has_field(WebhookLog, "headers"):
                try:
                    kwargs["headers"] = dict(request.headers)
                except Exception:
                    kwargs["headers"] = {}
            if _model_has_field(WebhookLog, "payload"):
                try:
                    kwargs["payload"] = payload or json.loads(body_text or "{}")
                except Exception:
                    kwargs["payload"] = {}
            if _model_has_field(WebhookLog, "status"):
                kwargs["status"] = "ok" if ok else "error"
            if _model_has_field(WebhookLog, "error") and not ok:
                kwargs["error"] = note[:500]

            WebhookLog.objects.create(**kwargs)

        # AuditLog (optional, keep lightweight)
        if AuditLog:
            AuditLog.objects.create(
                action=f"webhook:{provider}",
                reference=(payload or {}).get("id") or "-",
                status="APPROVED" if ok else "REJECTED",
                notes=note[:500],
            )
    except Exception:
        # Never block webhook on logging issues
        pass
