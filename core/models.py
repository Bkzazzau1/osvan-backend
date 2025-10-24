# core/models.py
# Keep non-crypto models here.
# ❌ Do NOT import or re-export crypto models from models_crypto.
# If any file needs crypto models, import from core.models_crypto directly.

from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models

# Import profiles (UserProfile with KYC + KYCVerification) from models_profiles.py
from .models_profiles import *  # noqa: F401, F403

User = get_user_model()


def _user_label(u):
    """Prefer email → username → primary key; avoids Pylance warnings about .user_id."""
    return getattr(u, "email", None) or getattr(u, "username", None) or f"User#{getattr(u, 'pk', '?')}"


class AuditLog(models.Model):
    ACTION_CHOICES = [
        ("COLLECTION_REVIEW", "Collection Review"),
        ("TRANSFER_REVIEW", "Transfer Review"),
        ("WALLET_HOLD", "Wallet Hold"),
        ("KYC_REVIEW", "KYC Review"),
        ("OTHER", "Other"),
    ]
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
        ("INFO_REQUESTED", "Info Requested"),
    ]

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=50, choices=ACTION_CHOICES, default="OTHER", db_index=True)
    reference = models.CharField(max_length=120, blank=True, null=True)
    risk_score = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING", db_index=True)
    notes = models.TextField(blank=True, null=True)
    meta = models.JSONField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"[{self.action}] {self.reference or ''} - {self.status}"


class Card(models.Model):
    CARD_TYPES = (
        ("virtual", "Virtual"),
        ("physical", "Physical"),
    )
    PROVIDERS = (
        ("visa", "Visa"),
        ("mastercard", "Mastercard"),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    type = models.CharField(max_length=10, choices=CARD_TYPES)
    provider = models.CharField(max_length=20, choices=PROVIDERS)
    # allow up to 19 digits for PAN length
    number = models.CharField(max_length=19)
    expiry = models.CharField(max_length=5)
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    frozen = models.BooleanField(default=False)
    frozen_by_admin = models.BooleanField(default=False)
    pin = models.CharField(max_length=4)
    created_at = models.DateTimeField(auto_now_add=True)

    # Provider integration / ops
    brails_card_id = models.CharField(max_length=100, blank=True, null=True)
    brails_user_id = models.CharField(max_length=100, blank=True, null=True)
    status = models.CharField(max_length=20, default="active")  # active, frozen, blocked
    card_product = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return f"{_user_label(self.user)} - {self.provider} {self.number}"

    def auto_freeze_if_low_balance(self, min_threshold=Decimal("1.00")):
        if self.balance < Decimal(min_threshold):
            self.frozen = True
            self.frozen_by_admin = False
            self.status = "frozen"
            self.save(update_fields=["frozen", "frozen_by_admin", "status"])

    def freeze_by_admin(self):
        self.frozen = True
        self.frozen_by_admin = True
        self.status = "frozen"
        self.save(update_fields=["frozen", "frozen_by_admin", "status"])

    def unfreeze(self):
        if not self.frozen_by_admin:
            self.frozen = False
            self.status = "active"
            self.save(update_fields=["frozen", "status"])
            return True
        return False


class TransferCharge(models.Model):
    country_code = models.CharField(max_length=5)
    method = models.CharField(max_length=50)
    flat_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    percentage_fee = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))  # 1.5 = 1.5%

    class Meta:
        unique_together = ("country_code", "method")

    def __str__(self):
        return f"{self.country_code} - {self.method}: {self.flat_fee} + {self.percentage_fee}%"


class WebhookLog(models.Model):
    provider = models.CharField(max_length=50, db_index=True)
    event_type = models.CharField(max_length=100, blank=True, null=True)
    reference = models.CharField(max_length=120, blank=True, null=True)
    signature = models.CharField(max_length=255, blank=True, null=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)

    headers = models.JSONField(blank=True, null=True)
    payload = models.JSONField()
    status = models.CharField(max_length=20, default="received", db_index=True)

    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(blank=True, null=True)
    error = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.provider} {self.event_type or ''} {self.reference or ''}".strip()


class CollectionLog(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    country = models.CharField(max_length=50)
    provider = models.CharField(max_length=50)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    reference = models.CharField(max_length=100, unique=True)
    phone = models.CharField(max_length=20)
    status = models.CharField(max_length=20, default="pending", db_index=True)

    usd_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    is_suspicious = models.BooleanField(default=False)
    suspicious_reason = models.CharField(max_length=255, null=True, blank=True)

    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{_user_label(self.user)} - {self.reference}"


class Wallet(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    currency_code = models.CharField(max_length=10)  # 'USD','NGN','KES', etc.
    balance = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        unique_together = ("user", "currency_code")

    def __str__(self):
        return f"{_user_label(self.user)} - {self.currency_code}: {self.balance}"


class VirtualAccount(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="virtual_accounts")
    account_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=20, unique=True)
    bank_name = models.CharField(max_length=255)
    provider = models.CharField(max_length=50, default="brails")
    currency = models.CharField(max_length=10, default="NGN")
    reference = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{_user_label(self.user)} - {self.account_number}"


# ❗ UserProfile now lives in models_profiles.py with KYC fields.
# Do NOT re-declare UserProfile here.


class Transaction(models.Model):
    TRANSACTION_TYPES = [
        ("add", "Add Money"),
        ("send", "Send Money"),
        ("receive", "Receive Money"),
        ("convert", "Currency Conversion"),
        ("bill", "Bill Payment"),
    ]

    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE)
    tx_type = models.CharField(max_length=10, choices=TRANSACTION_TYPES, db_index=True)
    amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=10)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{self.tx_type} {self.amount} {self.currency}"


class BillPayment(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    country = models.CharField(max_length=100)
    category = models.CharField(max_length=50)
    provider = models.CharField(max_length=50)
    details = models.CharField(max_length=100)  # phone, meter, etc.
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    reference = models.CharField(max_length=50, unique=True)
    status = models.CharField(max_length=20, default="completed", db_index=True)  # pending, failed, completed
    transaction = models.OneToOneField(
        "Transaction",
        on_delete=models.CASCADE,
        related_name="bill_detail",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{self.reference} - {self.provider} - {self.amount}"


class MoneyTransfer(models.Model):
    METHOD_CHOICES = [
        ("Bank Transfer", "Bank Transfer"),
        ("Mobile Money", "Mobile Money"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="transfers")
    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, null=True)
    country = models.CharField(max_length=100)
    method = models.CharField(max_length=20, choices=METHOD_CHOICES)
    amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=10)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # Bank Transfer fields
    account_name = models.CharField(max_length=100, blank=True)
    account_number = models.CharField(max_length=50, blank=True)
    bank_name = models.CharField(max_length=100, blank=True)

    # Mobile Money fields
    mobile_number = models.CharField(max_length=50, blank=True)
    full_name = models.CharField(max_length=100, blank=True)
    provider = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f"{_user_label(self.user)} - {self.amount} {self.currency} to {self.country} ({self.method})"


class ConversionSettings(models.Model):
    fee_percentage = models.FloatField(default=2.0)
    last_updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.fee_percentage}% fee"


class ConversionTransaction(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    from_currency = models.CharField(max_length=10)
    to_currency = models.CharField(max_length=10)
    amount = models.FloatField()
    rate = models.FloatField()
    fee = models.FloatField()
    received = models.FloatField()
    timestamp = models.DateTimeField(auto_now_add=True)


class CurrencyConversion(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    from_currency = models.CharField(max_length=10)
    to_currency = models.CharField(max_length=10)
    amount = models.FloatField()
    rate = models.FloatField()
    fee = models.FloatField()
    received = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)


class ExchangeRate(models.Model):
    from_currency = models.CharField(max_length=10)
    to_currency = models.CharField(max_length=10)
    rate = models.FloatField()
    last_updated = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("from_currency", "to_currency")

    def __str__(self):
        return f"{self.from_currency} → {self.to_currency}: {self.rate}"


# ─────────────────────────────────────────────────────────────
# Admin-editable toggles & settings
# ─────────────────────────────────────────────────────────────

class FeatureFlag(models.Model):
    key = models.CharField(max_length=100, unique=True, db_index=True)
    enabled = models.BooleanField(default=False)
    notes = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.key} = {self.enabled}"


class AppSetting(models.Model):
    """
    Arbitrary key/value settings you can tweak in admin. Good for strings, numbers, etc.
    Examples:
      - default_card_currency = "USD"
      - usd_card_only = "true"
      - min_close_balance_usd = "1.00"
    """
    key = models.CharField(max_length=100, unique=True, db_index=True)
    value = models.CharField(max_length=255)
    notes = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.key} = {self.value}"

# core/models.py (add near your other models)
from django.conf import settings
from django.db import models

class IdempotencyKey(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True, blank=True,  # allow anonymous/system-scope if needed
        related_name="idempotency_keys",
    )
    key = models.CharField(max_length=200, db_index=True)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=255)
    status_code = models.IntegerField()
    response_body = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "key")
        indexes = [models.Index(fields=["created_at"])]

    def __str__(self) -> str:
        who = getattr(self.user, "id", None)
        return f"{who or 'anon'}:{self.key[:8]}… {self.method} {self.path}"
