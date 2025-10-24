from __future__ import annotations

import json
from typing import Optional
from urllib.error import URLError, HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings

VERIFY_URL = "https://www.google.com/recaptcha/api/siteverify"


def verify(token: Optional[str], remoteip: Optional[str] = None) -> bool:
    """
    Verify Google reCAPTCHA token. Always returns a bool on all paths.

    Settings:
      RECAPTCHA_ENABLED: bool (default False)
      RECAPTCHA_SECRET: str (server secret)
      DEBUG: if True, verification is bypassed (returns True)
    """
    # Disabled or DEBUG → allow
    if not getattr(settings, "RECAPTCHA_ENABLED", False):
        return True
    if getattr(settings, "DEBUG", False):
        return True

    secret = getattr(settings, "RECAPTCHA_SECRET", "")
    if not token or not secret:
        return False

    data = {"secret": secret, "response": token}
    if remoteip:
        data["remoteip"] = remoteip

    try:
        payload = urlencode(data).encode("utf-8")
        req = Request(
            VERIFY_URL,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urlopen(req, timeout=5) as resp:
            raw = resp.read()
            # Google responds with JSON; parse and check "success"
            parsed = json.loads(raw.decode("utf-8"))
            return bool(parsed.get("success"))
    except (HTTPError, URLError, TimeoutError, ValueError, Exception):
        # Network/parse error → fail closed in production
        return False
