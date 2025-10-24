# core/services/brails.py
import requests
from django.conf import settings

class BrailsError(Exception):
    pass

class BrailsClient:
    def __init__(self, base_url=None, secret_key=None, timeout=20):
        self.base_url = (base_url or settings.BRAILS_BASE_URL).rstrip("/")
        self.secret = secret_key or settings.BRAILS_SECRET_KEY
        self.session = requests.Session()
        self.timeout = timeout

    def _headers(self):
        return {
            "Authorization": f"Bearer {self.secret}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def create_virtual_account(self, *, customer_ref: str, currency: str = "NGN", meta: dict | None = None):
        """
        Call Brails Virtual Account create endpoint.
        Adjust the path/body keys to your provider’s exact spec if needed.
        """
        url = f"{self.base_url}/virtual-accounts/"
        payload = {
            "customer_reference": customer_ref,
            "currency": currency.upper(),
            "metadata": meta or {},
        }
        r = self.session.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
        if r.status_code >= 300:
            raise BrailsError(f"VA create failed: {r.status_code} {r.text}")
        return r.json()

