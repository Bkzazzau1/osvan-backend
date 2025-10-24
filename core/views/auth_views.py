# core/views/auth_views.py
from __future__ import annotations

from typing import Any, cast

from django.contrib.auth import authenticate, get_user_model
from django.db import transaction
from django.conf import settings

from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView as DRFTokenRefreshView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from core.serializers_auth import UserMiniSerializer
from core.utils.phone import normalize_phone
from core.utils.otp import create_otp, verify_otp

User = get_user_model()


# --- Pylance-friendly helpers (no runtime change) ---------------------------
def _user_mgr():
    U = get_user_model()
    # Return as Any so editor type-checkers don't flag Django manager dynamic methods
    return cast(Any, U.objects)


def _set_if_has(obj: Any, name: str, value: Any, *, save: bool = False):
    """Set attribute only if it exists; optionally save update_fields."""
    if hasattr(obj, name):
        setattr(obj, name, value)
        if save:
            try:
                obj.save(update_fields=[name])  # type: ignore[attr-defined]
            except Exception:
                obj.save()


def _get_if_has(obj: Any, name: str, default: Any = None) -> Any:
    return getattr(obj, name, default)
# ---------------------------------------------------------------------------


def _profile(user):
    from core.models import UserProfile
    prof, _ = UserProfile.objects.get_or_create(user=user)
    return prof


def _issue_tokens(user):
    refresh = RefreshToken.for_user(user)
    return str(refresh.access_token), str(refresh)


def _user_payload(user):
    prof = _profile(user)
    return {
        "user": UserMiniSerializer(user).data,
        "limits": {
            "daily": getattr(prof, "daily_limit", getattr(settings, "AUTH_DEFAULT_DAILY_LIMIT", 10000)),
            "monthly": getattr(prof, "monthly_limit", getattr(settings, "AUTH_DEFAULT_MONTHLY_LIMIT", 30000)),
        },
    }


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        data = request.data
        raw_phone = (data.get("phone") or "").strip()
        password = (data.get("password") or "").strip()
        first_name = (data.get("first_name") or data.get("full_name") or "").split(" ", 1)[0]
        last_name = ""
        if " " in (data.get("full_name") or ""):
            last_name = (data.get("full_name") or "").split(" ", 1)[1]

        try:
            phone = normalize_phone(raw_phone)
        except Exception:
            return Response({"code": "INVALID_PHONE", "message": "Phone number is invalid."}, status=400)

        if len(password) < 6:
            return Response({"code": "WEAK_PASSWORD", "message": "Password is too short."}, status=400)

        # unique on phone
        from core.models import UserProfile
        if UserProfile.objects.filter(phone=phone).exists():
            return Response({"code": "PHONE_TAKEN", "message": "Phone already in use."}, status=400)

        with transaction.atomic():
            # Use manager typed as Any to avoid Pylance complaints
            user = _user_mgr().create_user(
                username=phone,
                first_name=first_name,
                last_name=last_name,
                password=password,
            )
            prof = _profile(user)
            prof.phone = phone
            _set_if_has(prof, "is_phone_verified", False)
            _set_if_has(prof, "daily_limit", getattr(settings, "AUTH_DEFAULT_DAILY_LIMIT", 10000))
            _set_if_has(prof, "monthly_limit", getattr(settings, "AUTH_DEFAULT_MONTHLY_LIMIT", 30000))
            prof.save()

            # bootstrap wallets (best-effort)
            try:
                from core.models import Wallet
                Wallet.objects.get_or_create(user=user, currency_code="NGN")
            except Exception:
                pass

            create_otp(phone, "registration")

        return Response({"requires_verification": True}, status=201)


class RequestOTPView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        phone_raw = (request.data.get("phone") or "").strip()
        purpose = (request.data.get("purpose") or "registration").strip()
        try:
            phone = normalize_phone(phone_raw)
        except Exception:
            return Response({"code": "INVALID_PHONE", "message": "Phone number is invalid."}, status=400)
        create_otp(phone, purpose)
        return Response({"message": "OTP sent"}, status=200)


class VerifyOTPView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data
        try:
            phone = normalize_phone(body.get("phone") or "")
        except Exception:
            return Response({"code": "INVALID_PHONE", "message": "Phone number is invalid."}, status=400)

        purpose = (body.get("purpose") or "registration").strip()
        code = (body.get("otp") or "").strip()

        ok = verify_otp(phone, purpose, code)
        if not ok:
            return Response({"code": "OTP_INVALID", "message": "Invalid or expired code."}, status=400)

        # mark verified
        from core.models import UserProfile
        prof = UserProfile.objects.filter(phone=phone).select_related("user").first()
        if not prof:
            return Response({"code": "NOT_FOUND", "message": "Profile not found."}, status=404)
        _set_if_has(prof, "is_phone_verified", True, save=True)

        access, refresh = _issue_tokens(prof.user)
        payload = {"access": access, "refresh": refresh} | _user_payload(prof.user)
        return Response(payload, status=200)


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        phone_or_email = (request.data.get("phone_or_email") or "").strip()
        password = (request.data.get("password") or "").strip()

        # accept raw phone; try normalize
        normalized = phone_or_email
        try:
            normalized = normalize_phone(phone_or_email)
        except Exception:
            pass

        user_obj: Any = None
        # login by username (we used phone as username)
        try:
            user_obj = User.objects.get(username=normalized)
        except User.DoesNotExist:
            # fallback: email
            try:
                user_obj = User.objects.get(email__iexact=phone_or_email)
            except User.DoesNotExist:
                return Response({"code": "INVALID_CREDENTIALS", "message": "Invalid credentials."}, status=400)

        # authenticate requires a string username; use get_username() for safety
        username_value = cast(Any, user_obj).get_username() if hasattr(user_obj, "get_username") else cast(Any, user_obj).username
        user = authenticate(username=username_value, password=password)
        if not user:
            return Response({"code": "INVALID_CREDENTIALS", "message": "Invalid credentials."}, status=400)

        prof = _profile(user)
        if getattr(prof, "is_phone_verified", True) is False:
            return Response({"code": "VERIFICATION_REQUIRED", "message": "Verify phone to continue."}, status=403)

        access, refresh = _issue_tokens(user)
        payload = {"access": access, "refresh": refresh} | _user_payload(user)
        return Response(payload, status=200)


class TokenRefreshView(DRFTokenRefreshView):
    permission_classes = [AllowAny]


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        # Blacklist all user refresh tokens (mobile typical)
        for token in OutstandingToken.objects.filter(user=request.user):
            try:
                BlacklistedToken.objects.get_or_create(token=token)
            except Exception:
                pass
        return Response({"message": "Logged out"}, status=200)


class ResetPasswordRequestView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        try:
            phone = normalize_phone(request.data.get("phone") or "")
        except Exception:
            return Response({"code": "INVALID_PHONE", "message": "Phone number is invalid."}, status=400)
        create_otp(phone, "reset")
        return Response({"message": "OTP sent"}, status=200)


class ResetPasswordConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data
        try:
            phone = normalize_phone(body.get("phone") or "")
        except Exception:
            return Response({"code": "INVALID_PHONE", "message": "Phone number is invalid."}, status=400)
        otp = (body.get("otp") or "").strip()
        new_password = (body.get("new_password") or "").strip()
        if len(new_password) < 6:
            return Response({"code": "WEAK_PASSWORD", "message": "Password is too short."}, status=400)

        ok = verify_otp(phone, "reset", otp)
        if not ok:
            return Response({"code": "OTP_INVALID", "message": "Invalid or expired code."}, status=400)

        from core.models import UserProfile
        prof = UserProfile.objects.filter(phone=phone).select_related("user").first()
        if not prof:
            return Response({"code": "NOT_FOUND", "message": "Profile not found."}, status=404)

        prof.user.set_password(new_password)
        prof.user.save(update_fields=["password"])
        return Response({"message": "Password updated"}, status=200)


class SetPinView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        pin = (request.data.get("pin") or "").strip()
        if not (pin.isdigit() and len(pin) == 4):
            return Response({"code": "INVALID_PIN", "message": "PIN must be 4 digits."}, status=400)
        prof = _profile(request.user)
        if hasattr(prof, "pin"):
            prof.pin = pin
            prof.save(update_fields=["pin"])
        elif hasattr(prof, "pin_hash"):
            from django.contrib.auth.hashers import make_password
            _set_if_has(prof, "pin_hash", make_password(pin), save=True)
        else:
            return Response({"code": "NOT_SUPPORTED", "message": "PIN field not available."}, status=400)
        return Response({"message": "PIN set"}, status=200)


class ChangePinView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        old_pin = (request.data.get("old_pin") or "").strip()
        new_pin = (request.data.get("new_pin") or "").strip()
        if not (new_pin.isdigit() and len(new_pin) == 4):
            return Response({"code": "INVALID_PIN", "message": "PIN must be 4 digits."}, status=400)
        prof = _profile(request.user)
        # accept plain pin or hash
        from django.contrib.auth.hashers import check_password, make_password
        ok = False
        if hasattr(prof, "pin") and getattr(prof, "pin", ""):
            ok = (prof.pin == old_pin)  # type: ignore[attr-defined]
        elif hasattr(prof, "pin_hash") and _get_if_has(prof, "pin_hash", ""):
            ok = check_password(old_pin, _get_if_has(prof, "pin_hash", ""))
        if not ok:
            return Response({"code": "INVALID_PIN", "message": "Old PIN incorrect."}, status=400)
        if hasattr(prof, "pin"):
            prof.pin = new_pin  # type: ignore[attr-defined]
            prof.save(update_fields=["pin"])
        elif hasattr(prof, "pin_hash"):
            _set_if_has(prof, "pin_hash", make_password(new_pin), save=True)
        return Response({"message": "PIN changed"}, status=200)
