from django.urls import reverse

# Prefer absolute import (pytest/CI), fall back to relative for editors
try:
    from core.tests.utils import api_client, ensure_wallet, get_addr
except ImportError:
    from .utils import api_client, ensure_wallet, get_addr


def test_self_send_blocked(db):
    client, user = api_client()
    w = ensure_wallet(user, balance="10")
    addr = get_addr(w)
    url = reverse("core:crypto_transfer")
    res = client.post(url, {"ticker": "USDT", "network": "TRON", "to_address": addr, "amount": "1"}, format="json")
    assert res.status_code == 400
    assert res.data["error"]["code"] == "SELF_TRANSFER_NOT_ALLOWED"


def test_throttle_scope_exists(db, settings):
    # we don't assert the rate (time-based), just that settings include the scope
    assert "DEFAULT_THROTTLE_RATES" in settings.REST_FRAMEWORK
    assert "crypto_send" in settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
