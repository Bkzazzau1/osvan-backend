from decimal import Decimal, InvalidOperation

from django.db import transaction as dbtx
from django.db.models import F
from django.shortcuts import get_object_or_404

from rest_framework import generics, permissions, status
from rest_framework.response import Response
from core.services.brails import BrailsError
import requests
from django.conf import settings
from rest_framework.views import APIView
from decimal import Decimal, InvalidOperation

from django.db import transaction as dbtx
from django.db.models import F
from django.shortcuts import get_object_or_404

from rest_framework import generics, permissions, status
from rest_framework.response import Response
from core.services.brails import BrailsError
import requests
from django.conf import settings
from rest_framework.views import APIView

from core.models import Wallet, Transaction
from .serializers import WalletSerializer, TransactionSerializer
from core.api.pagination import StandardResultsSetPagination


class WalletListView(generics.ListAPIView):
    """
    GET /api/wallets/
    Returns current user's wallets with normalized fields.
    """
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WalletSerializer

    def get_queryset(self):
        user = self.request.user
        try:
            return Wallet.objects.filter(user=user).order_by("id")
        except Exception:
            return Wallet.objects.none()


class WalletCreateView(APIView):
    """
    POST /api/wallets/create/
    Body: { "currency": "NGN" }
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        currency = str(request.data.get("currency", "")).strip().upper()
        if not currency:
            return Response(
                {"detail": "currency is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        wallet = Wallet(user=request.user)
        # currency / currency_code compatibility
        if hasattr(wallet, "currency"):
            setattr(wallet, "currency", currency)
        elif hasattr(wallet, "currency_code"):
            setattr(wallet, "currency_code", currency)
        # default balance=0
        if hasattr(wallet, "balance") and wallet.balance is None:
            wallet.balance = Decimal("0")
        wallet.save()
        return Response(WalletSerializer(wallet).data, status=status.HTTP_201_CREATED)


class WalletAddMoneyView(APIView):
    """
    POST /api/wallets/<id>/add_money/
    Body: { "amount":"100.00", "currency":"NGN" }  # currency optional; for consistency only
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        wallet = get_object_or_404(Wallet, pk=pk, user=request.user)

        raw_amount = request.data.get("amount", "0")
        try:
            amount = Decimal(str(raw_amount))
        except (InvalidOperation, TypeError):
            return Response({"detail": "amount must be a decimal string"}, status=400)
        if amount <= 0:
            return Response({"detail": "amount must be > 0"}, status=400)

        req_ccy = str(request.data.get("currency", "")).upper().strip()
        wallet_ccy = getattr(wallet, "currency", None) or getattr(wallet, "currency_code", None)

        with dbtx.atomic():
            # Atomic increment
            Wallet.objects.filter(pk=wallet.pk).update(balance=F("balance") + amount)
            wallet.refresh_from_db()

            # Log transaction
            import uuid
            from django.utils import timezone

            txn = Transaction()

            # Ensure FK to Wallet is set even if field name isn't 'wallet'
            try:
                fk_name = None
                for f in Transaction._meta.get_fields():
                    if getattr(f, "is_relation", False) and getattr(f, "many_to_one", False) and getattr(f, "related_model", None) is Wallet:
                        fk_name = f.name
                        break
                if fk_name:
                    setattr(txn, fk_name, wallet)
            except Exception:
                pass

            # Required core fields (schema-safe)
            if hasattr(txn, "tx_type"):
                txn.tx_type = "CREDIT"
            elif hasattr(txn, "type"):
                txn.type = "CREDIT"
            if hasattr(txn, "amount"):
                txn.amount = amount
            if hasattr(txn, "currency"):
                txn.currency = wallet_ccy or req_ccy or ""

            # Common optional fields that may be required
            defaults = {
                "reference": f"TOPUP-{uuid.uuid4().hex[:12].upper()}",
                "description": "Wallet top-up",
                "narration": "Wallet top-up",
                "status": "SUCCESS",
                "channel": "MANUAL",
                "provider": "INTERNAL",
            }
            for field, value in defaults.items():
                if hasattr(txn, field):
                    setattr(txn, field, value)

            # Track user if model supports it
            if hasattr(txn, "user"):
                setattr(txn, "user", request.user)

            # ensure created_at if not auto_now_add
            if hasattr(txn, "created_at") and getattr(txn, "created_at") is None:
                try:
                    setattr(txn, "created_at", timezone.now())
                except Exception:
                    pass

            # Save defensively
            try:
                txn.save()
            except Exception:
                # Don't block the request if logging fails silently
                pass

        return Response(WalletSerializer(wallet).data, status=status.HTTP_200_OK)


class TransactionListView(generics.ListAPIView):
    """
    GET /api/transactions/
    Returns transactions for current user with DRF pagination.
    """
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = TransactionSerializer
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        user = self.request.user
        if True:
            # 1) Fetch wallet IDs for this user
            try:
                wallet_qs = Wallet.objects.filter(user=user).only('id')
            except Exception:
                wallet_qs = Wallet.objects.none()
            wallet_ids = list(wallet_qs.values_list('id', flat=True))
            if not wallet_ids:
                return Transaction.objects.none()

            # 2) Detect FK to Wallet on Transaction (default 'wallet')
            fk_name = 'wallet'
            try:
                if not any(getattr(f, 'name', '') == 'wallet' for f in Transaction._meta.get_fields()):
                    for f in Transaction._meta.get_fields():
                        if getattr(f, 'is_relation', False) and getattr(f, 'many_to_one', False) and getattr(f, 'related_model', None) is Wallet:
                            fk_name = f.name
                            break
            except Exception:
                fk_name = 'wallet'

            # 3) Build filter dict using <fk>_id__in
            filt = {f"{fk_name}_id__in": wallet_ids}
            qs = Transaction.objects.filter(**filt)

            # 4) Prefer created_at ordering if present, else by id
            order_fields = []
            try:
                if any(getattr(f, 'name', '') == 'created_at' for f in Transaction._meta.get_fields()):
                    order_fields.append('-created_at')
            except Exception:
                pass
            order_fields.append('-id')
            return qs.order_by(*order_fields)
        if False:  # was: except Exception:
            return Transaction.objects.none()

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


# --- Virtual Account (Nigeria) ------------------------------------------------
from django.db import transaction  # keep as-is for decorator compatibility
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework import status as drf_status

from django.contrib.auth import get_user_model
from core.models import Wallet, VirtualAccount
from core.services.brails import BrailsClient, BrailsError

User = get_user_model()

# Optional: bank code -> logo map (fallback provided)
BANK_LOGOS = {
    "101": "https://fintech.osvan.africa/static/banks/providus.png",
    "999": "https://fintech.osvan.africa/static/banks/default.png",
}


class VirtualAccountView(APIView):
    """
    GET  -> Return user's NGN virtual account if exists; else {exists:false,...}
    POST -> Idempotent create via Brails (NGN only).
    """
    permission_classes = [IsAuthenticated]

    def _get_ngn_wallet(self, user):
        return Wallet.objects.filter(user=user, currency_code__iexact="NGN").first()

    def _account_name(self, user: User):
        # Prefer full name; then first_name; then username; final fallback
        full = (getattr(user, "get_full_name", None) or (lambda: ""))()
        return (
            full
            or getattr(user, "first_name", "")
            or getattr(user, "username", "")
            or "Osvan User"
        ).strip()

    def _payload_from_va(self, va: VirtualAccount):
        bank_code = (getattr(va, "bank_code", "") or "999").strip()
        return {
            "currency": "NGN",
            "account_name": getattr(va, "account_name", None) or self._account_name(va.wallet.user),
            "account_number": getattr(va, "account_number", "") or "",
            "bank_name": getattr(va, "bank_name", "") or "",
            "bank_code": bank_code,
            "provider_ref": getattr(va, "provider_ref", "") or "",
            "status": getattr(va, "status", "") or "active",
            "created_at": getattr(va, "created_at", timezone.now()),
            "bank_logo_url": BANK_LOGOS.get(bank_code, BANK_LOGOS["999"]),
        }

    def get(self, request):
        wallet = self._get_ngn_wallet(request.user)
        if not wallet:
            return Response(
                {
                    "exists": False,
                    "account": None,
                    "actions": {
                        "canCreate": False,
                        "ctaText": "Create Nigerian Virtual Account",
                        "hint": "You need an NGN wallet first.",
                    },
                    "requirements": ["You must have an NGN wallet"],
                },
                status=drf_status.HTTP_200_OK,
            )

        va = VirtualAccount.objects.filter(user=wallet.user, currency__iexact=wallet.currency_code).order_by('-id').first()
        if not va:
            return Response(
                {
                    "exists": False,
                    "account": None,
                    "actions": {
                        "canCreate": True,
                        "ctaText": "Create Nigerian Virtual Account",
                        "hint": "A static NGN bank account will be created for your deposits.",
                    },
                    "requirements": [],
                },
                status=drf_status.HTTP_200_OK,
            )

        return Response(
            {
                "exists": True,
                "account": self._payload_from_va(va),
                "actions": {
                    "canCreate": False,
                    "ctaText": "Copy account",
                    "hint": "Transfer NGN to this account to top up your wallet.",
                },
            },
            status=drf_status.HTTP_200_OK,
        )

    @transaction.atomic
    def post(self, request):
        wallet = self._get_ngn_wallet(request.user)
        if not wallet:
            return Response({"detail": "No NGN wallet found."}, status=drf_status.HTTP_400_BAD_REQUEST)

        # Idempotency: if VA exists, return it
        existing = VirtualAccount.objects.filter(user=wallet.user, currency__iexact=wallet.currency_code).order_by('-id').first()
        if existing:
            return Response(
                {
                    "created": False,
                    "reason": "already_exists",
                    "account": self._payload_from_va(existing),
                    "actions": {
                        "canCreate": False,
                        "ctaText": "Copy account",
                        "hint": "Account already exists.",
                    },
                },
                status=drf_status.HTTP_200_OK,
            )

        customer_ref = f"user-{request.user.id}-wallet-{wallet.id}"
        meta = {"user_id": request.user.id, "wallet_id": wallet.id, "project": "Osvan"}

        if True:
            client = BrailsClient()
            # --- Provider config guard ---
            required = ["BRAILS_BASE_URL", "BRAILS_PUBLIC_KEY", "BRAILS_SECRET_KEY"]
            missing = [k for k in required if not getattr(settings, k, None)]
            if missing:
                return Response({
                    "error": {
                        "code": "VA_PROVIDER_MISCONFIG",
                        "message": "Virtual Account provider configuration is missing or blank.",
                        "missing": missing
                    }
                }, status=503)
            if True:
                # --- Provider config guard ---
                required = ["BRAILS_BASE_URL", "BRAILS_PUBLIC_KEY", "BRAILS_SECRET_KEY"]
                missing = [k for k in required if not getattr(settings, k, None)]
                if missing:
                    return Response({
                        "error": {
                            "code": "VA_PROVIDER_MISCONFIG",
                            "message": "Virtual Account provider configuration is missing or blank.",
                            "missing": missing
                        }
                    }, status=503)
                if True:
                    # provider config guard (ensure we fail fast with clear message)
                    required = ["BRAILS_BASE_URL", "BRAILS_PUBLIC_KEY", "BRAILS_SECRET_KEY"]
                    missing = [k for k in required if not getattr(settings, k, None)]
                    if missing:
                        return Response({"error": {"code": "VA_PROVIDER_MISCONFIG", "missing": missing}}, status=503)

                    if True:
                        data = client.create_virtual_account(
                customer_ref=customer_ref, currency="NGN", meta=meta
            )
                    if False:  # was: except BrailsError as e:
                        return Response({"error": {"code": "UPSTREAM_AUTH_FAILED", "message": str(e)}}, status=502)
                    if False:  # was: except requests.exceptions.RequestException as e:
                        return Response({"error": {"code": "UPSTREAM_UNREACHABLE", "message": str(e)}}, status=503)
        if True:
            pass
        if True:
            pass
        if False:  # was: except BrailsError as e:
            transaction.set_rollback(True)
            if False:  # was: except requests.exceptions.RequestException as e:
                if False:  # was: except requests.exceptions.RequestException as e:
                    return Response({
                        "error": {"code": "UPSTREAM_UNREACHABLE", "message": str(e)}
                    }, status=503)

                return Response({
                    "error": {"code": "UPSTREAM_UNREACHABLE", "message": str(e)}
                }, status=503)

            return Response({"detail": str(e)}, status=drf_status.HTTP_502_BAD_GATEWAY)

        # Schema-tolerant extraction from provider
        account_number = data.get("account_number") or data.get("accountNumber") or ""
        bank_name = (data.get("bank") or {}).get("name") or data.get("bank_name") or "Unknown Bank"
        bank_code = (data.get("bank") or {}).get("code") or data.get("bank_code") or ""
        provider_ref = data.get("id") or data.get("reference") or data.get("provider_ref") or ""
        status_txt = data.get("status") or "active"

        # Persist locally — keep minimal fields present in your model
        va = VirtualAccount.objects.create(
            wallet=wallet,
            account_number=account_number,
            bank_name=bank_name,
            bank_code=bank_code,
            provider_ref=provider_ref,
            status=status_txt,
            currency="NGN",
            # account_name write omitted for model-compat; computed in payload
        )

        return Response(
            {
                "created": True,
                "account": self._payload_from_va(va),
                "actions": {
                    "canCreate": False,
                    "ctaText": "Copy account",
                    "hint": "Send NGN to fund your wallet.",
                },
            },
            status=drf_status.HTTP_201_CREATED,
        )

