# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false
from __future__ import annotations
from typing import Any, Dict, Optional

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

User = get_user_model()

# Resolve models at runtime to avoid circular/brittle imports
UserProfileModel = apps.get_model("core", "UserProfile")
KYCDocumentModel = apps.get_model("core", "KYCDocument")


class RegisterSerializer(serializers.ModelSerializer):
    """
    Creates a user + populates related UserProfile with extra KYC/contact fields.
    Enforces Nigeria rule: NIN and BVN required when country == 'Nigeria'.
    """
    phone = serializers.CharField()
    country = serializers.CharField(default="Nigeria")
    address = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField(required=False, allow_blank=True)
    state = serializers.CharField(required=False, allow_blank=True)
    occupation = serializers.CharField(required=False, allow_blank=True)
    income_source = serializers.CharField(required=False, allow_blank=True)
    nin = serializers.CharField(required=False, allow_blank=True)
    bvn = serializers.CharField(required=False, allow_blank=True)

    password = serializers.CharField(write_only=True)
    password2 = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "first_name",
            "last_name",
            "email",
            "password",
            "password2",
            "phone",
            "country",
            "address",
            "city",
            "state",
            "occupation",
            "income_source",
            "nin",
            "bvn",
        ]

    def validate(self, attrs: Dict[str, Any]) -> Dict[str, Any]:
        email = (attrs.get("email") or "").lower()
        attrs["email"] = email

        if attrs.get("password") != attrs.get("password2"):
            raise serializers.ValidationError({"password2": "Passwords do not match"})

        validate_password(attrs["password"])

        if User.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError({"email": "Email already in use"})

        if (attrs.get("country") or "").strip().lower() == "nigeria":
            if not attrs.get("nin") or not attrs.get("bvn"):
                raise serializers.ValidationError("NIN and BVN are required for Nigeria.")
        return attrs

    # Returning Any keeps static analyzers happy with custom user models
    def create(self, validated_data: Dict[str, Any]) -> Any:
        password = validated_data.pop("password")
        validated_data.pop("password2", None)

        # pull off profile-bound fields
        profile_keys = (
            "phone",
            "country",
            "address",
            "city",
            "state",
            "occupation",
            "income_source",
            "nin",
            "bvn",
        )
        profile_fields = {k: validated_data.pop(k, None) for k in profile_keys}

        email = (validated_data.get("email") or "").lower()

        # prefer the model’s manager (supports custom user models)
        if hasattr(User._default_manager, "create_user"):
            user = User._default_manager.create_user(email=email, username=email, **validated_data)  # type: ignore[attr-defined]
        else:
            user = User.objects.create(username=email, email=email, **validated_data)  # fallback
        user.set_password(password)
        user.save()

        # attach/update profile
        prof, _ = UserProfileModel.objects.get_or_create(user=user)
        for k, v in profile_fields.items():
            if v is not None:
                setattr(prof, k, v)
        prof.save()
        return user


class ProfileSerializer(serializers.ModelSerializer):
    """
    Edits the related UserProfile, and maps first_name/last_name onto User.
    """
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", required=False)
    last_name = serializers.CharField(source="user.last_name", required=False)

    class Meta:
        model = UserProfileModel
        fields = [
            "email",
            "first_name",
            "last_name",
            "phone",
            "country",
            "address",
            "city",
            "state",
            "occupation",
            "income_source",
            "nin",
            "bvn",
        ]

    def update(self, instance: Any, validated_data: Dict[str, Any]) -> Any:
        # update user names if provided
        user_data = validated_data.pop("user", {})
        if user_data:
            u = instance.user
            changed = False
            if "first_name" in user_data:
                u.first_name = user_data["first_name"]; changed = True
            if "last_name" in user_data:
                u.last_name = user_data["last_name"]; changed = True
            if changed:
                u.save(update_fields=["first_name", "last_name"])

        # update profile fields
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.save()
        return instance


class KYCUploadSerializer(serializers.ModelSerializer):
    """
    Uploads KYC artifacts. Fields should match your KYCDocument model.
    """
    class Meta:
        model = KYCDocumentModel
        fields = ["id", "id_document", "proof_document", "status", "created_at"]
        read_only_fields = ["status", "created_at"]


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.RegexField(regex=r"^\d{6}$", max_length=6)
    new_password = serializers.CharField()

    def validate_new_password(self, value: str) -> str:
        validate_password(value)
        return value
