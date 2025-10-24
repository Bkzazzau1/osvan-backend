# core/views/funding_views.py
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status

from core.models import Transaction, Wallet
from core.services.brails_funding_service import (
    create_virtual_account,
    get_virtual_account_details,
    check_wallet_funding_status,
)


class CreateVirtualAccountView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            user = request.user
            result = create_virtual_account(user)
            return Response(result, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class VirtualAccountDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            user = request.user
            account = get_virtual_account_details(user)
            return Response(account, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class WalletFundingWebhookView(APIView):
    permission_classes = []  # No auth for webhook

    def post(self, request):
        try:
            data = request.data
            result = check_wallet_funding_status(data)
            return Response(result, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────
# Fund wallet via card (minimal body to match Flutter)
# Flutter calls: POST /api/v1/cards/fund-wallet/  body: {"amount": "<str or number>"}
# Optional: {"currency": "USD"} (defaults to USD)
# Optionally accepts legacy fields (card_number, expiry, cvv) but they are NOT required.
# ─────────────────────────────────────────────────────────────
class FundViaCardView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data or {}
        amount_raw = data.get("amount")
        currency = (data.get("currency") or "USD").upper().strip()

        # Accept legacy extras without requiring them
        card_number = (data.get("card_number") or "").strip()
        expiry = (data.get("expiry") or "").strip()
        cvv = (data.get("cvv") or "").strip()

        # Validate amount
        try:
            amount = Decimal(str(amount_raw))
            if amount <= 0:
                raise InvalidOperation
        except Exception:
            return Response({"error": "Invalid or zero amount."}, status=status.HTTP_400_BAD_REQUEST)

        # Load/create wallet in that currency
        try:
            wallet, _ = Wallet.objects.get_or_create(user=request.user, currency_code=currency)
        except Exception as e:
            return Response({"error": f"Wallet error: {e}"}, status=status.HTTP_400_BAD_REQUEST)

        # TODO: integrate real Brails card charge here (tokenized flow).
        # If provider succeeds, credit the wallet by `amount`.
        try:
            wallet.balance = (wallet.balance or Decimal("0")) + amount  # type: ignore[assignment]
            wallet.save(update_fields=["balance"])

            # Build a friendly description
            if card_number:
                safe_tail = card_number[-4:] if len(card_number) >= 4 else "****"
                desc = f"Funded via card ending {safe_tail}"
            else:
                desc = "Funded via card"

            # Log transaction
            Transaction.objects.create(
                wallet=wallet,
                tx_type="add",  # aligns with your Transaction.TRANSACTION_TYPES
                amount=amount,
                currency=currency,
                description=desc,
            )

            return Response(
                {
                    "message": "Wallet funded successfully.",
                    "currency": currency,
                    "amount": str(amount),
                    "wallet_new_balance": str(wallet.balance),
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────
# Dynamic fields per payout method (kept as-is with minor tidying)
# ─────────────────────────────────────────────────────────────
class AddMoneyDynamicFieldsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        country = (request.query_params.get("country") or "").strip().lower()
        if not country:
            return Response({"error": "Country parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        # Countries with mobile money
        mobile_money_countries = [
            "kenya", "ghana", "uganda", "tanzania", "zambia", "malawi", "senegal",
            "ivory coast", "cameroon", "guinea", "burkina faso", "mali", "togo", "benin", "niger republic",
        ]

        bank_transfer_fields = {
            "nigeria": ["account_number", "bank_code"],
            "united states": ["routing_number", "account_number"],
            "united kingdom": ["sort_code", "account_number"],
            "france": ["iban", "bic"],
            "china": ["cnaps_code", "account_number"],
            "uae": ["iban"],
            "italy": ["iban"],
            "spain": ["iban"],
            "dr congo": ["account_number"],
            "australia": ["bsb", "account_number"],
            "singapore": ["bank_code", "account_number"],
        }

        if country in [c.lower() for c in mobile_money_countries]:
            return Response({"method": "mobile_money", "fields": ["mobile_number", "full_name", "provider"]}, status=status.HTTP_200_OK)

        if country in bank_transfer_fields:
            return Response({"method": "bank_transfer", "fields": bank_transfer_fields[country]}, status=status.HTTP_200_OK)

        # default
        return Response({"method": "bank_transfer", "fields": ["account_number"]}, status=status.HTTP_200_OK)
