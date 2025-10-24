from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from django.db import transaction

from core.models import Wallet, ConversionSettings, ConversionTransaction, CurrencyConversion
from core.serializers import CurrencyConversionSerializer


class CurrencyConversionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from_currency = request.data.get("from_currency")
        to_currency = request.data.get("to_currency")
        amount = float(request.data.get("amount", 0))

        if not from_currency or not to_currency or amount <= 0:
            return Response({"error": "Invalid input"}, status=400)

        # ✅ Fetch fee settings
        settings = ConversionSettings.objects.first()
        fee_percent = settings.fee_percentage if settings else 2.0

        # ✅ Mock rate (replace with live API if needed)
        rate = 1.2
        fee = amount * (fee_percent / 100)
        total_received = (amount - fee) * rate

        try:
            with transaction.atomic():
                # ✅ Deduct from source wallet
                from_wallet = Wallet.objects.get(user=request.user, currency_code=from_currency)
                if from_wallet.balance < amount:
                    return Response({"error": "Insufficient balance"}, status=400)
                from_wallet.balance -= amount
                from_wallet.save()

                # ✅ Credit to target wallet
                to_wallet, _ = Wallet.objects.get_or_create(user=request.user, currency_code=to_currency)
                to_wallet.balance += total_received
                to_wallet.save()

                # ✅ Save conversion record
                ConversionTransaction.objects.create(
                    user=request.user,
                    from_currency_code=from_currency,
                    to_currency_code=to_currency,
                    amount=amount,
                    rate=rate,
                    fee=round(fee, 2),
                    received=round(total_received, 2),
                )

        except Wallet.DoesNotExist:
            return Response({"error": "Wallet not found for selected currency"}, status=404)

        return Response({
            "from_currency": from_currency,
            "to_currency": to_currency,
            "amount": amount,
            "fee_percent": fee_percent,
            "fee": round(fee, 2),
            "you_receive": round(total_received, 2),
        }, status=200)


class ConvertCurrencyView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        data = request.data
        from_currency = data.get('from_currency')
        to_currency = data.get('to_currency')
        amount = float(data.get('amount', 0))

        if from_currency == to_currency:
            return Response({'error': 'Cannot convert the same currency'}, status=400)

        try:
            from_wallet = Wallet.objects.get(user=user, currency_code=from_currency)
        except Wallet.DoesNotExist:
            return Response({'error': f'No wallet for {from_currency}'}, status=404)

        if from_wallet.balance < amount:
            return Response({'error': 'Insufficient balance'}, status=400)

        # Dummy conversion rate logic (should use external API or internal rate table)
        rate = 1.2
        fee_percent = 0.02
        fee = amount * fee_percent
        received = (amount - fee) * rate

        # Deduct from from_wallet
        from_wallet.balance -= amount
        from_wallet.save()

        # Add to to_wallet
        to_wallet, _ = Wallet.objects.get_or_create(user=user, currency_code=to_currency)
        to_wallet.balance += received
        to_wallet.save()

        # Save transaction
        conv = CurrencyConversion.objects.create(
            user=user,
            from_currency_code=from_currency,
            to_currency_code=to_currency,
            amount=amount,
            rate=rate,
            fee=fee,
            received=received,
        )

        return Response(CurrencyConversionSerializer(conv).data, status=status.HTTP_200_OK)
