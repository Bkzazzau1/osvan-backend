# core/services/brails_client.py
from __future__ import annotations

from decimal import Decimal
import json
import logging
from typing import Any, Dict, Optional, Union

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from django.conf import settings


logger = logging.getLogger(__name__)


class BrailsError(Exception):
    def __init__(self, message: str, *, status: Optional[int] = None, payload: Optional[dict] = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}

    def __str__(self):
        base = super().__str__()
        if self.status is not None:
            base += f" (status={self.status})"
        if self.payload:
            base += f" payload={self.payload}"
        return base


def _get_base_url() -> str:
    return getattr(settings, "BRAILS_BASE_URL", "https://sandboxapi.onbrails.com/api/v1").rstrip("/")


def _get(key: str, *, required: bool = True) -> str:
    val = getattr(settings, key, "") or ""
    val = str(val).strip()
    if required and not val:
        raise BrailsError(f"{key} missing in Django settings")
    return val


def _build_retry() -> Retry:
    return Retry(
        total=getattr(settings, "BRAILS_HTTP_TOTAL_RETRIES", 3),
        connect=getattr(settings, "BRAILS_HTTP_TOTAL_RETRIES", 3),
        read=getattr(settings, "BRAILS_HTTP_TOTAL_RETRIES", 3),
        backoff_factor=getattr(settings, "BRAILS_HTTP_BACKOFF_FACTOR", 0.4),
        status_forcelist=(408, 429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST", "PUT", "PATCH", "DELETE"]),
        raise_on_status=False,
    )


class BrailsClient:
    """
    Thin HTTP client for Brails with:
      - Base URL & auth headers
      - urllib3 Retry + backoff
      - Default timeouts (connect, read) from settings; per-call override
      - Optional Idempotency-Key header on mutating calls
    Sends:
      - Authorization: Bearer <BRAILS_SECRET_KEY>
      - X-Master-Key: <BRAILS_MASTER_KEY>
      - X-Public-Key: <BRAILS_PUBLIC_KEY> (optional)
    """

    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        # keep a simple int for backward-compat, but we set a tuple default internally
        timeout: Optional[Union[float, tuple[float, float]]] = None,
        default_headers: Optional[Dict[str, str]] = None,
    ):
        self.base_url = (base_url or _get_base_url()).rstrip("/")
        self.secret_key = _get("BRAILS_SECRET_KEY")
        self.master_key = _get("BRAILS_MASTER_KEY")
        self.public_key = getattr(settings, "BRAILS_PUBLIC_KEY", "").strip()

        # Default (connect, read) pulled from settings; fallback matches requests defaults-ish
        self.default_timeout: tuple[float, float] = (
            float(getattr(settings, "BRAILS_HTTP_CONNECT_TIMEOUT", 3.05)),
            float(getattr(settings, "BRAILS_HTTP_READ_TIMEOUT", 10.0)),
        )
        # Backward-compat: if caller passed a single-number timeout, use it for both connect/read
        if timeout is not None:
            if isinstance(timeout, (int, float)):
                self.default_timeout = (float(timeout), float(timeout))
            else:
                # assume a (connect, read) tuple
                self.default_timeout = (float(timeout[0]), float(timeout[1]))  # type: ignore[index]

        s = requests.Session()
        headers: Dict[str, str] = {
            "Authorization": f"Bearer {self.secret_key}",
            "X-Master-Key": self.master_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "osvan-backend/1.0 (+Django)",
        }
        if self.public_key:
            headers["X-Public-Key"] = self.public_key
        if default_headers:
            headers.update(default_headers)
        s.headers.update(headers)

        adapter = HTTPAdapter(max_retries=_build_retry())
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        self.s: requests.Session = s

    # --------------- internals --------------- #

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Dict[str, Any] | None = None,
        json_body: Dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        extra_headers: Optional[Dict[str, str]] = None,
        timeout: Optional[Union[float, tuple[float, float]]] = None,
    ) -> Dict[str, Any]:
        """
        Perform HTTP request and return parsed JSON dict.
        Raises BrailsError on HTTP or JSON errors.

        timeout: either a single float (applies to connect+read) or a (connect, read) tuple.
        """
        hdrs: Dict[str, str] = {}
        if idempotency_key:
            hdrs["Idempotency-Key"] = idempotency_key
        if extra_headers:
            hdrs.update(extra_headers)

        to: Union[float, tuple[float, float]]
        if timeout is None:
            to = self.default_timeout
        elif isinstance(timeout, (int, float)):
            to = float(timeout)
        else:
            to = (float(timeout[0]), float(timeout[1]))  # type: ignore[index]

        url = self._url(path)
        try:
            resp = self.s.request(
                method=method.upper(),
                url=url,
                params=params,
                json=json_body,
                headers=hdrs or None,
                timeout=to,
            )
        except requests.RequestException as e:
            logger.exception("brails.request.failed method=%s url=%s err=%s", method, url, e)
            raise BrailsError(f"Brails request failed: {e}") from e

        # Structured log (non-PII)
        try:
            logger.info("brails.http status=%s method=%s url=%s", resp.status_code, method.upper(), url)
        except Exception:
            pass

        if not (200 <= resp.status_code < 300):
            try:
                payload = resp.json()
            except Exception:
                payload = {"text": resp.text[:1000]}
            logger.warning(
                "brails.http.error status=%s method=%s url=%s payload=%s",
                resp.status_code, method.upper(), url, json.dumps(payload)[:500]
            )
            raise BrailsError("Brails returned error", status=resp.status_code, payload=payload)

        try:
            return resp.json()
        except Exception:
            raise BrailsError("Invalid JSON from Brails", status=resp.status_code, payload={"text": resp.text[:1000]})

    # --------------- Virtual Accounts (NGN) --------------- #

    def create_virtual_account(
        self,
        *,
        firstName: str,
        lastName: str,
        bvn: str,
        customerEmail: str,
        reference: str,
        bank: str,               # 'safehaven' | 'providus'
        phoneNumber: str,
        dateOfBirth: str | None = None,  # YYYY-MM-DD (required for PROVIDUS)
        idempotency_key: str | None = None,
    ) -> dict:
        bank_norm = bank.strip().lower()
        if bank_norm not in {"safehaven", "providus"}:
            raise BrailsError("bank must be 'safehaven' or 'providus'")

        body = {
            "firstName": firstName.strip(),
            "lastName": lastName.strip(),
            "bvn": bvn.strip(),
            "customerEmail": customerEmail.strip().lower(),
            "reference": reference.strip(),
            "bank": bank_norm,
            "phoneNumber": phoneNumber.strip(),
        }
        if bank_norm == "providus":
            if not dateOfBirth:
                raise BrailsError("dateOfBirth is required when bank is 'providus'")
            body["dateOfBirth"] = dateOfBirth

        return self._request("POST", "virtual-accounts", json_body=body, idempotency_key=idempotency_key or reference)

    def list_virtual_accounts(self) -> dict:
        return self._request("GET", "virtual-accounts")

    # --------------- Collections --------------- #

    def initialize_collection(
        self,
        *,
        country: str,       # 'NG' | 'KE' | 'UG' ...
        currency: str,      # 'NGN' | 'KES' | 'UGX' ...
        customerEmail: str,
        amount: float | int | str,
        reference: str,
        description: str,
        payload: Optional[Dict[str, Any]] = None,
        idempotency_key: str | None = None,
    ) -> dict:
        body = {
            "country": country,
            "currency": currency,
            "customerEmail": customerEmail,
            "amount": amount,
            "reference": reference,
            "description": description,
            "payload": payload or {},
        }
        return self._request(
            "POST",
            "wallets/collections/initialize",
            json_body=body,
            idempotency_key=idempotency_key or reference,
        )

    # --------------- Stablecoin (USDT/USDC) --------------- #
    # These are the methods used by CryptoProvider.

    def create_deposit_address(
        self,
        *,
        coin: str,                 # e.g., 'USDT' | 'USDC'
        chain: str,                # 'TRON' | 'BSC' | 'ETHEREUM' | ...
        customer_email: str,
        label: str,
        idempotency_key: str | None = None,
    ) -> dict:
        """
        Returns normalized dict: {address, tag, provider}
        """
        payload = {
            "coin": coin.upper(),
            "chain": chain.upper(),
            "customerEmail": customer_email,   # keep camelCase if Brails expects it
            "label": label,
        }
        data = self._request("POST", "stablecoin/address", json_body=payload, idempotency_key=idempotency_key or label)

        # Normalize shapes commonly returned
        address = (
            data.get("address")
            or (data.get("data") or {}).get("address")
            or ""
        )
        tag = data.get("tag") or (data.get("data") or {}).get("tag")
        return {
            "address": str(address),
            "tag": (str(tag) if tag is not None else None),
            "provider": "Brails",
        }

    def send_stablecoin(
        self,
        *,
        coin: str,                 # 'USDT' | 'USDC'
        chain: str,                # 'TRON' | ...
        to_address: str,
        amount: "Decimal",
        reference: str,
        customer_email: str,
        description: Optional[str] = None,
        idempotency_key: str | None = None,
    ) -> dict:
        """
        Returns normalized dict: {ref, status, tx_hash}
        """
        # Send amount as string to avoid float rounding issues.
        payload = {
            "coin": coin.upper(),
            "chain": chain.upper(),
            "to": to_address,
            "amount": str(amount),
            "reference": reference,
            "customerEmail": customer_email,
            "description": description or "",
        }
        data = self._request("POST", "stablecoin/send", json_body=payload, idempotency_key=idempotency_key or reference)

        ref = data.get("ref") or data.get("reference") or (data.get("data") or {}).get("ref")
        status = data.get("status") or (data.get("data") or {}).get("status") or "PENDING"
        tx_hash = data.get("tx_hash") or (data.get("data") or {}).get("tx_hash")

        return {"ref": str(ref) if ref else "", "status": str(status), "tx_hash": tx_hash}

    # --------------- Webhook signature helper --------------- #

    @staticmethod
    def verify_webhook_signature(
        *,
        provided_signature: str,
        body_bytes: bytes,
        secret: Optional[str] = None,
        algo: str = "sha256",
        header_prefix: str = "",
    ) -> bool:
        import hmac, hashlib
        if not provided_signature:
            return False
        shared = (secret or getattr(settings, "BRAILS_WEBHOOK_SECRET", "")).encode()
        if not shared:
            return False
        digestmod = getattr(hashlib, algo, None)
        if not digestmod:
            return False
        expected = hmac.new(shared, body_bytes, digestmod).hexdigest()
        if header_prefix and provided_signature.startswith(header_prefix):
            provided_signature = provided_signature[len(header_prefix):]
        try:
            return hmac.compare_digest(expected, provided_signature)
        except Exception:
            return False
