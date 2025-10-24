# core/utils/otp.py
from __future__ import annotations

import random
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django.contrib.auth.hashers import make_password, check_password

from core.models_otp import OTP


def generate_otp_code() -> str:
    return f"{random.randint(0, 999999):06d}"


def create_otp(phone: str, purpose: str) -> str:
    code = generate_otp_code()
    ttl = int(getattr(settings, "OTP_TTL_MINUTES", 10))
    # Create without binding the result (fixes F841)
    OTP.objects.create(
        phone=phone,
        purpose=purpose,
        code_hash=make_password(code),
        expires_at=timezone.now() + timedelta(minutes=ttl),
        max_attempts=int(getattr(settings, "OTP_MAX_ATTEMPTS", 5)),
    )
    # send SMS (stub)
    try:
        from core.utils.notifications import send_sms_to_user
        send_sms_to_user(phone, f"Osvan verification code: {code}. It expires in {ttl} minutes.")
    except Exception:
        # Best-effort; don’t block OTP creation on SMS issues
        pass
    return code  # return only for testing/dev; avoid logging in prod


def verify_otp(phone: str, purpose: str, code: str) -> bool:
    otp = (
        OTP.objects.filter(phone=phone, purpose=purpose)
        .order_by("-created_at")
        .first()
    )
    if not otp:
        return False
    if otp.is_expired():
        return False
    if otp.attempts >= otp.max_attempts:
        return False

    # Count an attempt regardless of outcome
    otp.attempts += 1
    otp.save(update_fields=["attempts"])

    return check_password(str(code), otp.code_hash)
