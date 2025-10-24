# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false
from __future__ import annotations
from typing import Any, Dict

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.db import transaction
from rest_framework import generics, permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

# ✅ Import model CLASSES directly with absolute path (no module import anywhere)
from core.accounts.models import PasswordResetCode, UserProfile, KYCDocument
from core.accounts.serializers import (
    RegisterSerializer,
    ProfileSerializer,
    KYCUploadSerializer,
    ForgotPasswordSerializer,
    ResetPasswordSerializer,
)

# ---------- helpers ----------
def _send_reset_email(to_email: str, code: str) -> None:
    subject = "Your Osvan password reset code"
    body = f"Your verification code is: {code}\nThis code expires in 15 minutes."
    try:
        EmailMessage(subject=subject, body=body, to=[to_email]).send(fail_silently=False)
    except Exception:
        if getattr(settings, "DEBUG", False):
            print("\n=== DEV EMAIL ===\nTO:", to_email, "\nSUBJECT:", subject, "\n\n", body, "\n=================\n")
        else:
            raise

def _safe_user_dict(user: Any) -> Dict[str, Any]:
    return {
        "id": getattr(user, "pk", None),
        "email": getattr(user, "email", ""),
        "first_name": getattr(user, "first_name", ""),
        "last_name": getattr(user, "last_name", ""),
    }

# ---------- JWT (email login) ----------
class EmailTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        email = self.initial_data.get("email")
        if email and not self.initial_data.get("username"):
            attrs = {**attrs, "username": email}
        data = super().validate(attrs)
        data["user"] = _safe_user_dict(self.user)
        return data

class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]

class LoginView(TokenObtainPairView):
    serializer_class = EmailTokenObtainPairSerializer
    permission_classes = [permissions.AllowAny]

class RefreshView(TokenRefreshView):
    permission_classes = [permissions.AllowAny]

# ---------- Profile & Me ----------
class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = ProfileSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_object(self):
        obj, _ = UserProfile.objects.get_or_create(user=self.request.user)
        return obj

class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def get(self, request):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        last_kyc = KYCDocument.objects.filter(user=request.user).order_by("-created_at").first()
        return Response({
            "user": _safe_user_dict(request.user),
            "profile": ProfileSerializer(profile).data,
            "kyc_status": (getattr(last_kyc, "status", None) if last_kyc else None),
        })

# ---------- Logout (JWT blacklist) ----------
class LogoutView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        refresh = request.data.get("refresh")
        if not refresh:
            return Response({"detail": "Missing refresh token."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            RefreshToken(refresh).blacklist()
        except Exception:
            return Response({"detail": "Invalid refresh token."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Logged out."})

class LogoutAllView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def post(self, request):
        try:
            from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
        except Exception:
            return Response({"detail": "token_blacklist app not installed."}, status=status.HTTP_501_NOT_IMPLEMENTED)
        for t in OutstandingToken.objects.filter(user=request.user):
            try:
                RefreshToken(t.token).blacklist()
            except Exception:
                pass
        return Response({"detail": "Logged out from all devices."})

# ---------- KYC ----------
class KYCUploadView(generics.CreateAPIView):
    serializer_class = KYCUploadSerializer
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [permissions.IsAuthenticated]
    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

class KYCStatusView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    def get(self, request):
        last_kyc = KYCDocument.objects.filter(user=request.user).order_by("-created_at").first()
        if not last_kyc:
            return Response({"status": None, "id": None})
        return Response({
            "status": getattr(last_kyc, "status", None),
            "id": getattr(last_kyc, "pk", None),
            "created_at": getattr(last_kyc, "created_at", None),
        })

# ---------- Forgot / Reset (email OTP only) ----------
@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@transaction.atomic
def forgot_password(request):
    ser = ForgotPasswordSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    email = ser.validated_data["email"].lower()

    User = get_user_model()
    try:
        user = User.objects.get(email__iexact=email)
    except User.DoesNotExist:
        return Response({"detail": "If account exists, a code has been sent."})

    prc = PasswordResetCode.create_for(user)
    to_email = getattr(user, "email", None)
    if to_email:
        try:
            _send_reset_email(to_email=to_email, code=prc.code)
        except Exception:
            pass

    payload = {"detail": "If account exists, a code has been sent."}
    if getattr(settings, "DEBUG", False):
        payload["dev_code"] = prc.code
    return Response(payload)

@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@transaction.atomic
def reset_password(request):
    ser = ResetPasswordSerializer(data=request.data)
    ser.is_valid(raise_exception=True)

    email = ser.validated_data["email"].lower()
    code = ser.validated_data["code"]
    new_pw = ser.validated_data["new_password"]

    User = get_user_model()
    try:
        user = User.objects.get(email__iexact=email)
    except User.DoesNotExist:
        return Response({"detail": "Invalid reset attempt."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        prc = PasswordResetCode.objects.filter(user=user, code=code, used=False).latest("id")
    except PasswordResetCode.DoesNotExist:
        return Response({"detail": "Invalid or expired code."}, status=status.HTTP_400_BAD_REQUEST)

    if not prc.is_valid():
        return Response({"detail": "Invalid or expired code."}, status=status.HTTP_400_BAD_REQUEST)

    user.set_password(new_pw)
    user.save()
    prc.used = True
    prc.save(update_fields=["used"])

    return Response({"detail": "Password updated."})
