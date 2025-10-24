# core/serializers/profile.py
from __future__ import annotations

from typing import Optional

from django.apps import apps
from django.utils import timezone
from rest_framework import serializers


# ──────────────────────────────────────────────────────────────────────────────
# Dynamic model resolvers (no hard import paths; avoids circular imports)
# ──────────────────────────────────────────────────────────────────────────────
def _model(app_label: str, model_name: str):
    try:
        return apps.get_model(app_label, model_name)
    except Exception:
        return None

UserProfile = _model("core", "UserProfile")
UserLimits = _model("core", "UserLimits")
CloseAccountRequest = _model("core", "CloseAccountRequest")


# ──────────────────────────────────────────────────────────────────────────────
# Small helpers (schema-tolerant)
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


# ──────────────────────────────────────────────────────────────────────────────
# User Profile
# ──────────────────────────────────────────────────────────────────────────────
class UserProfileSerializer(serializers.Serializer):
    """
    Schema-tolerant serializer that works with common UserProfile fields.
    Use with: instance=<UserProfile obj>, data=..., partial=True
    """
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
        # Update User (names) if provided
        user = getattr(instance, "user", None)
        if user:
            changed = False
            if "first_name" in validated_data:
                user.first_name = validated_data["first_name"]; changed = True
            if "last_name" in validated_data:
                user.last_name = validated_data["last_name"]; changed = True
            if changed:
                user.save(update_fields=["first_name", "last_name"])

        # Update profile fields if they exist on the model
        for f in ["middle_name", "phone", "country", "address", "date_of_birth"]:
            if f in validated_data and _field_exists(instance.__class__, f):
                setattr(instance, f, validated_data[f])
        instance.save()
        return instance


# ──────────────────────────────────────────────────────────────────────────────
# User Limits
# ──────────────────────────────────────────────────────────────────────────────
class UserLimitsSerializer(serializers.Serializer):
    """
    Works with typical fields on a per-user limits model.
    """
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


# ──────────────────────────────────────────────────────────────────────────────
# Close Account Request
# ──────────────────────────────────────────────────────────────────────────────
class CloseAccountRequestSerializer(serializers.Serializer):
    reason = serializers.CharField()
    note = serializers.CharField(required=False, allow_blank=True)

    def create(self, validated_data):
        if not CloseAccountRequest:
            raise serializers.ValidationError("CloseAccountRequest model not available.")

        # Compose payload tolerant to field naming differences
        data = {
            _pick(CloseAccountRequest, "user"): self.context["request"].user,
            _pick(CloseAccountRequest, "reason", "message", "comment", "note"): validated_data.get("reason"),
            _pick(CloseAccountRequest, "note", "additional_note"): validated_data.get("note", ""),
        }
        data = {k: v for k, v in data.items() if k}

        # Optional status/timestamp fields
        status_field = _pick(CloseAccountRequest, "status", "state")
        if status_field:
            data[status_field] = "pending"
        ts_field = _pick(CloseAccountRequest, "created_at", "requested_at")
        if ts_field:
            data[ts_field] = timezone.now()

        return CloseAccountRequest.objects.create(**data)
