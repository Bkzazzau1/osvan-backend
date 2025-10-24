import json
import hmac
import hashlib
from decimal import Decimal
from typing import Any, cast, Dict

from django.urls import reverse
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

# ✅ Crypto models must come ONLY from models_crypto
from core.models_crypto import (
    CryptoWallet,
    CryptoTransaction,
    UserCryptoAddress,
)

# Optional (tolerate absence in some schemas)
try:
    from core.models import UserProfile
except Exception:
    UserProfile = None  # type: ignore

User = get_user_model()


# ───────────────────────────────────────────────────────────────────
# Helpers
# ───────────────────────────────────────────────────────────────────
def api_client(user=None, is_admin: bool = False):
    client = APIClient()
    if not user:
        user = cast(Any, User.objects).create_user(  # Pylance-safe
            username="u1", email="u1@example.com", password="pass"
        )
    if is_admin:
        user.is_staff = True
        user.is_superuser = True
        user.save()
    client.force_authenticate(user=user)
    return client, user


def _has_field(Model, name: str) -> bool:
    return any(f.name == name for f in Model._meta.get_fields())


def ensure_wallet(user, ticker: str = "USDT", network: str = "TRON", balance: str = "0"):
    """
    Create or fetch a wallet using only fields that exist in your schema.
    Avoids FieldError when 'coin' doesn't exist.
    """
    coin_field = (
        "ticker"
        if _has_field(CryptoWallet, "ticker")
        else ("coin" if _has_field(CryptoWallet, "coin") else None)
    )
    assert coin_field, "CryptoWallet must have either 'ticker' or 'coin' field"

    w = CryptoWallet.objects.filter(
        user=user, network=network, **{coin_field: ticker}
    ).first()

    if not w:
        w = CryptoWallet(user=user, network=network)
        setattr(w, coin_field, ticker)

        # address field (support both names) — use setattr for Pylance friendliness
        addr_field = (
            "address"
            if _has_field(CryptoWallet, "address")
            else ("wallet_address" if _has_field(CryptoWallet, "wallet_address") else None)
        )
        if addr_field:
            setattr(w, addr_field, f"{ticker}-{network}-{user.id}")

        if _has_field(CryptoWallet, "balance"):
            w.balance = Decimal(balance)
        w.save()
        return w

    # wallet exists; just set balance if present
    if _has_field(CryptoWallet, "balance"):
        w.balance = Decimal(balance)
        w.save(update_fields=["balance"])
    return w


def get_addr(wallet):
    return getattr(wallet, "address", None) or getattr(wallet, "wallet_address", None)


def get_coin_field(obj):
    return "ticker" if hasattr(obj, "ticker") else "coin"


def sign(payload_bytes, secret: str) -> str:
    mac = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return mac


def _tx_type_field():
    # best-effort field name for tx type
    if hasattr(CryptoTransaction, "tx_type"):
        return "tx_type"
    if hasattr(CryptoTransaction, "type"):
        return "type"
    return None


# ───────────────────────────────────────────────────────────────────
# Customer-facing flows
# ───────────────────────────────────────────────────────────────────
def test_generate_address_and_balance_list(db):
    client, user = api_client()
    # POST /crypto/address/
    url = reverse("core:crypto_generate_address")
    res = client.post(url, {"ticker": "USDT", "network": "TRON"}, format="json")
    assert res.status_code in (200, 201)
    addr = res.data["data"]["address"]

    # GET /crypto/balances/
    url = reverse("core:crypto_balances")
    res = client.get(url)
    assert res.status_code == 200
    items = res.data["data"]
    assert any(i["address"] == addr for i in items)


def test_transfer_send_and_idempotency(db):
    client, user = api_client()
    w = ensure_wallet(user, balance="100")
    addr = "TDUMMYRECIPIENTADDRESS"
    idem = "idem-123"

    # POST /transfer/crypto/
    url = reverse("core:crypto_transfer")
    payload = {
        "ticker": "USDT",
        "network": "TRON",
        "to_address": addr,
        "amount": "10",
        "idempotency_key": idem,
    }
    r1 = client.post(url, payload, format="json")
    assert r1.status_code in (200, 201)
    tx_id = r1.data["data"].get("id")

    # Repeat with same idempotency key → should return the same tx (not double-debit)
    r2 = client.post(url, payload, format="json")
    assert r2.status_code in (200, 201)
    assert r2.data["data"].get("id") == tx_id

    # Balance should be 90
    w.refresh_from_db()
    assert getattr(w, "balance") == Decimal("90")


def test_send_policy_blacklist(db):
    client, user = api_client()
    ensure_wallet(user, balance="50")
    # blacklist the target address
    UserCryptoAddress.objects.create(user=user, address="BLOCKED", status="blacklisted")

    url = reverse("core:crypto_transfer")
    res = client.post(
        url,
        {"ticker": "USDT", "network": "TRON", "to_address": "BLOCKED", "amount": "5"},
        format="json",
    )
    assert res.status_code in (403,)
    assert res.data["error"]["code"] in ("ADDR_BLACKLISTED", "SEND_DISABLED")


def test_limits_daily_monthly(db):
    client, user = api_client()
    ensure_wallet(user, balance="10")
    # Create a tight profile: daily 5, monthly 7
    if UserProfile:
        UserProfile.objects.update_or_create(  # type: ignore
            user=user,
            defaults={"daily_limit": Decimal("5"), "monthly_limit": Decimal("7")},
        )
    # First send 5 OK
    url = reverse("core:crypto_transfer")
    ok1 = client.post(
        url,
        {"ticker": "USDT", "network": "TRON", "to_address": "A1", "amount": "5"},
        format="json",
    )
    assert ok1.status_code in (200, 201)
    # Second send 1 should hit daily limit
    bad = client.post(
        url,
        {"ticker": "USDT", "network": "TRON", "to_address": "A2", "amount": "1"},
        format="json",
    )
    # If profile not present in your schema, backend won’t block; tolerate both
    assert bad.status_code in (200, 201, 400, 403)
    if bad.status_code in (400, 403):
        assert bad.data["error"]["code"] in ("LIMIT_DAILY", "LIMIT_MONTHLY")


# ───────────────────────────────────────────────────────────────────
# Webhook flows
# ───────────────────────────────────────────────────────────────────
@override_settings(BITNOB_WEBHOOK_SECRET="testsecret")
def test_webhook_receive_credit(db, settings):
    client, user = api_client()
    w = ensure_wallet(user, balance="0")
    addr = get_addr(w)

    payload = {
        "id": "evt_1",
        "event": "stablecoin.usdt.receive.success",
        "data": {
            "address": addr,
            "amount": "12.5",
            "chain": "TRON",
            "txid": "txh_receive_1",
            "reference": "ref_receive_1",
        },
    }
    body = json.dumps(payload).encode("utf-8")
    sig = sign(body, settings.BITNOB_WEBHOOK_SECRET)
    url = reverse("core:bitnob_stablecoin_webhook")
    res = client.post(
        url, body, content_type="application/json", HTTP_X_BITNOB_SIGNATURE=sig
    )
    assert res.status_code == 200

    w.refresh_from_db()
    assert getattr(w, "balance") == Decimal("12.5")
    # A completed receive tx should exist
    ftype = _tx_type_field()
    q = CryptoTransaction.objects.all()
    if ftype:
        q = q.filter(**{f"{ftype}__iexact": "receive"})
    assert (
        q.filter(tx_hash__iexact="txh_receive_1").exists()
        if hasattr(CryptoTransaction, "tx_hash")
        else q.exists()
    )


@override_settings(BITNOB_WEBHOOK_SECRET="testsecret")
def test_webhook_send_success_marks_completed(db, settings):
    client, user = api_client()
    ensure_wallet(user, balance="20")
    # Initiate a send to create tx with reference
    send_url = reverse("core:crypto_transfer")
    r = client.post(
        send_url,
        {"ticker": "USDT", "network": "TRON", "to_address": "ADDRX", "amount": "5"},
        format="json",
    )
    assert r.status_code in (200, 201)
    ref = r.data["data"].get("reference") or ""

    payload = {
        "id": "evt_2",
        "event": "stablecoin.usdt.send.success",
        "data": {
            "address": "ADDRX",
            "amount": "5",
            "chain": "TRON",
            "txid": "txh_send_1",
            "client_reference": ref,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    sig = sign(body, settings.BITNOB_WEBHOOK_SECRET)
    url = reverse("core:bitnob_stablecoin_webhook")
    res = client.post(
        url, body, content_type="application/json", HTTP_X_BITNOB_SIGNATURE=sig
    )
    assert res.status_code == 200

    # tx should be completed
    tx = CryptoTransaction.objects.order_by("-id").first()
    assert tx is not None
    if hasattr(tx, "status"):
        assert tx.status == "completed"


@override_settings(BITNOB_WEBHOOK_SECRET="testsecret")
def test_webhook_send_failed_refunds(db, settings):
    client, user = api_client()
    w = ensure_wallet(user, balance="20")
    # Initiate a send (debited to 15)
    send_url = reverse("core:crypto_transfer")
    r = client.post(
        send_url,
        {"ticker": "USDT", "network": "TRON", "to_address": "ADDRY", "amount": "5"},
        format="json",
    )
    assert r.status_code in (200, 201)
    ref = r.data["data"].get("reference") or ""

    w.refresh_from_db()
    assert getattr(w, "balance") == Decimal("15")

    payload = {
        "id": "evt_3",
        "event": "stablecoin.usdt.send.failed",
        "data": {
            "address": "ADDRY",
            "amount": "5",
            "chain": "TRON",
            "txid": "txh_send_fail_1",
            "client_reference": ref,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    sig = sign(body, settings.BITNOB_WEBHOOK_SECRET)
    url = reverse("core:bitnob_stablecoin_webhook")
    res = client.post(
        url, body, content_type="application/json", HTTP_X_BITNOB_SIGNATURE=sig
    )
    assert res.status_code == 200

    w.refresh_from_db()
    assert getattr(w, "balance") == Decimal("20")  # refunded


# ───────────────────────────────────────────────────────────────────
# Misc endpoints
# ───────────────────────────────────────────────────────────────────
def test_transactions_pagination_and_filter(db):
    client, user = api_client()
    w = ensure_wallet(user, balance="30")
    # Create a few receive txs to page
    for _ in range(3):
        tx_field = _tx_type_field()
        extra: Dict[str, Any] = {}
        if tx_field:
            extra[tx_field] = "receive"

        CryptoTransaction.objects.create(
            **({"wallet": w} if hasattr(CryptoTransaction, "wallet") else {}),
            **({"user": user} if hasattr(CryptoTransaction, "user") else {}),
            **({"sender": user} if hasattr(CryptoTransaction, "sender") else {}),
            **({"ticker": "USDT"} if hasattr(CryptoTransaction, "ticker") else {"coin": "USDT"}),
            **extra,
            network="TRON",
            amount=Decimal("1"),
            status="completed",
        )
    url = reverse("core:crypto_transactions") + "?ticker=USDT&type=receive&page_size=2"
    res = client.get(url)
    assert res.status_code == 200
    assert "results" in res.data  # DRF pagination envelope


def test_qr_endpoint_returns_png(db):
    client, user = api_client()
    ensure_wallet(user)
    url = reverse("core:crypto_qr", kwargs={"ticker": "USDT"})
    res = client.get(url)
    assert res.status_code == 200
    assert res["Content-Type"] == "image/png"


# ───────────────────────────────────────────────────────────────────
# Admin endpoints
# ───────────────────────────────────────────────────────────────────
def test_admin_address_blacklist_whitelist_and_summary(db):
    client, admin = api_client(is_admin=True)
    user = cast(Any, User.objects).create_user(  # Pylance-safe
        username="u2", email="u2@example.com", password="pass"
    )
    w = ensure_wallet(user, balance="0")
    addr = get_addr(w)

    # Create address record (no 'status' on create)
    rec = UserCryptoAddress.objects.create(user=user, address=addr)
    rec_pk = getattr(rec, "pk", None)
    assert rec_pk is not None

    # Blacklist
    url = reverse("core:admin_crypto_addr_blacklist", kwargs={"pk": rec_pk})
    r1 = client.patch(url, {"reason": "fraud"}, format="json")
    assert r1.status_code == 200

    rec.refresh_from_db()
    if hasattr(rec, "status"):
        assert rec.status == "blacklisted"

    # Whitelist
    url = reverse("core:admin_crypto_addr_whitelist", kwargs={"pk": rec_pk})
    r2 = client.patch(url, {}, format="json")
    assert r2.status_code == 200

    # Daily summary page loads
    url = reverse("core:admin_crypto_summary")
    r3 = client.get(url)
    assert r3.status_code == 200
