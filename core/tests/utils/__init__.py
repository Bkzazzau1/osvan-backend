# core/tests/utils/__init__.py
from decimal import Decimal
from typing import Tuple, Any, cast

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.test import APIClient

from core.models_crypto import CryptoWallet, UserCryptoAddress


def api_client(is_admin: bool = False) -> Tuple[APIClient, object]:
    U = get_user_model()
    objs: Any = cast(Any, U.objects)  # Pylance-safe: Django manager is dynamic

    if is_admin:
        user = objs.create_superuser(username="admin_test", email="admin@test.io", password="pass")
    else:
        user = objs.create_user(username="user_test", email="user@test.io", password="pass")

    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _coin_field() -> str:
    try:
        fields = {f.name for f in CryptoWallet._meta.get_fields()}  # type: ignore[attr-defined]
        return "ticker" if "ticker" in fields else "coin"
    except Exception:
        return "ticker"


def ensure_wallet(user, balance: str = "0", ticker: str = "USDT", network: str = "TRON") -> CryptoWallet:
    cf = _coin_field()
    with transaction.atomic():
        w, _ = CryptoWallet.objects.get_or_create(
            user=user,
            **{cf: ticker, "network": network},
            defaults={"balance": Decimal(balance)},
        )
        # set/adjust balance explicitly for the test setup
        w.balance = Decimal(balance)
        # add an address field if model supports it so tests can self-send check
        address = "TTESTADDR_" + str(user.id)
        if hasattr(w, "address"):
            setattr(w, "address", address)
        if hasattr(w, "wallet_address"):
            setattr(w, "wallet_address", address)
        w.save()

        # ensure UserCryptoAddress exists for self-send guard
        addr_kwargs = {"user": user}
        if hasattr(UserCryptoAddress, "address"):
            addr_kwargs["address"] = address
        elif hasattr(UserCryptoAddress, "wallet_address"):
            addr_kwargs["wallet_address"] = address
        UserCryptoAddress.objects.get_or_create(
            **addr_kwargs,
            defaults={
                "network": network if hasattr(UserCryptoAddress, "network") else None,
                "ticker": ticker if hasattr(UserCryptoAddress, "ticker") else None,
            },
        )
        return w


def get_addr(wallet: CryptoWallet) -> str:
    # prefer wallet address, fall back to user address record
    for f in ("address", "wallet_address"):
        if hasattr(wallet, f):
            v = getattr(wallet, f)
            if v:
                return v
    q = UserCryptoAddress.objects.filter(user=wallet.user)
    if hasattr(UserCryptoAddress, "ticker") and hasattr(wallet, "ticker"):
        q = q.filter(ticker=getattr(wallet, "ticker"))
    if hasattr(UserCryptoAddress, "coin") and hasattr(wallet, "coin"):
        q = q.filter(ticker=getattr(wallet, "coin"))  # tolerate schemas where tx uses ticker
    if hasattr(UserCryptoAddress, "network") and hasattr(wallet, "network"):
        q = q.filter(network=wallet.network)
    rec = q.first()
    if rec:
        for f in ("address", "wallet_address"):
            if hasattr(rec, f):
                v = getattr(rec, f)
                if v:
                    return v
    return "T_FALLBACK_ADDR"
