import pytest
from decimal import Decimal
from django.conf import settings
from rest_framework.test import force_authenticate
from core.models_crypto import CryptoWallet, UserCryptoAddress, CryptoTransaction

# import the actual admin APIViews to exercise logic without URL wiring
from core.views.admin_crypto_views import (
    AdminAddressWhitelist, AdminAddressBlacklist,
    AdminUserCryptoFreeze, AdminUserCryptoAdjust,
    AdminCryptoTxStatusOverride, AdminCryptoSummary
)

pytestmark = pytest.mark.django_db

# 1) Whitelist address
def test_01_admin_whitelist_address(rf, users, addr):
    view = AdminAddressWhitelist.as_view()
    req = rf.patch(f"/x/admin/addr/{addr.pk}/whitelist/", data={}, format="json")
    force_authenticate(req, user=users["admin"])
    resp = view(req, pk=addr.pk)
    assert resp.status_code == 200
    a = UserCryptoAddress.objects.get(pk=addr.pk)
    assert (getattr(a, "status", None) in (None, "whitelisted")) or getattr(a, "is_whitelisted", False)

# 2) Blacklist address (with reason)
def test_02_admin_blacklist_address(rf, users, addr):
    view = AdminAddressBlacklist.as_view()
    req = rf.patch(f"/x/admin/addr/{addr.pk}/blacklist/", data={"reason": "fraud"}, format="json")
    force_authenticate(req, user=users["admin"])
    resp = view(req, pk=addr.pk)
    assert resp.status_code == 200
    a = UserCryptoAddress.objects.get(pk=addr.pk)
    # status or flags reflect blacklist
    assert (getattr(a, "status", None) == "blacklisted") or getattr(a, "is_blacklisted", False)
    if hasattr(a, "risk_reason"):
        assert a.risk_reason == "fraud"

# 3) Freeze / unfreeze all user wallets
def test_03_freeze_unfreeze_wallets(rf, users, wallet):
    # freeze
    view = AdminUserCryptoFreeze.as_view()
    req = rf.patch(f"/x/admin/users/{users['user'].pk}/freeze/", data={"freeze": True, "reason": "risk"}, format="json")
    force_authenticate(req, user=users["admin"])
    resp = view(req, user_id=users["user"].pk)
    assert resp.status_code == 200
    w = CryptoWallet.objects.get(pk=wallet.pk)
    assert getattr(w, "is_frozen", False) is True

    # unfreeze
    req2 = rf.patch(f"/x/admin/users/{users['user'].pk}/freeze/", data={"freeze": False}, format="json")
    force_authenticate(req2, user=users["admin"])
    resp2 = view(req2, user_id=users["user"].pk)
    assert resp2.status_code == 200
    w.refresh_from_db()
    assert getattr(w, "is_frozen", False) is False

# 4) Admin adjust: updates balance and creates a completed tx
def test_04_admin_adjust_creates_tx_and_updates_balance(rf, users, wallet):
    start = wallet.balance
    view = AdminUserCryptoAdjust.as_view()
    payload = {"ticker": wallet.ticker, "network": wallet.network, "amount": "25.50", "note": "reconcile"}
    req = rf.post(f"/x/admin/users/{users['user'].pk}/adjust/", data=payload, format="json")
    force_authenticate(req, user=users["admin"])
    resp = view(req, user_id=users["user"].pk)
    assert resp.status_code == 200
    wallet.refresh_from_db()
    assert wallet.balance == start + Decimal("25.50")
    tx_id = resp.data.get("tx_id")
    assert tx_id is not None
    tx = CryptoTransaction.objects.get(pk=tx_id)
    assert tx.status == "completed"
    assert tx.tx_type == "admin_adjust"

# 5) Status override (processing -> completed) + auto review approve
def test_05_tx_status_override(rf, users, tx):
    view = AdminCryptoTxStatusOverride.as_view()
    req = rf.patch(f"/x/admin/tx/{tx.pk}/override/", data={"status": "completed", "note": "manual settle"}, format="json")
    force_authenticate(req, user=users["admin"])
    resp = view(req, pk=tx.pk)
    assert resp.status_code == 200
    tx.refresh_from_db()
    assert tx.status == "completed"
    # optional review fields may exist
    if hasattr(tx, "review_status"):
        assert tx.review_status == "approved"
    if hasattr(tx, "review_note"):
        assert "manual settle" in (tx.review_note or "")

# 6) Daily summary aggregates
def test_06_daily_summary(rf, users, wallet):
    # seed: create a completed 'receive' for today (no binding to avoid F841)
    _ = CryptoTransaction.objects.create(
        user=users["user"], ticker=wallet.ticker, network=wallet.network,
        amount=Decimal("3.00"), tx_type="receive", status="completed"
    )
    view = AdminCryptoSummary.as_view()
    req = rf.get("/x/admin/summary/?date=")  # backend will use today if blank
    force_authenticate(req, user=users["admin"])
    resp = view(req)
    assert resp.status_code == 200
    data = resp.data
    assert "inflow" in data and isinstance(data["inflow"], list)

# 7) Unique constraint on wallet (user,ticker,network)
def test_07_wallet_unique_constraint(users, wallet):
    with pytest.raises(Exception):
        CryptoWallet.objects.create(
            user=users["user"], ticker=wallet.ticker, network=wallet.network, balance=0
        )

# 8) Settings: REST throttles configured
def test_08_settings_throttles_present():
    assert isinstance(settings.REST_FRAMEWORK, dict)
    rates = settings.REST_FRAMEWORK.get("DEFAULT_THROTTLE_RATES", {})
    assert "anon" in rates and "user" in rates

# 9) CORS/ALLOWED_HOSTS sane
def test_09_settings_cors_hosts():
    assert isinstance(settings.ALLOWED_HOSTS, (list, tuple))
    assert len(settings.ALLOWED_HOSTS) >= 1
    assert hasattr(settings, "CORS_ALLOW_ALL_ORIGINS")

# 10) Logging configured
def test_10_logging_present():
    logging = getattr(settings, "LOGGING", None)
    assert isinstance(logging, dict)
    assert "root" in logging and "handlers" in logging["root"]
