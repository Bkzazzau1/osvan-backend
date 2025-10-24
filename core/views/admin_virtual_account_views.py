from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAdminUser
from django.shortcuts import get_object_or_404
from core.models import VirtualAccount
from core.serializers import VirtualAccountSerializer
import requests
from django.conf import settings
from typing import Any, cast  # ✅ for helper + optional casts

# --- Pylance-friendly helpers (no runtime behavior change)
def _get(obj: Any, attr: str, default=None):
    """Return obj.attr (call if callable) or default if missing."""
    try:
        val = getattr(obj, attr)
        return val() if callable(val) else val
    except Exception:
        return default

BRAILS_SECRET = settings.BRAILS_SECRET_KEY
BRAILS_BASE_URL = "https://api.brails.com/v1"

class AdminVirtualAccountList(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        accounts = VirtualAccount.objects.select_related('user').order_by("-created_at")
        serializer = VirtualAccountSerializer(accounts, many=True)
        total = accounts.count()
        return Response({
            "total_accounts": total,
            "accounts": serializer.data
        })


class AdminResyncVirtualAccount(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, user_id):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        user = get_object_or_404(User, id=user_id)

        # Check if already exists
        if VirtualAccount.objects.filter(user=user).exists():
            return Response({"message": "Virtual account already exists"}, status=400)

        # Create from Brails
        headers = {
            "Authorization": f"Bearer {BRAILS_SECRET}",
            "Content-Type": "application/json"
        }

        # If `user` is coming from a generic relation, this also helps the type checker:
        # user = cast(Any, user)

        name = (
            _get(user, "get_full_name")
            or _get(user, "full_name")
            or _get(user, "email")
            or _get(user, "username")
            or ""
        )
        uid = _get(user, "id")

        data = {
            "customer_name": name,
            "customer_reference": str(uid)
        }

        response = requests.post(f"{BRAILS_BASE_URL}/virtual-accounts", headers=headers, json=data)
        if response.status_code == 200:
            result = response.json()['data']
            va = VirtualAccount.objects.create(
                user=user,
                account_name=result['account_name'],
                account_number=result['account_number'],
                bank_name=result['bank_name'],
                reference=result['reference'],
                currency='NGN'
            )
            return Response(VirtualAccountSerializer(va).data)

        return Response({"error": "Failed to create virtual account"}, status=400)
