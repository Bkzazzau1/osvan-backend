# core/models_crypto.py
from decimal import Decimal
from django.conf import settings
from django.db import models


def _upper(s: str | None) -> str:
    return (s or "").upper()


class Stablecoin(models.Model):
    ticker = models.CharField(max_length=10, db_index=True)
    network = models.CharField(max_length=20, db_index=True)
    name = models.CharField(max_length=50, blank=True, default="")
    is_active = models.BooleanField(default=True)
    send_enabled = models.BooleanField(default=True)
    receive_enabled = models.BooleanField(default=True)
    min_amount = models.DecimalField(max_digits=24, decimal_places=8, default=Decimal("0"))
    max_amount = models.DecimalField(max_digits=24, decimal_places=8, default=Decimal("0"))
    daily_limit = models.DecimalField(max_digits=24, decimal_places=8, default=Decimal("0"))
    monthly_limit = models.DecimalField(max_digits=24, decimal_places=8, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        app_label = "core"
        unique_together = ("ticker", "network")
        indexes = [
            models.Index(fields=["ticker", "network"]),
            models.Index(fields=["is_active"]),
        ]
        verbose_name = "Stablecoin"
        verbose_name_plural = "Stablecoins"

    def save(self, *args, **kwargs):
        self.ticker = _upper(self.ticker)
        self.network = _upper(self.network)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.ticker} ({self.network})"


class CryptoWallet(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    ticker = models.CharField(max_length=10, db_index=True)
    network = models.CharField(max_length=20, db_index=True)
    balance = models.DecimalField(max_digits=24, decimal_places=8, default=Decimal("0"))
    address = models.CharField(max_length=200, blank=True, default="", db_index=True)
    is_frozen = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        app_label = "core"
        unique_together = ("user", "ticker", "network")
        indexes = [
            models.Index(fields=["user", "ticker", "network"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["is_frozen"]),
        ]
        verbose_name = "Crypto Wallet"
        verbose_name_plural = "Crypto Wallets"

    def save(self, *args, **kwargs):
        self.ticker = _upper(self.ticker)
        self.network = _upper(self.network)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user} - {self.ticker}/{self.network}"


class UserCryptoAddress(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    ticker = models.CharField(max_length=10, db_index=True)
    network = models.CharField(max_length=20, db_index=True)
    address = models.CharField(max_length=200, db_index=True)
    # tolerate workflows that set a string status
    status = models.CharField(max_length=20, blank=True, null=True)
    is_blacklisted = models.BooleanField(default=False, db_index=True)
    is_whitelisted = models.BooleanField(default=False, db_index=True)
    risk_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        app_label = "core"
        unique_together = ("user", "ticker", "network", "address")
        indexes = [
            models.Index(fields=["user", "ticker", "network"]),
            models.Index(fields=["is_blacklisted"]),
            models.Index(fields=["is_whitelisted"]),
            models.Index(fields=["created_at"]),
        ]
        verbose_name = "User Crypto Address"
        verbose_name_plural = "User Crypto Addresses"

    def save(self, *args, **kwargs):
        self.ticker = _upper(self.ticker)
        self.network = _upper(self.network)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user} - {self.ticker} ({self.network})"


class CryptoTransaction(models.Model):
    TX_TYPES = (
        ("send", "Send"),
        ("receive", "Receive"),
        ("admin_adjust", "Admin Adjust"),
        ("cashout", "Cashout"),
    )
    STATUSES = (
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("completed", "Completed"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
    )
    REVIEW_STATUS = (
        ("auto_clear", "Auto Clear"),
        ("flagged", "Flagged"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
    )

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    ticker = models.CharField(max_length=10, db_index=True)
    network = models.CharField(max_length=20, db_index=True)
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    tx_type = models.CharField(max_length=20, choices=TX_TYPES, default="send", db_index=True)
    status = models.CharField(max_length=20, choices=STATUSES, default="processing", db_index=True)
    to_address = models.CharField(max_length=200, blank=True, null=True, db_index=True)
    from_address = models.CharField(max_length=200, blank=True, null=True, db_index=True)
    tx_hash = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    reference = models.CharField(max_length=60, unique=True, blank=True, null=True)
    review_status = models.CharField(max_length=20, choices=REVIEW_STATUS, default="auto_clear", db_index=True)
    review_note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        app_label = "core"
        ordering = ("-id",)
        indexes = [
            models.Index(fields=["user", "ticker", "network"]),
            models.Index(fields=["status", "tx_type"]),
            models.Index(fields=["tx_hash"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["ticker", "network", "status"]),
        ]
        verbose_name = "Crypto Transaction"
        verbose_name_plural = "Crypto Transactions"

    def save(self, *args, **kwargs):
        self.ticker = _upper(self.ticker)
        self.network = _upper(self.network)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user} {self.tx_type} {self.amount} {self.ticker}"
