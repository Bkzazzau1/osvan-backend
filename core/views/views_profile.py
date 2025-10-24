# core/views/views_profile.py
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from django.apps import apps
from django.contrib.auth import get_user_model
from django.utils import timezone

from rest_framework import status, serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

User = get_user_model()

# ──────────────────────────────────────────────────────────────────────────────
# TYPE STUBS (no imports of non-existent modules → no Pylance "missing import")
# ──────────────────────────────────────────────────────────────────────────────
if TYPE_CHECKING:
    class _UserLimits: ...
    class _CloseAccountRequest: ...
else:
    _UserLimits = object  # type: ignore[assignment, misc]
    _CloseAccountRequest = object  # type: ignore[assignment, misc]

# ──────────────────────────────────────────────────────────────────────────────
# Dynamic model resolvers (no hard import paths)
# ──────────────────────────────────────────────────────────────────────────────
def _model(app_label: str, model_name: str):
    """Return model class or None if not found."""
    try:
        return apps.get_model(app_label, model_name)
    except Exception:
        return None

UserProfile = _model("core", "UserProfile")
UserLimits = _model("core", "UserLimits")
CloseAccountRequest = _model("core", "CloseAccountRequest")

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────
def _field_exists(model, name: str) -> bool:
    try:
        return name in {f.name for f in model._meta.get_fields()}
    except Exception:
        return False

def _pick(model, *candidates) -> Optional[str]:
    for c in candidates:
        if c and _field_exists(model, c):
            return c
    return None

def _get_or_create_profile(user):
    if not UserProfile:
        return None
    rel = getattr(user, "userprofile", None)
    if rel:
        return rel
    try:
        obj, _ = UserProfile.objects.get_or_create(user=user)
        return obj
    except Exception:
        fk = _pick(UserProfile, "user")
        return UserProfile.objects.create(**{fk: user}) if fk else None

def _get_or_create_limits(user):
    if not UserLimits:
        return None
    try:
        obj, _ = UserLimits.objects.get_or_create(user=user)
        return obj
    except Exception:
        fk = _pick(UserLimits, "user")
        return UserLimits.objects.create(**{fk: user}) if fk else None

# ──────────────────────────────────────────────────────────────────────────────
# Serializers (use project ones if present; else fallbacks)
# ──────────────────────────────────────────────────────────────────────────────
try:
    from core.serializers_profile import (  # type: ignore[import-not-found]
        UserProfileSerializer as _ProjectUserProfileSerializer,
        UserLimitsSerializer as _ProjectUserLimitsSerializer,
        CloseAccountRequestSerializer as _ProjectCloseAccountRequestSerializer,
    )
except Exception:
    _ProjectUserProfileSerializer = None
    _ProjectUserLimitsSerializer = None
    _ProjectCloseAccountRequestSerializer = None

class _FallbackUserProfileSerializer(serializers.Serializer):
    first_name = serializers.CharField(required=False, allow_blank=True)
    last_name = serializers.CharField(required=False, allow_blank=True)
    middle_name = serializers.CharField(required=False, allow_blank=True)
    phone = serializers.CharField(required=False, allow_blank=True)
    country = serializers.CharField(required=False, allow_blank=True)
    address = serializers.CharField(required=False, allow_blank=True)
    date_of_birth = serializers.DateField(required=False)

    def to_representation(self, instance):
        user = getattr(instance, "user", None)
        return {
            "first_name": getattr(user, "first_name", "") if user else "",
            "last_name": getattr(user, "last_name", "") if user else "",
            "middle_name": getattr(instance, "middle_name", ""),
            "phone": getattr(instance, "phone", ""),
            "country": getattr(instance, "country", ""),
            "address": getattr(instance, "address", ""),
            "date_of_birth": getattr(instance, "date_of_birth", None),
            "kyc_status": getattr(instance, "kyc_status", "pending"),
        }

    def update(self, instance, validated_data):
        user = getattr(instance, "user", None)
        if user:
            if "first_name" in validated_data:
                user.first_name = validated_data["first_name"]
            if "last_name" in validated_data:
                user.last_name = validated_data["last_name"]
            user.save(update_fields=["first_name", "last_name"])
        for f in ["middle_name", "phone", "country", "address", "date_of_birth"]:
            if f in validated_data and _field_exists(instance.__class__, f):
                setattr(instance, f, validated_data[f])
        instance.save()
        return instance

class _FallbackUserLimitsSerializer(serializers.Serializer):
    daily_limit = serializers.DecimalField(max_digits=18, decimal_places=2, required=False)
    monthly_limit = serializers.DecimalField(max_digits=18, decimal_places=2, required=False)
    pin_required_above = serializers.DecimalField(max_digits=18, decimal_places=2, required=False)

    def to_representation(self, instance):
        return {
            "daily_limit": str(getattr(instance, "daily_limit", "0")),
            "monthly_limit": str(getattr(instance, "monthly_limit", "0")),
            "pin_required_above": str(getattr(instance, "pin_required_above", "0")),
        }

    def update(self, instance, validated_data):
        for f in ["daily_limit", "monthly_limit", "pin_required_above"]:
            if f in validated_data and _field_exists(instance.__class__, f):
                setattr(instance, f, validated_data[f])
        instance.save()
        return instance

class _FallbackCloseAccountRequestSerializer(serializers.Serializer):
    reason = serializers.CharField()
    note = serializers.CharField(required=False, allow_blank=True)

    def create(self, validated_data):
        if not CloseAccountRequest:
            raise serializers.ValidationError("CloseAccountRequest model not available.")
        data = {
            _pick(CloseAccountRequest, "user"): self.context["request"].user,
            _pick(CloseAccountRequest, "reason", "message", "comment", "note"): validated_data.get("reason"),
            _pick(CloseAccountRequest, "note", "additional_note"): validated_data.get("note", ""),
        }
        data = {k: v for k, v in data.items() if k}
        status_field = _pick(CloseAccountRequest, "status", "state")
        if status_field:
            data[status_field] = "pending"
        ts_field = _pick(CloseAccountRequest, "created_at", "requested_at")
        if ts_field:
            data[ts_field] = timezone.now()
        return CloseAccountRequest.objects.create(**data)

UserProfileSerializer = _ProjectUserProfileSerializer or _FallbackUserProfileSerializer
UserLimitsSerializer = _ProjectUserLimitsSerializer or _FallbackUserLimitsSerializer
CloseAccountRequestSerializer = _ProjectCloseAccountRequestSerializer or _FallbackCloseAccountRequestSerializer

# ──────────────────────────────────────────────────────────────────────────────
# Views
# ──────────────────────────────────────────────────────────────────────────────
class ProfileMeView(APIView):
    """GET /api/v1/profile/me"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        profile = _get_or_create_profile(user)
        data = {
            "id": user.id,
            "email": getattr(user, "email", None),
            "first_name": getattr(user, "first_name", ""),
            "last_name": getattr(user, "last_name", ""),
            "phone": getattr(profile, "phone", None) if profile else None,
            "kyc_status": getattr(profile, "kyc_status", "pending") if profile else "pending",
            "country": getattr(profile, "country", None) if profile else None,
        }
        return Response(data, status=status.HTTP_200_OK)

class ProfileUpdateView(APIView):
    """PATCH /api/v1/profile/update"""
    permission_classes = [IsAuthenticated]

    def patch(self, request):
        user = request.user
        profile = _get_or_create_profile(user)
        if profile is None:
            return Response({"error": "Profile model not available."}, status=500)
        ser = UserProfileSerializer(instance=profile, data=request.data, partial=True, context={"request": request})
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_200_OK)

class LimitsView(APIView):
    """GET|PATCH /api/v1/profile/limits"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        limits = _get_or_create_limits(request.user)
        if limits is None:
            return Response({"error": "Limits model not available."}, status=500)
        return Response(UserLimitsSerializer(limits).data, status=status.HTTP_200_OK)

    def patch(self, request):
        limits = _get_or_create_limits(request.user)
        if limits is None:
            return Response({"error": "Limits model not available."}, status=500)
        ser = UserLimitsSerializer(instance=limits, data=request.data, partial=True, context={"request": request})
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_200_OK)

class CloseAccountRequestView(APIView):
    """POST /api/v1/profile/close-account-request  Body: {reason, note?}"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not CloseAccountRequest:
            return Response({"error": "CloseAccountRequest model not available."}, status=500)
        ser = CloseAccountRequestSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response({"status": "ok", "request_id": getattr(obj, "id", None)}, status=status.HTTP_201_CREATED)
