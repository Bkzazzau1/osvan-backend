# core/services/brails_card_service.py
from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.conf import settings

# Reuse our resilient HTTP client (handles headers, base_url, retries, errors)
from .brails_client import BrailsClient, BrailsError

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _client() -> Optional[BrailsClient]:
    """
    Build a Brails client if settings are present. If keys are missing,
    return None so callers can fail gracefully instead of crashing at import time.
    """
    try:
        return BrailsClient()
    except Exception as e:
        # Missing settings or invalid config — log and return None
        logger.warning("brails: client unavailable: %s", e)
        return None


def _mask(number: Optional[str]) -> str:
    if not number:
        return "**** **** **** ****"
    s = "".join(str(number).split())
    if len(s) >= 4:
        return f"**** **** **** {s[-4:]}"
    return "**** **** **** ****"


def _str(v: Any) -> str:
    return "" if v is None else str(v)


def _num_to_str_amount(v: Any, currency: str = "") -> str:
    """
    Convert numeric to a string the Flutter CardModel can display.
    If currency provided, prefix; otherwise return plain toString.
    """
    if v is None:
        return f"{currency} 0.00".strip()
    if isinstance(v, (int, float, Decimal)):
        try:
            amt = f"{Decimal(v):.2f}"
        except Exception:
            amt = str(v)
    else:
        # assume already string
        amt = str(v)
    return f"{currency} {amt}".strip() if currency else amt


def _normalize_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize provider card payload to frontend contract.
    """
    # ids
    pid = raw.get("id") or raw.get("cardId") or raw.get("provider_id") or raw.get("card_id")
    card_id = _str(pid) or _str(raw.get("pk") or raw.get("uid"))

    # brand/provider/type
    brand = _str(raw.get("brand") or raw.get("cardBrand") or raw.get("provider")).lower()
    ctype = _str(raw.get("type") or raw.get("cardType")).lower() or "virtual"

    # number / last4
    number_raw = _str(raw.get("number") or raw.get("pan") or raw.get("cardNumber"))
    last4 = _str(raw.get("last4"))
    number = (
        _mask(number_raw)
        if number_raw and "****" not in number_raw
        else (number_raw or (_mask(last4) if last4 else "**** **** **** ****"))
    )

    # expiry
    expiry = _str(raw.get("expiry") or raw.get("expiryDate") or raw.get("exp") or "00/00")

    # currency + balance
    currency = _str(raw.get("currency") or raw.get("currency_code")).upper()
    balance = _num_to_str_amount(raw.get("balance"), currency)

    # status / frozen
    status = _str(raw.get("status") or raw.get("state") or "active").lower()
    frozen = bool(raw.get("frozen", False) or status == "frozen")

    return {
        "id": card_id or "unknown",
        "type": ctype or "virtual",
        "provider": brand or "visa",
        "balance": balance,
        "number": number,
        "expiry": expiry,
        "frozen": frozen,
        "status": status or "active",
        "currency": currency or "USD",
    }


def _ok(data: Any) -> Any:
    return data


def _err(msg: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {"error": msg}
    if payload:
        out["payload"] = payload
    return out


# ─────────────────────────────────────────────────────────────
# Public API used by core/views/card_views.py
# ─────────────────────────────────────────────────────────────
def list_cards(*, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    GET /virtualcards
    Returns normalized list for Flutter. If Brails isn't configured, return [].
    """
    cli = _client()
    if not cli:
        logger.info("brails.virtualcards.list: disabled or not configured; returning [].")
        return []

    try:
        path = "virtualcards"
        params = {"userId": user_id} if user_id else None
        resp = cli._request("GET", path, params=params)
        items = resp.get("data") if isinstance(resp, dict) else resp
        if not isinstance(items, list):
            items = []
        out = [_normalize_card(item) for item in items if isinstance(item, dict)]
        logger.info("brails.virtualcards.list ok count=%s user_id=%s", len(out), user_id)
        return out
    except BrailsError as e:
        logger.error("brails.virtualcards.list provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return []
    except Exception:
        logger.exception("brails.virtualcards.list unexpected_error")
        return []


def request_card(
    *,
    user_id: int,
    customerEmail: Optional[str] = None,
    cardBrand: str = "visa",
    cardType: str = "virtual",
    amount: Optional[Decimal] = None,
    reference: Optional[str] = None,
    firstName: Optional[str] = None,
    lastName: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    POST /virtualcards/create
    """
    cli = _client()
    if not cli:
        return _err("Brails not configured")

    ref = reference or uuid.uuid4().hex
    idem = idempotency_key or ref

    body = {
        "userId": user_id,
        "customerEmail": customerEmail,
        "cardBrand": cardBrand,
        "cardType": cardType,
        "amount": str(amount) if amount is not None else None,
        "reference": ref,
        "firstName": firstName,
        "lastName": lastName,
    }
    body = {k: v for k, v in body.items() if v not in (None, "", [])}

    try:
        resp = cli._request(
            "POST",
            "virtualcards/create",
            json_body=body,
            idempotency_key=idem,
        )
        data = resp.get("data") if isinstance(resp, dict) else resp
        normalized = None
        if isinstance(data, dict):
            normalized = _normalize_card(data)
        elif isinstance(resp, dict):
            normalized = _normalize_card(resp)
        if normalized:
            logger.info("brails.virtualcards.create ok user_id=%s brand=%s type=%s", user_id, cardBrand, cardType)
            return normalized
        logger.warning("brails.virtualcards.create unexpected_response resp=%s", str(resp)[:500])
        return _err("Unexpected response from provider", {"resp": resp})
    except BrailsError as e:
        logger.error("brails.virtualcards.create provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return _err("Provider error", {"status": e.status, "payload": e.payload})
    except Exception:
        logger.exception("brails.virtualcards.create unexpected_error")
        return _err("Unexpected error")


def get_card_pin(card_id: str | int) -> Dict[str, Any]:
    """
    GET /virtualcards/{id}/pin
    Returns {"pin": "1234"} if available.
    """
    cli = _client()
    if not cli:
        return _err("Brails not configured")

    try:
        resp = cli._request("GET", f"virtualcards/{card_id}/pin")
        data = resp.get("data") if isinstance(resp, dict) else resp
        pin = None
        if isinstance(data, dict):
            pin = data.get("pin")
        elif isinstance(resp, dict):
            pin = resp.get("pin")
        if not pin:
            logger.warning("brails.virtualcards.pin missing card_id=%s", card_id)
            return _err("PIN not available")
        logger.info("brails.virtualcards.pin ok card_id=%s", card_id)
        return _ok({"pin": str(pin)})
    except BrailsError as e:
        logger.error("brails.virtualcards.pin provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return _err("Provider error", {"status": e.status, "payload": e.payload})
    except Exception:
        logger.exception("brails.virtualcards.pin unexpected_error")
        return _err("Unexpected error")


def freeze_card(card_id: str | int, *, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    """
    POST /virtualcards/{id}/freeze
    """
    cli = _client()
    if not cli:
        return _err("Brails not configured")

    idem = idempotency_key or uuid.uuid4().hex
    try:
        resp = cli._request(
            "POST",
            f"virtualcards/{card_id}/freeze",
            idempotency_key=idem,
        )
        logger.info("brails.virtualcards.freeze ok card_id=%s", card_id)
        return _ok(resp if isinstance(resp, dict) else {"ok": True})
    except BrailsError as e:
        logger.error("brails.virtualcards.freeze provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return _err("Provider error", {"status": e.status, "payload": e.payload})
    except Exception:
        logger.exception("brails.virtualcards.freeze unexpected_error")
        return _err("Unexpected error")


def unfreeze_card(card_id: str | int, *, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    """
    POST /virtualcards/{id}/unfreeze
    """
    cli = _client()
    if not cli:
        return _err("Brails not configured")

    idem = idempotency_key or uuid.uuid4().hex
    try:
        resp = cli._request(
            "POST",
            f"virtualcards/{card_id}/unfreeze",
            idempotency_key=idem,
        )
        logger.info("brails.virtualcards.unfreeze ok card_id=%s", card_id)
        return _ok(resp if isinstance(resp, dict) else {"ok": True})
    except BrailsError as e:
        logger.error("brails.virtualcards.unfreeze provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return _err("Provider error", {"status": e.status, "payload": e.payload})
    except Exception:
        logger.exception("brails.virtualcards.unfreeze unexpected_error")
        return _err("Unexpected error")


def delete_card(card_id: str | int, *, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    """
    DELETE /virtualcards/{id}
    Some providers prefer POST /virtualcards/{id}/terminate — adjust path if needed.
    """
    cli = _client()
    if not cli:
        return _err("Brails not configured")

    idem = idempotency_key or uuid.uuid4().hex
    try:
        resp = cli._request(
            "DELETE",
            f"virtualcards/{card_id}",
            idempotency_key=idem,
        )
        logger.info("brails.virtualcards.delete ok card_id=%s", card_id)
        return _ok(resp if isinstance(resp, dict) else {"status": "deleted"})
    except BrailsError as e:
        logger.error("brails.virtualcards.delete provider_error status=%s payload=%s", e.status, getattr(e, "payload", None))
        return _err("Provider error", {"status": e.status, "payload": e.payload})
    except Exception:
        logger.exception("brails.virtualcards.delete unexpected_error")
        return _err("Unexpected error")
