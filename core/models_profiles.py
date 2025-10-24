# core/models_profiles.py
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils.timezone import now

UserModel = get_user_model()

KYC_STATUS = (
    ("unverified", "Unverified"),
    ("pending", "Pending"),
    ("verified", "Verified"),
    ("rejected", "Rejected"),
    ("needs_more_info", "Needs More Info"),
)


def _user_label(u):
    """Prefer email → username → pk (avoids Pylance warnings about .user_id)."""
    return getattr(u, "email", None) or getattr(u, "username", None) or f"User#{getattr(u, 'pk', '?')}"


class UserProfile(models.Model):
    """
    Abstract base profile so it doesn't register a concrete model in app 'core'.
    The concrete profile used by the app lives in core.accounts.models.UserProfile.
    """
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="userprofile"
    )

    # Profile fields
    phone = models.CharField(max_length=32, blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    pin = models.CharField(max_length=6, blank=True, null=True)
    daily_limit = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    monthly_limit = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))

    # Single-source-of-truth KYC (mirrors Brails)
    kyc_status = models.CharField(max_length=32, choices=KYC_STATUS, default="unverified", db_index=True)
    kyc_provider = models.CharField(max_length=32, blank=True, null=True)     # e.g., "brails"
    kyc_reference = models.CharField(max_length=128, blank=True, null=True)   # Brails session/ref
    kyc_level = models.CharField(max_length=32, blank=True, null=True)        # e.g., "basic", "enhanced"
    kyc_verified_at = models.DateTimeField(blank=True, null=True)
    kyc_meta = models.JSONField(default=dict, blank=True, null=True)

    class Meta:
        abstract = True  # ← critical: prevents model registration & DB table

    def mark_verified(self, level=None, meta=None):
        self.kyc_status = "verified"
        if not self.kyc_provider:
            self.kyc_provider = "brails"
        self.kyc_verified_at = now()
        if level:
            self.kyc_level = level
        if meta:
            self.kyc_meta = meta
        self.save(
            update_fields=["kyc_status", "kyc_provider", "kyc_verified_at", "kyc_level", "kyc_meta"]
        )

    def __str__(self):
        return f"Profile<{_user_label(self.user)}>({self.kyc_status})"


# --- New Registers (Proxy over AUTH_USER_MODEL) ---
class NewRegister(UserModel):
    class Meta:
        proxy = True
        verbose_name = "New Register"
        verbose_name_plural = "New Registers"


class KYCVerification(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="kyc_checks"
    )
    provider = models.CharField(max_length=32, default="brails")
    reference = models.CharField(max_length=128, unique=True)
    status = models.CharField(max_length=32, choices=KYC_STATUS, default="pending", db_index=True)
    level = models.CharField(max_length=32, blank=True, null=True)
    reason = models.TextField(blank=True, null=True)
    raw_payload = models.JSONField(default=dict, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"KYC<{self.reference}> {self.status} for {_user_label(self.user)}"
