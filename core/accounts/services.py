from __future__ import annotations

import logging
from typing import Optional

from django.conf import settings
from django.core.mail import EmailMessage

logger = logging.getLogger(__name__)


def send_email(to_email: str, subject: str, body: str) -> None:
    """
    Send an email via Django's email backend.
    In DEBUG, if send fails, print to console instead of raising.
    """
    try:
        msg = EmailMessage(subject=subject, body=body, to=[to_email])
        msg.content_subtype = "plain"
        msg.send(fail_silently=False)
    except Exception as exc:
        if getattr(settings, "DEBUG", False):
            logger.warning("Email send failed (DEV fallback): %s", exc)
            print(
                "\n=== DEV EMAIL ===\nTO:", to_email,
                "\nSUBJECT:", subject,
                "\n\n", body, "\n=================\n"
            )
        else:
            raise


def send_sms(phone_e164: str, message: str) -> None:
    """
    Send SMS via Twilio if configured (TWILIO_* in settings/env).
    In DEBUG or when not configured, log to console and return.
    """
    sid = getattr(settings, "TWILIO_ACCOUNT_SID", None)
    tok = getattr(settings, "TWILIO_AUTH_TOKEN", None)
    frm = getattr(settings, "TWILIO_FROM", None)

    if not (sid and tok and frm):
        # Not configured → dev-friendly no-op
        logger.info("SMS (DEV) to %s: %s", phone_e164, message)
        return

    try:
        from twilio.rest import Client  # type: ignore
        client = Client(sid, tok)
        client.messages.create(to=phone_e164, from_=frm, body=str(message))
    except Exception as exc:
        if getattr(settings, "DEBUG", False):
            logger.warning("SMS send failed (DEV fallback): %s", exc)
            logger.info("SMS (DEV) to %s: %s", phone_e164, message)
        else:
            raise


def notify_reset_code(email: str, phone: Optional[str], code: str) -> None:
    """
    Send password-reset OTP via email and (optionally) SMS.
    """
    subject = "Your Osvan password reset code"
    body = f"Your verification code is: {code}\nThis code expires in 15 minutes."

    # Always email
    send_email(email, subject, body)

    # Optionally SMS (don't block flow on failure)
    if phone:
        try:
            send_sms(phone, f"Osvan reset code: {code}")
        except Exception as exc:
            logger.warning("SMS send failed: %s", exc)
