# core/serializers_auth.py
from __future__ import annotations

from datetime import timedelta
import random
from typing import Any, TYPE_CHECKING, cast

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone
from rest_framework import serializers

User = get_user_model()

# ──────────────────────────────────────────────────────────────────────────────
# ✅ Do NOT import core.models_auth / PasswordResetOTP directly.
#    Provide a type stub for Pylance and resolve the model at runtime.
# ──────────────────────────────────────────────────────────────────────────────
if TYPE_CHECKING:
    class _PasswordResetOTP: ...  # type: ignore[misc]
else:
    _PasswordResetOTP = object  # type: ignore[assignment, misc]

def _PasswordResetModel():
    """
    Runtime-safe resolver for PasswordResetOTP (in app 'core').
    Works regardless of which file defines it (models.py, models_auth.py, etc.).
    """
    return apps.get_model("core", "PasswordResetOTP")


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────
def _create_app_user(email: str, password: str, **extra: Any):
    manager = cast(Any, User._default_manager)
    return manager.create_user(email=email, password=password, **extra)  # type: ignore[attr-defined]

def _generate_otp(length: int = 6) -> str:
    start = 10 ** (length - 1)
    end = (10 ** length) - 1
    return f"{random.randint(start, end):0{length}d}"


# ──────────────────────────────────────────────────────────────────────────────
# Public serialisers
# ──────────────────────────────────────────────────────────────────────────────
class UserMiniSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    phone = serializers.SerializerMethodField()
    kyc_status = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "full_name", "phone", "kyc_status"]

    def get_full_name(self, obj):
        fn = getattr(obj, "get_full_name", None)
        if callable(fn):
            return fn()
        first = getattr(obj, "first_name", "") or ""
        last = getattr(obj, "last_name", "") or ""
        return f"{first} {last}".strip()

    def get_phone(self, obj):
        prof = getattr(obj, "userprofile", None)
        return getattr(prof, "phone", None) if prof else None

    def get_kyc_status(self, obj):
        prof = getattr(obj, "userprofile", None)
        return getattr(prof, "kyc_status", "pending") if prof else "pending"


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    surname = serializers.CharField(max_length=150)
    first_name = serializers.CharField(max_length=150)
    middle_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    date_of_birth = serializers.DateField()
    phone = serializers.CharField(max_length=50)
    country = serializers.CharField(max_length=100)
    password = serializers.CharField(write_only=True, min_length=6)
    address = serializers.CharField()

    def validate_email(self, v: str) -> str:
        v = v.lower()
        if User.objects.filter(email__iexact=v).exists():
            raise serializers.ValidationError("Email already in use.")
        return v

    def validate_password(self, v: str) -> str:
        validate_password(v)
        return v

    def create(self, validated: dict) -> User:
        user = _create_app_user(
            email=validated["email"],
            password=validated["password"],
            first_name=validated.get("first_name", ""),
            last_name=validated.get("surname", ""),
        )
        profile = getattr(user, "userprofile", None)
        if profile:
            profile.middle_name = validated.get("middle_name", "") or ""
            profile.phone = validated.get("phone", "")
            profile.country = validated.get("country", "")
            profile.address = validated.get("address", "")
            profile.date_of_birth = validated.get("date_of_birth")
            profile.save()
        return user


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def create(self, validated: dict) -> dict:
        email = validated["email"].lower()
        user_exists = User.objects.filter(email__iexact=email).exists()
        if not user_exists:
            # Neutral response (no user enumeration)
            return {"status": "ok", "created": False}

        OTPModel = _PasswordResetModel()
        if not OTPModel:
            raise serializers.ValidationError("Password reset is not available.")

        # Invalidate prior unused codes (best effort)
        try:
            OTPModel.objects.filter(email=email, is_used=False).update(is_used=True)
        except Exception:
            pass

        otp = _generate_otp(6)
        expires_at = timezone.now() + timedelta(minutes=15)
        rec = OTPModel.objects.create(
            email=email, code=otp, expires_at=expires_at, is_used=False, attempts=0
        )
        # NOTE: send email with 'otp' in the view layer/hook.
        return {"status": "ok", "created": True, "otp_id": getattr(rec, "id", None)}


class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.RegexField(regex=r"^\d{6}$", max_length=6)
    password = serializers.CharField(write_only=True, min_length=6)

    def validate_password(self, v: str) -> str:
        validate_password(v)
        return v

    def validate(self, attrs: dict) -> dict:
        email = attrs["email"].lower()
        code = attrs["otp"]
        OTPModel = _PasswordResetModel()
        if not OTPModel:
            raise serializers.ValidationError("Password reset is not available.")

        rec = OTPModel.objects.filter(email=email, code=code).order_by("-created_at").first()
        if not rec:
            raise serializers.ValidationError({"otp": "Invalid code."})

        # increment attempts (best effort)
        try:
            rec.attempts = (rec.attempts or 0) + 1  # type: ignore[attr-defined]
            rec.save(update_fields=["attempts"])
        except Exception:
            pass

        now = timezone.now()
        if getattr(rec, "is_used", False):
            raise serializers.ValidationError({"otp": "Code already used."})
        if getattr(rec, "expires_at", now) < now:
            raise serializers.ValidationError({"otp": "Code expired."})

        attrs["_otp_rec"] = rec
        return attrs

    def save(self, **kwargs) -> dict:
        email = self.validated_data["email"].lower()
        new_password = self.validated_data["password"]
        user = User.objects.filter(email__iexact=email).first()

        # Mark used no matter what (avoid enumeration)
        rec = self.validated_data.get("_otp_rec")
        try:
            setattr(rec, "is_used", True)
            rec.save(update_fields=["is_used"])
        except Exception:
            pass

        if not user:
            return {"status": "ok"}

        user.set_password(new_password)
        user.save(update_fields=["password"])
        return {"status": "ok"}


class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=6)

    def validate_new_password(self, v: str) -> str:
        validate_password(v)
        return v

    def validate(self, attrs: dict) -> dict:
        request = self.context.get("request")
        if not request or not request.user or not request.user.is_authenticated:
            raise serializers.ValidationError("Authentication required.")
        if not request.user.check_password(attrs["old_password"]):
            raise serializers.ValidationError({"old_password": "Incorrect password."})
        return attrs

    def save(self, **kwargs) -> dict:
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save(update_fields=["password"])
        return {"status": "ok"}
