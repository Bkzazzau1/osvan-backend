# core/views/card_views.py
from __future__ import annotations

from typing import Any, Dict, List, Optional
from decimal import Decimal
from io import BytesIO
from datetime import datetime

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.apps import apps

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework import status

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from core.services.brails_card_service import (
    list_cards,
    request_card,
    get_card_pin,
    freeze_card,
    unfreeze_card,
    delete_card,
)

# Prefer explicit imports; fall back to apps.get_model so Pylance stops complaining
try:
    from core.models import Card, Wallet, Transaction, ConversionSettings  # type: ignore
except Exception:
    Card = apps.get_model("core", "Card")  # type: ignore
    Wallet = apps.get_model("core", "Wallet")  # type: ignore
    Transaction = apps.get_model("core", "Transaction")  # type: ignore
    ConversionSettings = apps.get_model("core", "ConversionSettings")  # type: ignore

# ✅ Idempotency decorator
from core.utils.idempotency import idempotent


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _has_field(Model, field: str) -> bool:
    try:
        return any(getattr(f, "name", None) == field for f in Model._meta.get_fields())  # type: ignore[attr-defined]
    except Exception:
        return False


def _get(obj, name: str, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _set_if_has_field(obj, field: str, value) -> bool:
    Model = obj.__class__
    if _has_field(Model, field):
        setattr(obj, field, value)
        return True
    return False


def mask_card_number(card_number: Optional[str]) -> Optional[str]:
    """Mask all but last 4 digits."""
    if not card_number:
        return None
    s = str(card_number)
    tail = s[-4:]
    return f"{'*' * max(0, len(s) - 4)}{tail}"


def _card_number(card) -> Optional[str]:
    return _get(card, "card_number") or _get(card, "number")


def _card_currency(card) -> str:
    return (_get(card, "currency") or _get(card, "currency_code") or "USD")


# ─────────────────────────────────────────────────────────────
# Brails-backed Card endpoints (customer)
# ─────────────────────────────────────────────────────────────
class CardListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            # Help Pylance with types + ensure dict semantics
            cards: List[Dict[str, Any]] = list_cards(user_id=request.user.id)  # type: ignore[assignment]
            out: List[Dict[str, Any]] = []
            for item in cards:
                c = dict(item) if isinstance(item, dict) else {"raw": item}
                if "number" in c and c.get("number"):
                    c["number"] = mask_card_number(str(c["number"]))
                out.append(c)
            return Response(out)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class CardRequestView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            # Many SDKs expect the user id
            card: Dict[str, Any] = request_card(user_id=request.user.id)  # type: ignore[call-arg]
            if "number" in card and card["number"]:
                card["number"] = mask_card_number(str(card["number"]))
            return Response(card, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class CardPINView(APIView):
    permission_classes = [IsAuthenticated]
    # ✅ Throttle scope for PIN viewing
    throttle_scope = "card_pin"

    def get(self, request, card_id):
        try:
            pin_data = get_card_pin(card_id)
            return Response(pin_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────
# Internal freeze/unfreeze with business rules
# ─────────────────────────────────────────────────────────────
class FreezeCardView(APIView):
    """
    Customer freeze (or system-triggered freeze from app).
    """
    permission_classes = [IsAuthenticated]
    # ✅ Throttle scope for freeze/unfreeze ops
    throttle_scope = "card_freeze"

    def post(self, request, card_id):
        source = (request.data.get("reason") or "customer").lower()  # "customer" | "system"
        if source not in ("customer", "system"):
            source = "customer"

        try:
            card = Card.objects.get(id=card_id, user=request.user)  # type: ignore[attr-defined]

            # Update only fields that exist on this schema
            updated_fields: list[str] = []
            if _set_if_has_field(card, "frozen", True):
                updated_fields.append("frozen")
            if _set_if_has_field(card, "status", "frozen"):
                updated_fields.append("status")
            if _has_field(Card, "frozen_by_customer"):
                setattr(card, "frozen_by_customer", source == "customer")
                updated_fields.append("frozen_by_customer")
            if _has_field(Card, "frozen_by_system"):
                setattr(card, "frozen_by_system", source == "system")
                updated_fields.append("frozen_by_system")
            if _has_field(Card, "frozen_by_admin"):
                setattr(card, "frozen_by_admin", False)
                updated_fields.append("frozen_by_admin")

            if updated_fields:
                card.save(update_fields=list(dict.fromkeys(updated_fields)))

            # ✅ propagate to provider with Idempotency-Key
            idem = request.headers.get("Idempotency-Key")
            result = freeze_card(card_id, idempotency_key=idem)
            return Response({"message": f"Card frozen by {source}.", "result": result})
        except Card.DoesNotExist:
            return Response({"error": "Card not found."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class UnfreezeCardView(APIView):
    """
    Customer unfreeze.
    Customer cannot unfreeze if frozen_by_admin (when such a flag exists).
    """
    permission_classes = [IsAuthenticated]
    # ✅ Throttle scope
    throttle_scope = "card_freeze"

    def post(self, request, card_id):
        try:
            card = Card.objects.get(id=card_id, user=request.user)  # type: ignore[attr-defined]

            if _has_field(Card, "frozen_by_admin") and bool(_get(card, "frozen_by_admin", False)):
                return Response({"error": "Only admin can unfreeze this card."}, status=status.HTTP_403_FORBIDDEN)

            updated_fields: list[str] = []
            if _set_if_has_field(card, "frozen", False):
                updated_fields.append("frozen")
            if _set_if_has_field(card, "status", "active"):
                updated_fields.append("status")
            if _has_field(Card, "frozen_by_customer"):
                setattr(card, "frozen_by_customer", False)
                updated_fields.append("frozen_by_customer")
            if _has_field(Card, "frozen_by_system"):
                setattr(card, "frozen_by_system", False)
                updated_fields.append("frozen_by_system")

            if updated_fields:
                card.save(update_fields=list(dict.fromkeys(updated_fields)))

            # ✅ propagate to provider with Idempotency-Key
            idem = request.headers.get("Idempotency-Key")
            result = unfreeze_card(card_id, idempotency_key=idem)
            return Response({"message": "Card unfrozen successfully.", "result": result})
        except Card.DoesNotExist:
            return Response({"error": "Card not found."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────
# Delete (customer/admin soft close)
# ─────────────────────────────────────────────────────────────
class DeleteCardView(APIView):
    """Customer closes card (soft delete)."""
    permission_classes = [IsAuthenticated]

    def delete(self, request, card_id):
        card = get_object_or_404(Card, id=card_id, user=request.user)  # type: ignore[attr-defined]

        # Already deleted?
        if (_has_field(Card, "deleted_by_customer") and _get(card, "deleted_by_customer")) or (
            _has_field(Card, "deleted_by_admin") and _get(card, "deleted_by_admin")
        ):
            return Response({"error": "This card has already been closed."}, status=status.HTTP_400_BAD_REQUEST)

        # Pending transactions?
        if hasattr(card, "transactions"):
            try:
                if card.transactions.filter(status="pending").exists():  # type: ignore[attr-defined]
                    return Response({"error": "Card has pending transactions and cannot be closed."}, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                pass

        # Balance must be zero (if balance field exists)
        if _has_field(Card, "balance") and Decimal(str(_get(card, "balance", "0"))) != Decimal("0"):
            return Response({"error": "Card balance must be zero before closing."}, status=status.HTTP_400_BAD_REQUEST)

        # Mark deleted (best-effort)
        updated_fields: list[str] = []
        if _has_field(Card, "deleted_by_customer"):
            setattr(card, "deleted_by_customer", True)
            updated_fields.append("deleted_by_customer")
        if _has_field(Card, "status"):
            setattr(card, "status", "inactive")
            updated_fields.append("status")

        if updated_fields:
            card.save(update_fields=list(dict.fromkeys(updated_fields)))

        try:
            delete_card(card_id)
        except Exception:
            pass

        return Response({"message": f"Card {card_id} has been closed by customer.", "status": _get(card, "status", "inactive")})


class AdminDeleteCardView(APIView):
    """Admin closes card (soft delete)."""
    permission_classes = [IsAdminUser]

    def delete(self, request, card_id):
        card = get_object_or_404(Card, id=card_id)

        if (_has_field(Card, "deleted_by_customer") and _get(card, "deleted_by_customer")) or (
            _has_field(Card, "deleted_by_admin") and _get(card, "deleted_by_admin")
        ):
            return Response({"error": "This card has already been closed."}, status=status.HTTP_400_BAD_REQUEST)

        # Balance must be zero
        if _has_field(Card, "balance") and Decimal(str(_get(card, "balance", "0"))) != Decimal("0"):
            return Response({"error": "Card balance must be zero before closing."}, status=status.HTTP_400_BAD_REQUEST)

        # Log but allow if pending
        if hasattr(card, "transactions"):
            try:
                if card.transactions.filter(status="pending").exists():  # type: ignore[attr-defined]
                    print(f"[Admin Override] Card {card_id} closed with pending transactions.")
            except Exception:
                pass

        updated_fields: list[str] = []
        if _has_field(Card, "deleted_by_admin"):
            setattr(card, "deleted_by_admin", True)
            updated_fields.append("deleted_by_admin")
        if _has_field(Card, "status"):
            setattr(card, "status", "inactive")
            updated_fields.append("status")

        if updated_fields:
            card.save(update_fields=list(dict.fromkeys(updated_fields)))

        try:
            delete_card(card_id)
        except Exception:
            pass

        return Response({"message": f"Card {card_id} has been closed by admin.", "status": _get(card, "status", "inactive")})


# ─────────────────────────────────────────────────────────────
# Balance ops
# ─────────────────────────────────────────────────────────────
class DeductCardBalanceView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request, pk):
        usage_type = request.data.get("type", "purchase")  # "purchase" | "withdraw" etc.
        amount_raw = request.data.get("amount")

        try:
            amount = Decimal(str(amount_raw))
            if amount <= 0:
                raise ValueError
        except Exception:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)

        card = Card.objects.filter(id=pk, user=request.user).first()  # type: ignore[attr-defined]
        if not card:
            return Response({"detail": "Card not found."}, status=status.HTTP_404_NOT_FOUND)

        fee_percent = Decimal("1.0")  # 1%
        fee = (amount * fee_percent / Decimal("100")).quantize(Decimal("0.01"))
        total_deduction = amount + fee

        current_balance = Decimal(str(_get(card, "balance", "0")))
        if current_balance < total_deduction:
            return Response({"detail": "Insufficient card balance."}, status=status.HTTP_400_BAD_REQUEST)

        # Persist balance only if field exists
        if _has_field(Card, "balance"):
            setattr(card, "balance", current_balance - total_deduction)
            card.save(update_fields=["balance"])

        card_ccy = _card_currency(card)

        # Transaction row (best-effort)
        try:
            Transaction.objects.create(  # type: ignore[call-arg]
                wallet=None if _has_field(Transaction, "wallet") else None,
                tx_type=f"card_{usage_type}" if _has_field(Transaction, "tx_type") else None,
                amount=amount,
                currency=card_ccy if _has_field(Transaction, "currency") else None,
                description=f"Card {usage_type.capitalize()} - {amount} {card_ccy}, Fee: {fee}" if _has_field(Transaction, "description") else None,
            )
        except Exception:
            pass

        return Response({
            "message": f"Card {usage_type} successful",
            "amount": str(amount),
            "fee": str(fee),
            "total_deducted": str(total_deduction),
            "new_balance": str(_get(card, "balance", current_balance - total_deduction)),
        })

# core/views/card_views.py  (replace these two classes)

class WithdrawFromCardView(APIView):
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request, card_id):
        user = request.user
        data = request.data
        amount_raw = data.get("amount")
        currency = (data.get("currency") or "").upper()
        close_card = bool(data.get("close_card", False))

        # Resolve card by local id OR provider id
        card = Card.objects.filter(id=card_id, user=user).first()  # type: ignore[attr-defined]
        if not card:
            card = Card.objects.filter(brails_card_id=card_id, user=user).first()  # type: ignore[attr-defined]
        if not card:
            return Response({"error": "Card not found."}, status=status.HTTP_404_NOT_FOUND)

        card_ccy = _card_currency(card).upper()
        if card_ccy != currency:
            return Response({"error": "Card currency mismatch."}, status=status.HTTP_400_BAD_REQUEST)

        if close_card and hasattr(card, "transactions"):
            try:
                if card.transactions.filter(status="pending").exists():  # type: ignore[attr-defined]
                    return Response({"error": "Cannot close card with pending transactions."}, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                pass

        current_balance = Decimal(str(_get(card, "balance", "0")))

        if close_card:
            # Withdraw everything except $1 minimum
            if current_balance <= Decimal("1.00"):
                return Response({"error": "Not enough balance to close card after $1 minimum."}, status=status.HTTP_400_BAD_REQUEST)
            amount_raw = current_balance - Decimal("1.00")

        try:
            amount = Decimal(str(amount_raw))
            if amount <= 0:
                raise ValueError
        except Exception:
            return Response({"error": "Invalid amount format."}, status=status.HTTP_400_BAD_REQUEST)

        fee_percent = Decimal("1.0")
        fee = (amount * fee_percent / Decimal("100")).quantize(Decimal("0.01"))
        total_deduction = amount + fee

        if current_balance < total_deduction:
            return Response({"error": "Insufficient card balance."}, status=status.HTTP_400_BAD_REQUEST)

        # Deduct from card
        if _has_field(Card, "balance"):
            setattr(card, "balance", current_balance - total_deduction)
            card.save(update_fields=["balance"])

        # Credit wallet
        wallet, _ = Wallet.objects.get_or_create(user=user, currency_code=currency)  # type: ignore[call-arg]
        wallet.balance = Decimal(str(wallet.balance)) + amount  # type: ignore[attr-defined]
        wallet.save(update_fields=["balance"])

        # Transaction row (best-effort)
        try:
            Transaction.objects.create(  # type: ignore[call-arg]
                wallet=wallet if _has_field(Transaction, "wallet") else None,
                tx_type="card_withdrawal" if _has_field(Transaction, "tx_type") else None,
                amount=amount,
                currency=currency if _has_field(Transaction, "currency") else None,
                description=(
                    f"Withdrawn from card {mask_card_number(_card_number(card))} (fee: {fee})"
                    if _has_field(Transaction, "description")
                    else None
                ),
            )
        except Exception:
            pass

        # Close card if requested and balance == 0 (when balance field exists)
        if close_card:
            if not _has_field(Card, "balance") or Decimal(str(_get(card, "balance", "0"))) == Decimal("0"):
                # Mark deleted
                updated_fields: list[str] = []
                if _has_field(Card, "deleted_by_customer"):
                    setattr(card, "deleted_by_customer", True)
                    updated_fields.append("deleted_by_customer")
                if _has_field(Card, "status"):
                    setattr(card, "status", "inactive")
                    updated_fields.append("status")
                if updated_fields:
                    card.save(update_fields=list(dict.fromkeys(updated_fields)))
                try:
                    # try both ids when calling provider
                    delete_card(_get(card, "brails_card_id") or _get(card, "id"))
                except Exception:
                    pass

        return Response({
            "message": "Withdrawal successful" + (" and card closed" if close_card else ""),
            "withdrawn_amount": str(amount),
            "fee": str(fee),
            "total_deducted": str(total_deduction),
            "wallet_new_balance": str(wallet.balance),
            "card_new_balance": str(_get(card, "balance", current_balance - total_deduction)),
            "card_status": _get(card, "status", "active"),
            "card_id": _get(card, "id"),
        }, status=status.HTTP_200_OK)


# ⬇️ Simple convenience endpoint used by Flutter when it doesn't have a path param
class CardWithdrawSimpleView(APIView):
    """
    Flutter calls: POST /api/v1/cards/withdraw/
    Body:
      - amount: decimal string (required)
      - currency: e.g. "USD" (required)
      - card_id: optional; resolves by local id or brails_card_id; if missing, newest user card
      - close_card: optional bool; if true, withdraw and attempt to close
    """
    permission_classes = [IsAuthenticated]

    # ✅ Idempotent money-moving POST
    @idempotent()
    def post(self, request):
        user = request.user
        data = request.data
        amount_raw = data.get("amount")
        currency = (data.get("currency") or "").upper()
        close_card = bool(data.get("close_card", False))
        card_id = data.get("card_id")

        # Validate amount
        try:
            amount = Decimal(str(amount_raw))
            if amount <= 0:
                raise ValueError
        except Exception:
            return Response({"error": "Invalid amount format."}, status=status.HTTP_400_BAD_REQUEST)

        # Pick target card
        card = None
        if card_id:
            card = Card.objects.filter(id=card_id, user=user).order_by("-id").first()  # type: ignore[attr-defined]
            if not card:
                card = Card.objects.filter(brails_card_id=card_id, user=user).order_by("-id").first()  # type: ignore[attr-defined]
        else:
            card = Card.objects.filter(user=user).order_by("-id").first()  # type: ignore[attr-defined]

        if not card:
            return Response({"error": "No card found for user."}, status=status.HTTP_404_NOT_FOUND)

        card_ccy = _card_currency(card).upper()
        if not currency:
            return Response({"error": "Currency is required."}, status=status.HTTP_400_BAD_REQUEST)
        if card_ccy != currency:
            return Response({"error": "Card currency mismatch."}, status=status.HTTP_400_BAD_REQUEST)

        # If closing, override amount (keep $1 minimum)
        current_balance = Decimal(str(_get(card, "balance", "0")))
        if close_card:
            if current_balance <= Decimal("1.00"):
                return Response({"error": "Not enough balance to close card after $1 minimum."}, status=status.HTTP_400_BAD_REQUEST)
            amount = current_balance - Decimal("1.00")

        fee_percent = Decimal("1.0")
        fee = (amount * fee_percent / Decimal("100")).quantize(Decimal("0.01"))
        total_deduction = amount + fee

        if current_balance < total_deduction:
            return Response({"error": "Insufficient card balance."}, status=status.HTTP_400_BAD_REQUEST)

        # Deduct from card
        if _has_field(Card, "balance"):
            setattr(card, "balance", current_balance - total_deduction)
            card.save(update_fields=["balance"])

        # Credit wallet
        wallet, _ = Wallet.objects.get_or_create(user=user, currency_code=currency)  # type: ignore[call-arg]
        wallet.balance = Decimal(str(wallet.balance)) + amount  # type: ignore[attr-defined]
        wallet.save(update_fields=["balance"])

        # Transaction (best-effort)
        try:
            Transaction.objects.create(  # type: ignore[call-arg]
                wallet=wallet if _has_field(Transaction, "wallet") else None,
                tx_type="card_withdrawal" if _has_field(Transaction, "tx_type") else None,
                amount=amount,
                currency=currency if _has_field(Transaction, "currency") else None,
                description=(
                    f"Withdrawn from card {mask_card_number(_card_number(card))} (fee: {fee})"
                    if _has_field(Transaction, "description")
                    else None
                ),
            )
        except Exception:
            pass

        # Optional close
        if close_card:
            if not _has_field(Card, "balance") or Decimal(str(_get(card, "balance", "0"))) == Decimal("0"):
                updated_fields: List[str] = []
                if _has_field(Card, "deleted_by_customer"):
                    setattr(card, "deleted_by_customer", True)
                    updated_fields.append("deleted_by_customer")
                if _has_field(Card, "status"):
                    setattr(card, "status", "inactive")
                    updated_fields.append("status")
                if updated_fields:
                    card.save(update_fields=list(dict.fromkeys(updated_fields)))
                try:
                    delete_card(_get(card, "brails_card_id") or _get(card, "id"))
                except Exception:
                    pass

        return Response({
            "message": "Withdrawal successful" + (" and card closed" if close_card else ""),
            "withdrawn_amount": str(amount),
            "fee": str(fee),
            "total_deducted": str(total_deduction),
            "wallet_new_balance": str(wallet.balance),
            "card_new_balance": str(_get(card, "balance", current_balance - total_deduction)),
            "card_status": _get(card, "status", "active"),
            "card_id": _get(card, "id"),
        }, status=status.HTTP_200_OK)
    
    
# ─────────────────────────────────────────────────────────────
# PDF Statement
# ─────────────────────────────────────────────────────────────
class CardStatementPDFView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, card_id):
        try:
            card = Card.objects.get(id=card_id, user=request.user)  # type: ignore[attr-defined]
            masked = mask_card_number(_card_number(card))
            card_ccy = _card_currency(card)

            # naive match by masked number in description; ideally link Transaction -> Card via FK
            try:
                transactions = (
                    Transaction.objects
                    .filter(description__icontains=(masked or ""))  # type: ignore[attr-defined]
                    .order_by("-created_at")
                )
            except Exception:
                transactions = Transaction.objects.none()  # type: ignore[attr-defined]

            buffer = BytesIO()
            p = canvas.Canvas(buffer, pagesize=A4)
            p.setFont("Helvetica-Bold", 16)
            p.drawString(50, 800, "Osvan Card Statement")
            p.setFont("Helvetica", 12)
            p.drawString(50, 780, f"Card: {masked or 'N/A'}")
            p.drawString(50, 765, f"Currency: {card_ccy}")
            p.drawString(50, 750, f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

            y = 720
            for tx in transactions:
                try:
                    when = tx.created_at.strftime("%Y-%m-%d %H:%M")  # type: ignore[attr-defined]
                except Exception:
                    when = ""
                row = f"{when}  {getattr(tx, 'tx_type', '')}  {tx.amount} {getattr(tx, 'currency', '')}"
                p.drawString(50, y, row)
                y -= 16
                if y < 60:
                    p.showPage()
                    p.setFont("Helvetica", 12)
                    y = 800

            p.save()
            buffer.seek(0)

            response = HttpResponse(buffer, content_type="application/pdf")
            response["Content-Disposition"] = f'attachment; filename="card_statement_{card_id}.pdf"'
            return response

        except Card.DoesNotExist:
            return Response({"error": "Card not found."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
