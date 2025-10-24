# core/services/crypto_provider.py
from __future__ import annotations

import os
from decimal import Decimal
from typing import List, Optional, Tuple
from dataclasses import dataclass

from django.conf import settings

# ✅ Use Brails (primary)
try:
    # expected thin wrapper you’ll keep in core/services/brails_client.py
    # with methods: create_deposit_address(...) and send_stablecoin(...)
    from core.services.brails_client import BrailsClient  # type: ignore
except Exception:  # pragma: no cover
    BrailsClient = None  # type: ignore


# ───────────────────────── models ─────────────────────────
@dataclass
class ProviderBalance:
    coin: str
    network: str
    balance: Decimal


@dataclass
class ProviderTx:
    id: str
    type: str  # "deposit" | "withdrawal"
    coin: str
    network: str
    amount: Decimal
    status: str
    created_at: object  # provider’s native type


# ───────────────────────── fake client ─────────────────────────
class _FakeClient:
    """Zero-latency stub for local/dev. No network calls."""
    def __init__(self, user_id: int, email: str):
        self.user_id = user_id
        self.email = email

    # stablecoin deposit address (Brails style)
    def create_deposit_address(self, *, coin: str, chain: str, customer_email: str, label: str):
        # mimic TRON-style prefix so QA can quickly spot
        prefix = {
            "TRON": "TFAKE",
            "BSC": "0xFAKEbsc",
            "ETHEREUM": "0xFAKEeth",
            "POLYGON": "0xFAKEpoly",
            "TON": "UQFAKEton",
            "SOLANA": "SoFaKe",
        }.get(chain.upper(), "0xFAKE")
        return {"address": f"{prefix}_{label}_{self.user_id}", "tag": None, "provider": "Brails(Fake)"}

    # stablecoin send (Brails style)
    def send_stablecoin(self, *, coin: str, chain: str, to_address: str, amount: Decimal, reference: str, customer_email: str, description: str | None = None):
        return {"ref": f"FAKE_{coin}_{chain}_{self.user_id}", "status": "PENDING", "tx_hash": None}


# ───────────────────────── provider ─────────────────────────
class CryptoProvider:
    """
    Provider wrapper targeting **Brails**.
    - In dev: uses a fake client when USE_FAKE_CRYPTO is True (no network).
    - In prod: delegates to BrailsClient (you configure base URL + API key there).
    Public API (kept stable for views):
        generate_address(coin, network) -> (coin, network, address, memo_or_tag)
        send(coin, network, to_address, amount, memo=None) -> reference string
    """

    def __init__(self, user):
        self.user = user
        self.email = getattr(user, "email", "user@example.com")
        self.default_network = getattr(settings, "DEFAULT_CRYPTO_NETWORK", "TRON").upper()

        use_fake = False
        try:
            use_fake = bool(getattr(settings, "USE_FAKE_CRYPTO", False))
        except Exception:
            pass
        if not use_fake:
            use_fake = os.getenv("USE_FAKE_CRYPTO", "false").lower() in ("1", "true", "yes")

        if use_fake:
            self.client = _FakeClient(getattr(user, "id", 0), self.email)
        else:
            if BrailsClient is None:
                raise RuntimeError("Brails client not available and USE_FAKE_CRYPTO is false")
            self.client = BrailsClient()  # reads settings for base URL + secret

    # ---- BALANCES (not used; DB is source of truth) ----
    def get_balances(self) -> List[ProviderBalance]:
        return []

    # ---- TRANSACTIONS (optional; not needed for FE flow) ----
    def get_transactions(self) -> List[ProviderTx]:
        # Not required for the Flutter contract; keep empty or implement via Brails list if you need it.
        return []

    # ---- ADDRESS GENERATION ----
    def generate_address(self, coin: str, network: Optional[str] = None) -> Tuple[str, Optional[str], str, Optional[str]]:
        """
        Returns: (coin, network, address, memo_or_tag)
        - Stablecoins (USDT/USDC): (COIN, NETWORK, <addr>, <tag|None>)
        - BTC is not supported by Brails stablecoin API → raise for clarity.
        """
        coin_up = (coin or "").upper()
        if coin_up == "BTC":
            raise NotImplementedError("BTC address generation is not supported via Brails stablecoin API")

        chain_up = (network or self.default_network or "TRON").upper()
        res = self.client.create_deposit_address(
            coin=coin_up,
            chain=chain_up,
            customer_email=self.email,
            label=str(getattr(self.user, "id", "")),
        )
        address = str(res.get("address") or "")
        tag = res.get("tag")  # may be None for TRON
        return coin_up, chain_up, address, tag

    # ---- SEND ----
    def send(self, coin: str, network: str, to_address: str, amount: Decimal, memo: Optional[str] = None) -> str:
        """
        Execute a stablecoin transfer via Brails.
        - `amount` is a Decimal in asset units (e.g., 12.34 USDT). The BrailsClient does any minor-unit conversion.
        Returns a non-empty provider reference string.
        """
        coin_up = (coin or "").upper()
        if coin_up == "BTC":
            raise NotImplementedError("BTC sends are not supported via Brails stablecoin API")

        chain_up = (network or self.default_network or "TRON").upper()
        base_ref = f"SND_{getattr(self.user, 'id', '0')}"
        res = self.client.send_stablecoin(
            coin=coin_up,
            chain=chain_up,
            to_address=to_address,
            amount=amount,
            reference=base_ref,
            customer_email=self.email,
            description=memo or "",
        )
        # Accept common keys
        ref = str(res.get("ref") or res.get("reference") or "")
        if not ref:
            raise ValueError("Provider did not return a reference for stablecoin transfer")
        return ref
