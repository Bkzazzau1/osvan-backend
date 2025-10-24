# core/serializers_admin.py

from rest_framework import serializers
from core.models_crypto import (
    Stablecoin,
    UserCryptoAddress,
    CryptoTransaction,
    CryptoWallet,
)


class AdminStablecoinSerializer(serializers.ModelSerializer):
    class Meta:
        model = Stablecoin
        fields = [
            "id",
            "ticker",
            "network",
            "is_active",
            "send_enabled",
            "receive_enabled",
            "min_amount",
            "max_amount",
            "daily_limit",
            "monthly_limit",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class AdminUserCryptoAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserCryptoAddress
        fields = [
            "id",
            "user",
            "address",
            "ticker",
            "network",
            "status",
            "is_blacklisted",
            "is_whitelisted",
            "risk_reason",
            "created_at",
        ]
        read_only_fields = ["id", "user", "address", "ticker", "network", "created_at"]


class AdminCryptoTransactionSerializer(serializers.ModelSerializer):
    tx_type = serializers.CharField(read_only=True)

    class Meta:
        model = CryptoTransaction
        fields = [
            "id",
            "user",
            "tx_type",
            "ticker",
            "network",
            "amount",
            "status",
            "tx_hash",
            "created_at",
            "review_status",
            "review_note",
        ]
        read_only_fields = fields


class AdminCryptoWalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = CryptoWallet
        fields = [
            "id",
            "user",
            "ticker",
            "network",
            "balance",
            "is_frozen",
            "address",
            "created_at",
        ]
        read_only_fields = fields
