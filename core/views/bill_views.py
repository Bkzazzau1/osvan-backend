from decimal import Decimal, InvalidOperation
from django.utils.crypto import get_random_string
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from core.models import Wallet, Transaction, BillPayment
from core.serializers import BillPaymentSerializer


class BillPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        data = request.data

        country = data.get('country')
        category = data.get('category')  # e.g. Airtime, Electricity, TV, etc.
        provider = data.get('provider')
        details = data.get('details')    # e.g. phone number, meter number, etc.
        amount = data.get('amount')

        if not all([country, category, provider, details, amount]):
            return Response({"error": "All fields are required."}, status=400)

        try:
            amount = Decimal(amount)
            if amount <= 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            return Response({"error": "Invalid amount format"}, status=400)

        # ✅ Get NGN wallet
        wallet = Wallet.objects.filter(user=user, currency_code='NGN').first()
        if not wallet:
            return Response({"error": "NGN wallet not found."}, status=404)

        if wallet.balance < amount:
            return Response({"error": "Insufficient balance"}, status=400)

        # ✅ Deduct balance
        wallet.balance -= amount
        wallet.save()

        # ✅ Log transaction
        tx = Transaction.objects.create(
            wallet=wallet,
            tx_type='bill',
            amount=amount,
            currency='NGN',
            description=f"{provider} ({category})"
        )

        # ✅ Create bill record linked to transaction
        bill = BillPayment.objects.create(
            user=user,
            country=country,
            category=category,
            provider=provider,
            details=details,
            amount=amount,
            reference=get_random_string(12),
            transaction=tx,
        )

        return Response({
            "message": "Bill payment successful",
            "data": BillPaymentSerializer(bill).data
        }, status=200)
