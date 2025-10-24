# core/accounts/models.py
from __future__ import annotations

from datetime import timedelta
import random
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

User = get_user_model()

# ──────────────────────────────────────────────────────────────────────────────
# User profile (simplified – keep your real fields if you already have them)
# ──────────────────────────────────────────────────────────────────────────────
class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="userprofile")
    middle_name = models.CharField(max_length=150, blank=True, default="")
    phone = models.CharField(max_length=50, blank=True, default="")
    country = models.CharField(max_length=100, blank=True, default="")
    address = models.TextField(blank=True, default="")
    date_of_birth = models.DateField(null=True, blank=True)
    kyc_status = models.CharField(max_length=50, default="pending")  # keep your enum/status if different

    def __str__(self) -> str:
        uid = getattr(self, "user_id", getattr(getattr(self, "user", None), "pk", None))
        return f"Profile<{uid}>"

# ──────────────────────────────────────────────────────────────────────────────
# KYC document (simplified – align with your real schema)
# ──────────────────────────────────────────────────────────────────────────────
class KYCDocument(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="kyc_documents")
    document_type = models.CharField(max_length=100)  # e.g., 'nin', 'bvn', 'passport'
    file = models.FileField(upload_to="kyc/")
    status = models.CharField(max_length=50, default="pending")  # e.g., pending/approved/rejected
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        uid = getattr(self, "user_id", getattr(getattr(self, "user", None), "pk", None))
        dtype = getattr(self, "document_type", None)
        status = getattr(self, "status", None)
        return f"KYC<{uid}:{dtype}:{status}>"

# ──────────────────────────────────────────────────────────────────────────────
# Password reset code (email OTP)
# ──────────────────────────────────────────────────────────────────────────────
class PasswordResetCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_reset_codes")
    code = models.CharField(max_length=8, db_index=True)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "code"]),
            models.Index(fields=["expires_at"]),
        ]
        ordering = ["-id"]

    def __str__(self) -> str:
        uid = getattr(self, "user_id", getattr(getattr(self, "user", None), "pk", None))
        code = getattr(self, "code", None)
        return f"PRC<{uid}:{code}>"

    @classmethod
    def _generate_code(cls, length: int = 6) -> str:
        lo = 10 ** (length - 1)
        hi = (10 ** length) - 1
        return f"{random.randint(lo, hi):0{length}d}"

    @classmethod
    def create_for(cls, user: User, *, ttl_minutes: int = 15) -> "PasswordResetCode":
        # Invalidate previous active codes (optional safety)
        try:
            cls.objects.filter(user=user, used=False, expires_at__gt=timezone.now()).update(used=True)
        except Exception:
            pass
        code = cls._generate_code(6)
        prc = cls.objects.create(
            user=user,
            code=code,
            expires_at=timezone.now() + timedelta(minutes=ttl_minutes),
            used=False,
        )
        return prc

    def is_valid(self) -> bool:
        return (not self.used) and (self.expires_at > timezone.now())
