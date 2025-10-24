from decimal import Decimal
from rest_framework import serializers

from core.models import Wallet, Transaction


def _to_str_amount(value) -> str:
    """
    Render Decimal/number to string without scientific notation.
    """
    if value is None:
        return "0"
    if isinstance(value, Decimal):
        return format(value, "f")
    try:
        return format(Decimal(str(value)), "f")
    except Exception:
        return str(value)


# ---------------- Wallets ----------------

class WalletSerializer(serializers.ModelSerializer):
    # Normalize currency -> always expose as "currency" (string code)
    currency = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()

    class Meta:
        model = Wallet
        fields = ("id", "currency", "balance")

    def get_currency(self, obj):
        # Some code paths use currency, others currency_code — normalize
        code = getattr(obj, "currency", None) or getattr(obj, "currency_code", None)
        return str(code) if code is not None else ""

    def get_balance(self, obj):
        return _to_str_amount(getattr(obj, "balance", Decimal("0")))


# ---------------- Transactions ----------------

class TransactionSerializer(serializers.ModelSerializer):
    # Normalize names to FE contract
    type = serializers.SerializerMethodField()  # <-- fix: ensure field exists
    amount = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = ("id", "type", "amount", "currency", "created_at")

    def get_type(self, obj):
        # Model might use tx_type; normalize to "type"
        return getattr(obj, "tx_type", None) or getattr(obj, "type", None) or ""

    def get_amount(self, obj):
        return _to_str_amount(getattr(obj, "amount", Decimal("0")))

    def get_currency(self, obj):
        # Try multiple possible attrs to keep schema-tolerant
        code = getattr(obj, "currency", None) or getattr(obj, "currency_code", None)
        return str(code) if code is not None else ""


# ---------------- Virtual Account (VA) — UI-aligned payloads ----------------

class VAAccountPayload(serializers.Serializer):
    currency = serializers.CharField()
    account_name = serializers.CharField()
    account_number = serializers.CharField()
    bank_name = serializers.CharField()
    bank_code = serializers.CharField(allow_blank=True, required=False)
    provider_ref = serializers.CharField(allow_blank=True, required=False)
    status = serializers.CharField(allow_blank=True, required=False)
    created_at = serializers.DateTimeField()
    bank_logo_url = serializers.CharField(allow_blank=True, required=False)


class VAActions(serializers.Serializer):
    canCreate = serializers.BooleanField()
    ctaText = serializers.CharField()
    hint = serializers.CharField()


class VAGetResponse(serializers.Serializer):
    exists = serializers.BooleanField()
    account = VAAccountPayload(allow_null=True)
    actions = VAActions()
    requirements = serializers.ListField(child=serializers.CharField(), required=False)


class VAPostResponse(serializers.Serializer):
    created = serializers.BooleanField()
    reason = serializers.CharField(required=False)
    account = VAAccountPayload()
    actions = VAActions()

