from django.db import transaction
from django.db.models import Q
from rest_framework.views import APIView
from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from core.models import Card, AuditLog
from core.serializers import CardSerializer

def _log(actor, action: str, card: Card, note: str = ""):
    try:
        AuditLog.objects.create(
            user=getattr(actor, "pk", None) and actor or None,
            action=action,
            reference=str(card.pk),
            status="APPROVED",
            notes=note,
            meta={"model": "Card"},
        )
    except Exception:
        pass

class AdminCardListView(ListAPIView):
    permission_classes = [IsAdminUser]
    serializer_class = CardSerializer

    def get_queryset(self):
        qs = Card.objects.all().order_by("-pk")
        q = self.request.query_params.get("q")
        if q:
            filt = Q(user__email__icontains=q) | Q(user__username__icontains=q) | Q(number__icontains=q)
            filt |= Q(provider__icontains=q) | Q(status__icontains=q)
            qs = qs.filter(filt)
        return qs

class AdminFreezeCardView(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, card_id: int):
        try:
            card = Card.objects.get(pk=card_id)
        except Card.DoesNotExist:
            return Response({"error": "not_found"}, status=404)

        reason = str(request.data.get("reason", "") or "")
        card.frozen = True
        card.frozen_by_admin = True
        card.status = "frozen"
        card.save(update_fields=["frozen", "frozen_by_admin", "status"])
        _log(request.user, "card_freeze", card, reason)
        return Response({"ok": True, "pk": card.pk, "status": card.status})

class AdminUnfreezeCardView(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, card_id: int):
        try:
            card = Card.objects.get(pk=card_id)
        except Card.DoesNotExist:
            return Response({"error": "not_found"}, status=404)

        # Only unfreeze if admin froze it
        if card.frozen and card.frozen_by_admin:
            card.frozen = False
            card.frozen_by_admin = False
            card.status = "active"
            card.save(update_fields=["frozen", "frozen_by_admin", "status"])
            _log(request.user, "card_unfreeze", card, request.data.get("note", ""))
            return Response({"ok": True, "pk": card.pk, "status": card.status})

        return Response({"error": "cannot_unfreeze_non_admin_freeze"}, status=400)

class AdminAdjustCardBalanceView(APIView):
    permission_classes = [IsAdminUser]

    @transaction.atomic
    def patch(self, request, card_id: int):
        try:
            card = Card.objects.select_for_update().get(pk=card_id)
        except Card.DoesNotExist:
            return Response({"error": "not_found"}, status=404)

        try:
            delta = float(request.data.get("amount"))
        except Exception:
            return Response({"error": "invalid_amount"}, status=400)

        card.balance = (card.balance or 0) + delta
        card.save(update_fields=["balance"])
        _log(request.user, "card_balance_adjust", card, f"Δ={delta}")
        return Response({"ok": True, "pk": card.pk, "balance": str(card.balance)})

class AdminDeleteCardView(APIView):
    permission_classes = [IsAdminUser]

    def delete(self, request, card_id: int):
        try:
            card = Card.objects.get(pk=card_id)
        except Card.DoesNotExist:
            return Response({"error": "not_found"}, status=404)
        card.delete()
        _log(request.user, "card_delete", card, "")
        return Response({"ok": True})

class AdminAssignCardView(APIView):
    """
    Minimal placeholder — implement real provider assignment if needed.
    Body: { "user_id": 123, "provider": "visa", "type": "virtual" }
    """
    permission_classes = [IsAdminUser]

    def post(self, request):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        user_id = request.data.get("user_id")
        provider = request.data.get("provider", "visa")
        card_type = request.data.get("type", "virtual")

        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response({"error": "user_not_found"}, status=404)

        card = Card.objects.create(
            user=user,
            provider=provider,
            type=card_type,
            number="0000000000000000",
            expiry="12/30",
            balance=0,
            status="active",
            frozen=False,
            frozen_by_admin=False,
            pin="0000",
        )
        _log(request.user, "card_assign", card, "")
        return Response({"ok": True, "pk": card.pk})
