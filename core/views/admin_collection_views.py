from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from core.models import CollectionLog, Wallet, Transaction
from django.utils.timezone import now


@api_view(["POST"])
@permission_classes([IsAdminUser])
def approve_collection(request, reference):
    try:
        collection = CollectionLog.objects.get(reference=reference, status='on_hold')
        wallet = Wallet.objects.get(user=collection.user)

        # ✅ Credit wallet
        wallet.balance += collection.amount
        wallet.save()

        # ✅ Create transaction
        Transaction.objects.create(
            user=collection.user,
            wallet=wallet,
            amount=collection.amount,
            usd_amount=collection.usd_amount,
            type='credit',
            reference=collection.reference,
            description=f"Admin approved deposit via {collection.provider}",
            created_at=now()
        )

        # ✅ Update collection status
        collection.status = "success"
        collection.save()

        return Response({"status": "approved"}, status=200)

    except CollectionLog.DoesNotExist:
        return Response({"error": "Collection not found or not on hold"}, status=404)


@api_view(["POST"])
@permission_classes([IsAdminUser])
def reject_collection(request, reference):
    try:
        collection = CollectionLog.objects.get(reference=reference, status='on_hold')
        collection.status = "rejected"
        collection.save()

        return Response({"status": "rejected"}, status=200)

    except CollectionLog.DoesNotExist:
        return Response({"error": "Collection not found or not on hold"}, status=404)
