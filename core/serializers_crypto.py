# core/serializers_crypto.py
from rest_framework import serializers
from .models_crypto import CryptoTransaction, CryptoWallet, UserCryptoAddress  # fixed import

# ---------- OUT ----------
class CryptoBalanceOut(serializers.Serializer):
    ticker = serializers.CharField()
    network = serializers.CharField()
    balance = serializers.CharField()


class CryptoTxOut(serializers.Serializer):
    id = serializers.CharField()
    type = serializers.ChoiceField(choices=["send", "receive", "admin_adjust", "cashout"])
    ticker = serializers.CharField()
    network = serializers.CharField()
    amount = serializers.CharField()
    status = serializers.CharField()
    createdAt = serializers.DateTimeField()


class GenerateAddressOut(serializers.Serializer):
    ticker = serializers.CharField()
    network = serializers.CharField()
    address = serializers.CharField()
    tag_or_memo = serializers.CharField(required=False, allow_blank=True)


# ---------- IN (accept FE-friendly aliases) ----------
class GenerateAddressIn(serializers.Serializer):
    ticker = serializers.CharField(required=False, allow_blank=True)
    coin = serializers.CharField(required=False, allow_blank=True)
    network = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        data["ticker"] = (data.get("ticker") or data.get("coin") or "").upper()
        if not data["ticker"]:
            raise serializers.ValidationError({"ticker": "ticker (or coin) is required"})
        data["network"] = (data.get("network") or "").upper()
        return data


class CryptoSendIn(serializers.Serializer):
    ticker = serializers.CharField(required=False, allow_blank=True)
    coin = serializers.CharField(required=False, allow_blank=True)
    network = serializers.CharField()
    to_address = serializers.CharField(required=False, allow_blank=True)
    receiver_address = serializers.CharField(required=False, allow_blank=True)
    amount = serializers.CharField()
    memo = serializers.CharField(required=False, allow_blank=True)
    pin = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        data["ticker"] = (data.get("ticker") or data.get("coin") or "").upper()
        data["to_address"] = data.get("to_address") or data.get("receiver_address")
        if not data["ticker"]:
            raise serializers.ValidationError({"ticker": "ticker (or coin) is required"})
        if not data.get("network"):
            raise serializers.ValidationError({"network": "network is required"})
        if not data.get("to_address"):
            raise serializers.ValidationError({"to_address": "to_address is required"})
        if not data.get("amount"):
            raise serializers.ValidationError({"amount": "amount is required"})
        return data


class QuotePayoutIn(serializers.Serializer):
    ticker = serializers.CharField(required=False, allow_blank=True)
    coin = serializers.CharField(required=False, allow_blank=True)
    amount = serializers.CharField()
    fiat_currency = serializers.CharField()
    method = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        data["ticker"] = (data.get("ticker") or data.get("coin") or "").upper()
        if not data["ticker"]:
            raise serializers.ValidationError({"ticker": "ticker (or coin) is required"})
        return data


class ConvertIn(serializers.Serializer):
    from_ticker = serializers.CharField(required=False, allow_blank=True)
    from_coin = serializers.CharField(required=False, allow_blank=True)
    to_currency = serializers.CharField()
    amount = serializers.CharField()

    def validate(self, data):
        data["from_ticker"] = (data.get("from_ticker") or data.get("from_coin") or "").upper()
        if not data["from_ticker"]:
            raise serializers.ValidationError({"from_ticker": "from_ticker (or from_coin) is required"})
        return data


# ---------- MODEL SERIALIZERS ----------
class CryptoTransactionSerializer(serializers.ModelSerializer):
    # Normalize keys to Flutter expectations
    type = serializers.SerializerMethodField()
    createdAt = serializers.DateTimeField(source="created_at")

    class Meta:
        model = CryptoTransaction
        fields = [
            "id",
            "type",
            "ticker",
            "network",
            "amount",
            "status",
            "createdAt",
            "to_address",
            "from_address",
            "tx_hash",
            "reference",
            "review_status",
            "review_note",
        ]
        read_only_fields = fields

    def get_type(self, obj):
        return getattr(obj, "tx_type", "send")


class CryptoWalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = CryptoWallet
        fields = ["id", "ticker", "network", "balance", "address", "is_frozen", "created_at"]
        read_only_fields = fields


class UserCryptoAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserCryptoAddress
        fields = [
            "id",
            "ticker",
            "network",
            "address",
            "is_blacklisted",
            "is_whitelisted",
            "risk_reason",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]
