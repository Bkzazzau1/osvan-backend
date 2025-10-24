# core/services/bitnob.py
import requests
from dataclasses import dataclass
from typing import Optional, Dict, Any, List
from django.conf import settings

class BitnobError(Exception):
    pass

@dataclass
class BitnobTx:
    id: str
    type: str
    action: str
    amount: str
    status: str
    channel: str
    createdAt: str
    reference: Optional[str] = None
    currency: Optional[str] = None
    chain: Optional[str] = None
    assetType: Optional[str] = None
    address: Optional[str] = None

class BitnobClient:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.base_url = (base_url or settings.BITNOB_BASE_URL).rstrip("/")
        self.api_key = api_key or settings.BITNOB_API_KEY
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _handle(self, r: requests.Response) -> Dict[str, Any]:
        try:
            data = r.json()
        except Exception:
            r.raise_for_status()
            raise
        if not r.ok or not data.get("status", False):
            raise BitnobError(data.get("message") or f"Bitnob error {r.status_code}")
        return data

    # ---- Bitcoin (on-chain) ----
    def btc_generate_address(self, customer_email: str, label: str = "wallet", format_type: str = "bip21") -> Dict[str, Any]:
        # POST /addresses/generate
        r = self.session.post(self._url("/addresses/generate"), json={
            "label": label, "customerEmail": customer_email, "formatType": format_type
        })
        return self._handle(r)["data"]  # {address, label, addressType}
        # Docs: generate address (BTC) :contentReference[oaicite:0]{index=0}

    def btc_send(self, satoshis: int, address: str, customer_email: str, priority_level: str = "regular", description: str = "") -> Dict[str, Any]:
        # POST /wallets/send_bitcoin
        r = self.session.post(self._url("/wallets/send_bitcoin"), json={
            "satoshis": satoshis,
            "address": address,
            "customerEmail": customer_email,
            "priorityLevel": priority_level,
            "description": description,
        })
        return self._handle(r)["data"]  # Transaction object
        # Docs: send bitcoin :contentReference[oaicite:1]{index=1}

    # ---- Stablecoins (USDT/USDC) ----
    def sc_generate_address(self, chain: str, customer_email: Optional[str] = None, label: str = "wallet") -> Dict[str, Any]:
        # POST /addresses/:chain/generate  (chain: tron|bsc|polygon|ethereum)
        r = self.session.post(self._url(f"/addresses/{chain}/generate"), json={
            "customerEmail": customer_email or "",
            "label": label,
        })
        return self._handle(r)["data"]
        # Docs: stablecoin generate address + supported chains :contentReference[oaicite:2]{index=2}

    def sc_transfer(self, *, amount_cents: int, address: str, chain: str, asset_type: str, reference: str, customer_email: Optional[str] = None, description: str = "") -> Dict[str, Any]:
        # POST /wallets/transfer
        payload = {
            "amount": amount_cents,
            "address": address,
            "chain": chain,
            "assetType": asset_type,  # USDT|USDC
            "reference": reference,
            "description": description,
        }
        if customer_email:
            payload["customerEmail"] = customer_email
        r = self.session.post(self._url("/wallets/transfer"), json=payload)
        return self._handle(r)["data"]
        # Docs: stablecoin transfer :contentReference[oaicite:3]{index=3}

    # ---- Lists / balances ----
    def list_transactions(self, page: int = 1, take: int = 20, order: str = "DESC") -> List[BitnobTx]:
        r = self.session.get(self._url("/transactions"), params={"page": page, "take": take, "order": order})
        data = self._handle(r)["data"]["transactions"]
        return [BitnobTx(**{k: v for k, v in t.items() if k in BitnobTx.__annotations__}) for t in data]
        # Docs: list transactions :contentReference[oaicite:4]{index=4}

    def org_wallets(self) -> Dict[str, Any]:
        r = self.session.get(self._url("/wallets"))
        return self._handle(r)["data"]
        # Docs: get wallets (fiat/org) :contentReference[oaicite:5]{index=5}
