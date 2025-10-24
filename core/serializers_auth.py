from django.contrib.auth import get_user_model
from rest_framework import serializers

User = get_user_model()

class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    username = serializers.CharField(required=False, allow_blank=True)

    def create(self, validated_data):
        email = validated_data["email"]
        password = validated_data["password"]
        username = validated_data.get("username") or email.split("@")[0]
        user, created = User.objects.get_or_create(
            email=email,
            defaults={"username": username},
        )
        if created or not user.has_usable_password():
            user.set_password(password)
            user.save()
        return user

# ---- Added shim for auth views ----
from django.contrib.auth import get_user_model
from rest_framework import serializers

User = get_user_model()

class UserMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ("id", "email", "username", "first_name", "last_name")

# ---- Added shim for password reset request (email only) ----
from rest_framework import serializers

class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

# ---- Added shim for password reset confirm ----
from rest_framework import serializers

class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, min_length=6)

# ---- Added shim for password change ----
from rest_framework import serializers

class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=6)
