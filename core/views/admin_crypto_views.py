from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum, Q

from rest_framework.views import APIView
from rest_framework.generics import ListAPIView, RetrieveUpdateAPIView
from rest_framework.response import Response
from rest_framework.permissions import IsAdminUser

# ✅ Crypto models ONLY from models_crypto
from core.models_crypto import (
    Stablecoin,
    UserCryptoAddress,
    CryptoTransaction,
    CryptoWallet,
)

# Non-crypto models from core.models
from core.models import AuditLog
from core.serializers_admin import (
    AdminStablecoinSerializer,
    AdminUserCryptoAddressSerializer,
    AdminCryptoTransactionSerializer,
    AdminCryptoWalletSerializer,
)

User = get_user_model()

# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _model_has_field(Model, name: str) -> bool:
    try:
        return any(f.name == name for f in Model._meta.get_fields())
    except Exception:
        return False


def _tx_type_filter(qs, v: str):
    """Filter by tx_type/type (compat with old 'direction')."""
    if _model_has_field(CryptoTransaction, "tx_type"):
        return qs.filter(tx_type__iexact=v)
    if _model_has_field(CryptoTransaction, "type"):
        return qs.filter(type__iexact=v)
    return qs


def _user_filter(qs, user_id: Any):
    """Filter transactions by user across possible schemas."""
    if _model_has_field(CryptoTransaction, "user"):
        return qs.filter(user__id=user_id)
    if _model_has_field(CryptoTransaction, "sender"):
        return qs.filter(sender__id=user_id)
    return qs.filter(wallet__user__id=user_id)


def _values_ticker_field() -> str:
    if _model_has_field(CryptoTransaction, "ticker"):
        return "ticker"
    if _model_has_field(CryptoTransaction, "coin"):
        return "coin"
    return "ticker"  # safe default; runtime will raise if neither exists


def _wallet_has_field(name: str) -> bool:
    return _model_has_field(CryptoWallet, name)


def _set_addr_status(addr: UserCryptoAddress, status: str, reason: str = "") -> None:
    if _model_has_field(UserCryptoAddress, "status"):
        addr.status = status  # type: ignore[attr-defined]
    if _model_has_field(UserCryptoAddress, "is_blacklisted"):
        addr.is_blacklisted = (status == "blacklisted")  # type: ignore[attr-defined]
    if _model_has_field(UserCryptoAddress, "is_whitelisted"):
        addr.is_whitelisted = (status == "whitelisted")  # type: ignore[attr-defined]
    if _model_has_field(UserCryptoAddress, "risk_reason"):
        addr.risk_reason = reason  # type: ignore[attr-defined]
    addr.save()


def _obj_pk(obj: Any) -> str:
    """Return primary key as string without touching .id directly."""
    return str(getattr(obj, "pk", ""))


def log_admin_action(user: Any, action: str, obj_type: str, obj_id: Any, note: str = "") -> None:
    try:
        AuditLog.objects.create(
            actor=user,
            action=action,
            object_type=obj_type,
            object_id=str(obj_id),
            details=note or "",
        )
    except Exception:
        # Never block admin flows on logging failures
        pass


# ─────────────────────────────────────────────────────────────
# 1) Address list
# ─────────────────────────────────────────────────────────────
class AdminAddressList(ListAPIView):
    permission_classes = [IsAdminUser]
    serializer_class = AdminUserCryptoAddressSerializer

    def get_queryset(self):
        qs = UserCryptoAddress.objects.select_related("user").all().order_by("-pk")
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(
                Q(address__icontains=q)
                | Q(wallet_address__icontains=q)
                | Q(user__email__icontains=q)
                | Q(user__username__icontains=q)
            )
        return qs


# ─────────────────────────────────────────────────────────────
# 2) Assets list + partial update
# ─────────────────────────────────────────────────────────────
class AdminCryptoAssetList(ListAPIView):
    permission_classes = [IsAdminUser]
    serializer_class = AdminStablecoinSerializer

    def get_queryset(self):
        qs = Stablecoin.objects.all().order_by("ticker", "network")
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(ticker__icontains=q) | Q(network__icontains=q))
        return qs


class AdminCryptoAssetUpdate(RetrieveUpdateAPIView):
    permission_classes = [IsAdminUser]
    serializer_class = AdminStablecoinSerializer
    queryset = Stablecoin.objects.all()

    def perform_update(self, serializer):
        instance: Stablecoin = serializer.save()
        log_admin_action(
            self.request.user,
            "update_asset",
            "Stablecoin",
            _obj_pk(instance),
            "Admin updated asset settings",
        )


# ─────────────────────────────────────────────────────────────
# 3) Address actions (no duplicate class names)
# ─────────────────────────────────────────────────────────────
class AdminAddressWhitelist(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, pk):
        try:
            addr: UserCryptoAddress = UserCryptoAddress.objects.get(pk=pk)
        except UserCryptoAddress.DoesNotExist:
            return Response({"error": "Not found"}, status=404)
        _set_addr_status(addr, "whitelisted", "")
        log_admin_action(request.user, "whitelist_address", "UserCryptoAddress", _obj_pk(addr), "")
        return Response({"ok": True})


class AdminAddressBlacklist(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, pk):
        try:
            addr: UserCryptoAddress = UserCryptoAddress.objects.get(pk=pk)
        except UserCryptoAddress.DoesNotExist:
            return Response({"error": "Not found"}, status=404)

        reason = request.data.get("reason", "")
        _set_addr_status(addr, "blacklisted", reason)
        log_admin_action(request.user, "blacklist_address", "UserCryptoAddress", _obj_pk(addr), reason)
        return Response({"ok": True})


# ─────────────────────────────────────────────────────────────
# 4) Transactions list + review + status override
# ─────────────────────────────────────────────────────────────
class AdminCryptoTxList(ListAPIView):
    permission_classes = [IsAdminUser]
    serializer_class = AdminCryptoTransactionSerializer

    def get_queryset(self):
        qs = CryptoTransaction.objects.all().order_by("-pk")
        params = self.request.query_params

        if (v := params.get("ticker")):
            if _model_has_field(CryptoTransaction, "ticker"):
                qs = qs.filter(ticker__iexact=v)
            else:
                qs = qs.filter(coin__iexact=v)

        if (v := params.get("network")):
            qs = qs.filter(network__iexact=v)

        if (v := params.get("status")):
            qs = qs.filter(status__iexact=v)

        if (v := params.get("dir")):
            qs = _tx_type_filter(qs, v)  # 'send' | 'receive' | 'cashout' | 'admin_adjust'

        if (v := params.get("user")):
            qs = _user_filter(qs, v)

        return qs


class AdminCryptoTxReview(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, pk):
        try:
            tx: CryptoTransaction = CryptoTransaction.objects.get(pk=pk)
        except CryptoTransaction.DoesNotExist:
            return Response({"error": "Not found"}, status=404)

        status_map = {"approve": "approved", "reject": "rejected", "flag": "flagged"}
        action = request.data.get("action")
        note = request.data.get("note", "")
        if action not in status_map:
            return Response({"error": "action must be approve|reject|flag"}, status=400)

        save_fields = []
        if _model_has_field(CryptoTransaction, "review_status"):
            tx.review_status = status_map[action]  # type: ignore[attr-defined]
            save_fields.append("review_status")
        if _model_has_field(CryptoTransaction, "review_note"):
            tx.review_note = note  # type: ignore[attr-defined]
            save_fields.append("review_note")

        if save_fields:
            tx.save(update_fields=save_fields)
        else:
            tx.save()

        log_admin_action(request.user, f"tx_{action}", "CryptoTransaction", _obj_pk(tx), note)
        return Response({"ok": True})


class AdminCryptoTxStatusOverride(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, pk):
        """Override tx.status carefully (e.g., 'pending' -> 'completed')."""
        try:
            tx: CryptoTransaction = CryptoTransaction.objects.get(pk=pk)
        except CryptoTransaction.DoesNotExist:
            return Response({"error": "Not found"}, status=404)

        new_status = request.data.get("status")
        if new_status not in {"pending", "completed", "failed", "cancelled"}:
            return Response({"error": "invalid status"}, status=400)

        note = request.data.get("note", "")

        save_fields = []
        if _model_has_field(CryptoTransaction, "status"):
            tx.status = new_status  # type: ignore[attr-defined]
            save_fields.append("status")
        if _model_has_field(CryptoTransaction, "review_status") and new_status == "completed":
            tx.review_status = "approved"  # type: ignore[attr-defined]
            save_fields.append("review_status")
        if _model_has_field(CryptoTransaction, "review_note"):
            old = getattr(tx, "review_note", "") or ""
            tx.review_note = (old + f"\n[override] {note}" if note else old)  # type: ignore[attr-defined]
            save_fields.append("review_note")

        if save_fields:
            tx.save(update_fields=save_fields)
        else:
            tx.save()

        log_admin_action(request.user, "tx_status_override", "CryptoTransaction", _obj_pk(tx), note)
        return Response({"ok": True})


# ─────────────────────────────────────────────────────────────
# 5) User wallets: list + freeze/unfreeze + manual adjust
# ─────────────────────────────────────────────────────────────
class AdminUserWallets(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request, user_id):
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:  # type: ignore[attr-defined]
            return Response({"error": "User not found"}, status=404)

        order_by_fields = []
        if _wallet_has_field("ticker"):
            order_by_fields.append("ticker")
        elif _wallet_has_field("coin"):
            order_by_fields.append("coin")
        if _wallet_has_field("network"):
            order_by_fields.append("network")

        wallets = CryptoWallet.objects.filter(user=user).order_by(*(order_by_fields or ["pk"]))
        data = AdminCryptoWalletSerializer(wallets, many=True).data
        return Response({"items": data})


class AdminUserCryptoFreeze(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, user_id):
        freeze = bool(request.data.get("freeze", True))
        reason = request.data.get("reason", "")
        if _wallet_has_field("is_frozen"):
            count = CryptoWallet.objects.filter(user_id=user_id).update(is_frozen=freeze)
        else:
            count = 0
        log_admin_action(
            request.user,
            "freeze_user_crypto" if freeze else "unfreeze_user_crypto",
            "User",
            user_id,
            reason,
        )
        return Response({"ok": True, "updated": count})


class AdminUserCryptoAdjust(APIView):
    permission_classes = [IsAdminUser]

    def post(self, request, user_id):
        """
        Emergency credit/debit. Creates an admin_adjust CryptoTransaction.
        Body: { "ticker": "USDT", "network": "TRON", "amount": "10.0", "note": "reason" }
        """
        ticker = (request.data.get("ticker") or "").upper()
        network = (request.data.get("network") or "").upper()
        note = request.data.get("note", "")
        try:
            amt = Decimal(str(request.data.get("amount")))
        except (InvalidOperation, TypeError):
            return Response({"error": "invalid amount"}, status=400)
        if not ticker or not network or amt == 0:
            return Response({"error": "ticker, network, amount required"}, status=400)

        # Find wallet by ticker|coin
        wallet: Optional[CryptoWallet] = (
            CryptoWallet.objects.filter(user_id=user_id, ticker=ticker, network=network).first()
            or CryptoWallet.objects.filter(user_id=user_id, coin=ticker, network=network).first()
        )
        if not wallet:
            return Response({"error": "wallet not found"}, status=404)

        with transaction.atomic():
            # update balance
            if _wallet_has_field("balance"):
                wallet.balance = wallet.balance + amt  # type: ignore[attr-defined]
                wallet.save(update_fields=["balance"])

            # prepare tx fields compatibly
            tx_kwargs: dict[str, Any] = {
                "amount": abs(amt),
                "network": network,
                "status": "completed",
            }
            # link wallet/sender/user
            if _model_has_field(CryptoTransaction, "wallet"):
                tx_kwargs["wallet"] = wallet
            if _model_has_field(CryptoTransaction, "sender"):
                tx_kwargs["sender"] = wallet.user
            if _model_has_field(CryptoTransaction, "user"):
                tx_kwargs["user"] = wallet.user

            # tx type
            if _model_has_field(CryptoTransaction, "tx_type"):
                tx_kwargs["tx_type"] = "admin_adjust"
            elif _model_has_field(CryptoTransaction, "type"):
                tx_kwargs["type"] = "admin_adjust"

            # coin/ticker field
            if _model_has_field(CryptoTransaction, "ticker"):
                tx_kwargs["ticker"] = ticker
            elif _model_has_field(CryptoTransaction, "coin"):
                tx_kwargs["coin"] = ticker

            # review fields
            if _model_has_field(CryptoTransaction, "review_status"):
                tx_kwargs["review_status"] = "approved"
            if _model_has_field(CryptoTransaction, "review_note"):
                tx_kwargs["review_note"] = f"Admin adjust: {note}"

            tx: CryptoTransaction = CryptoTransaction.objects.create(**tx_kwargs)

        log_admin_action(request.user, "admin_adjust_balance", "CryptoWallet", _obj_pk(wallet), note)
        return Response({"ok": True, "tx_id": getattr(tx, "pk", None)})


# ─────────────────────────────────────────────────────────────
# 6) Daily summary
# ─────────────────────────────────────────────────────────────
class AdminCryptoSummary(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        day = request.query_params.get("date") or date.today().isoformat()

        qs = CryptoTransaction.objects.all()
        if _model_has_field(CryptoTransaction, "status"):
            qs = qs.filter(status="completed")

        # Filter by date only if the timestamp field exists
        if _model_has_field(CryptoTransaction, "created_at"):
            qs = qs.filter(created_at__date=day)
        elif _model_has_field(CryptoTransaction, "createdAt"):
            qs = qs.filter(createdAt__date=day)

        tfield = _values_ticker_field()

        def agg(kind: str):
            q = _tx_type_filter(qs, kind)
            return list(q.values(tfield, "network").annotate(total=Sum("amount")))

        data = {
            "date": day,
            "inflow": agg("receive"),
            "outflow_send": agg("send"),
            "outflow_cashout": agg("cashout"),
            "admin_adjust": agg("admin_adjust"),
        }
        return Response(data)
