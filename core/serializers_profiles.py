# core/serializers_profiles.py
from rest_framework import serializers
from .models_profiles import UserProfile, KYCVerification

class UserProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserProfile
        fields = [
            "phone", "address", "pin", "daily_limit", "monthly_limit",
            "kyc_status", "kyc_provider", "kyc_level", "kyc_verified_at"
        ]
        read_only_fields = ["kyc_status", "kyc_provider", "kyc_level", "kyc_verified_at"]


class KYCVerificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = KYCVerification
        fields = "__all__"
        read_only_fields = ["id", "created_at", "updated_at"]
