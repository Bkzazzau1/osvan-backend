# core/serializers.py

from rest_framework import serializers

# ─────────────────────────────────────────────────────────────
# Re-export crypto serializers so old imports keep working:
#   from core.serializers import CryptoTransactionSerializer, ...
# We reference them in _REEXPORTS to silence unused warnings.
# ─────────────────────────────────────────────────────────────
from .serializers_crypto import (
    CryptoTransactionSerializer,
    CryptoWalletSerializer,
    UserCryptoAddressSerializer,
    CryptoBalanceOut,
    CryptoTxOut,
    GenerateAddressOut,
    GenerateAddressIn,
    CryptoSendIn,
    QuotePayoutIn,
    ConvertIn,
)

# ─────────────────────────────────────────────────────────────
# Profiles (KYC) — re-export profile serializers
# ─────────────────────────────────────────────────────────────
from .serializers_profiles import (
    UserProfileSerializer,
    KYCVerificationSerializer,
)

from .models import (
    Card,
    CurrencyConversion,
    Wallet,
    Transaction,
    MoneyTransfer,
    BillPayment,
    VirtualAccount,
    AuditLog,
    WebhookLog,
)

# Mark re-exports as "used" so linters don't flag them.
_REEXPORTS = (
    CryptoTransactionSerializer,
    CryptoWalletSerializer,
    UserCryptoAddressSerializer,
    CryptoBalanceOut,
    CryptoTxOut,
    GenerateAddressOut,
    GenerateAddressIn,
    CryptoSendIn,
    QuotePayoutIn,
    ConvertIn,
    UserProfileSerializer,
    KYCVerificationSerializer,
)

# Optionally make exports explicit (nice for IDEs)
__all__ = [
    # Re-exports
    "CryptoTransactionSerializer",
    "CryptoWalletSerializer",
    "UserCryptoAddressSerializer",
    "CryptoBalanceOut",
    "CryptoTxOut",
    "GenerateAddressOut",
    "GenerateAddressIn",
    "CryptoSendIn",
    "QuotePayoutIn",
    "ConvertIn",
    "UserProfileSerializer",
    "KYCVerificationSerializer",
    # Local
    "VirtualAccountSerializer",
    "BillPaymentSerializer",
    "CardSerializer",
    "CurrencyConversionSerializer",
    "WalletSerializer",
    "TransactionSerializer",
    "MoneyTransferSerializer",
    "AuditLogSerializer",
    "WebhookLogSerializer",
]


# ─────────────────────────────────────────────────────────────
# Virtual Account
# ─────────────────────────────────────────────────────────────
class VirtualAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = VirtualAccount
        fields = "__all__"


# ─────────────────────────────────────────────────────────────
# Bill Payment
# ─────────────────────────────────────────────────────────────
class BillPaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = BillPayment
        fields = "__all__"
        read_only_fields = ["id", "user", "status", "created_at"]


# ─────────────────────────────────────────────────────────────
# Card
# ─────────────────────────────────────────────────────────────
class CardSerializer(serializers.ModelSerializer):
    masked_number = serializers.SerializerMethodField()

    class Meta:
        model = Card
        fields = [
            "id",
            "user",
            "type",
            "provider",
            "balance",
            "masked_number",
            "expiry",
            "pin",
            "frozen",
            "frozen_by_admin",
            "status",
            "created_at",
        ]
        # Read-only server-driven fields
        read_only_fields = [
            "id",
            "user",
            "created_at",
            "type",
            "masked_number",
            "frozen_by_admin",
            "status",
        ]
        # Never expose raw PIN value on GET responses
        extra_kwargs = {
            "pin": {"write_only": True},
        }

    def get_masked_number(self, obj):
        try:
            if getattr(obj, "number", None) and len(obj.number) >= 4:
                return f"**** **** **** {obj.number[-4:]}"
        except Exception:
            pass
        return "****"

    def create(self, validated_data):
        # enforce virtual for now
        validated_data["type"] = "virtual"
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["type"] = "virtual"
        return super().update(instance, validated_data)


# ─────────────────────────────────────────────────────────────
# Currency Conversion
# ─────────────────────────────────────────────────────────────
class CurrencyConversionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CurrencyConversion
        fields = "__all__"
        read_only_fields = ["user", "rate", "fee", "received", "created_at"]


# ─────────────────────────────────────────────────────────────
# Wallet
# ─────────────────────────────────────────────────────────────
class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ["id", "currency_code", "balance"]


# ─────────────────────────────────────────────────────────────
# Transaction (fiat)
# ─────────────────────────────────────────────────────────────
class TransactionSerializer(serializers.ModelSerializer):
    date = serializers.SerializerMethodField()
    time = serializers.SerializerMethodField()
    type = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = [
            "id",
            "type",
            "amount",
            "currency",
            "description",
            "date",
            "time",
            "status",
        ]

    def get_date(self, obj):
        return obj.created_at.strftime("%Y-%m-%d")

    def get_time(self, obj):
        return obj.created_at.strftime("%I:%M %p")

    def get_type(self, obj):
        try:
            display = obj.get_tx_type_display()
            if display:
                return display
        except Exception:
            pass
        return getattr(obj, "tx_type", "transfer")

    def get_status(self, obj):
        # If it's a send, try to mirror MoneyTransfer.status; else mark successful.
        if getattr(obj, "tx_type", "") == "send":
            transfer = MoneyTransfer.objects.filter(
                wallet=obj.wallet,
                amount=obj.amount,
                created_at=obj.created_at,
            ).first()
            return transfer.status if transfer else "Pending"
        return "Successful"


# ─────────────────────────────────────────────────────────────
# Money Transfer
# ─────────────────────────────────────────────────────────────
class MoneyTransferSerializer(serializers.ModelSerializer):
    class Meta:
        model = MoneyTransfer
        fields = "__all__"
        read_only_fields = ["user", "wallet", "status", "created_at"]


# ─────────────────────────────────────────────────────────────
# Audit & Webhook Logs
# ─────────────────────────────────────────────────────────────
class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = "__all__"
        read_only_fields = ["id", "created_at"]


class WebhookLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = WebhookLog
        fields = "__all__"
        read_only_fields = ["id", "received_at", "processed_at"]
