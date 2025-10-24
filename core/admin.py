# core/admin.py
from datetime import timedelta
from decimal import Decimal

from django.contrib import admin, messages
from django.http import HttpResponse
from django.utils.timezone import now

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

from .models import (
    AuditLog,
    BillPayment,
    Card,
    CollectionLog,
    ConversionSettings,
    MoneyTransfer,
    Transaction,
    TransferCharge,
    VirtualAccount,
    Wallet,
    WebhookLog,
    FeatureFlag,   # new
    AppSetting,    # new
)

# 🟢 Admin branding
admin.site.site_header = "Osvan Admin Panel"
admin.site.site_title = "Osvan Admin"
admin.site.index_title = "Welcome to Osvan Admin Dashboard"


# ─────────────────────────────────────────────────────────────
# Audit Log
# ─────────────────────────────────────────────────────────────
@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "reference", "user", "risk_score", "status", "created_at")
    list_filter = ("action", "status", "created_at")
    search_fields = ("reference", "user__email", "user__username")
    list_select_related = ("user",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Webhook Log
# ─────────────────────────────────────────────────────────────
@admin.register(WebhookLog)
class WebhookLogAdmin(admin.ModelAdmin):
    list_display = ("provider", "event_type", "reference", "status", "received_at")
    list_filter = ("provider", "status", "received_at")
    search_fields = ("reference", "event_type", "provider")
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Virtual Accounts
# ─────────────────────────────────────────────────────────────
@admin.register(VirtualAccount)
class VirtualAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "account_name", "account_number", "bank_name", "provider", "currency", "created_at")
    list_filter = ("bank_name", "provider", "currency")
    search_fields = ("user__email", "account_number", "account_name")
    list_select_related = ("user",)
    ordering = ("-created_at",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Collection Log
# ─────────────────────────────────────────────────────────────
@admin.register(CollectionLog)
class CollectionLogAdmin(admin.ModelAdmin):
    list_display = ("user", "amount", "country", "provider", "status", "is_suspicious", "suspicious_reason", "received_at")
    list_filter = ("is_suspicious", "provider", "country", "status")
    search_fields = ("reference", "user__email", "phone")
    list_select_related = ("user",)
    ordering = ("-received_at",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Wallets
# ─────────────────────────────────────────────────────────────
@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ("user", "currency_code", "balance", "id")
    list_filter = ("currency_code",)
    search_fields = ("user__email",)
    list_select_related = ("user",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Transactions (fiat)
# ─────────────────────────────────────────────────────────────
@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ("wallet", "amount", "tx_type", "currency", "created_at")
    list_filter = ("tx_type", "currency", "created_at")
    search_fields = ("wallet__user__email",)
    list_select_related = ("wallet", "wallet__user")
    ordering = ("-created_at",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Money Transfers
# ─────────────────────────────────────────────────────────────
@admin.register(MoneyTransfer)
class MoneyTransferAdmin(admin.ModelAdmin):
    list_display = ("user", "amount", "currency", "method", "status", "country", "created_at")
    list_filter = ("method", "status", "country", "created_at")
    search_fields = ("user__email", "account_name", "bank_name", "provider")
    list_select_related = ("user", "wallet")
    ordering = ("-created_at",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Conversion Settings
# ─────────────────────────────────────────────────────────────
@admin.register(ConversionSettings)
class ConversionSettingsAdmin(admin.ModelAdmin):
    list_display = ("fee_percentage", "last_updated")


# ─────────────────────────────────────────────────────────────
# Card Admin (merged: actions + PDF statement)
# ─────────────────────────────────────────────────────────────
@admin.register(Card)
class CardAdmin(admin.ModelAdmin):
    list_display = (
        "user", "type", "provider", "masked_number",
        "balance", "frozen", "frozen_by_admin", "status", "expiry", "created_at",
    )
    list_filter = ("type", "provider", "frozen", "frozen_by_admin", "status")
    search_fields = ("user__email", "number", "id", "brails_card_id")
    list_select_related = ("user",)
    ordering = ("-created_at",)
    list_per_page = 50

    actions = [
        "freeze_selected_cards",        # admin-only freeze
        "unfreeze_selected_cards",      # unfreeze only if frozen_by_admin
        "soft_delete_cards",            # set status=inactive, mark deleted_by_admin if exists
        "zero_balance",                 # set balance = 0
        "generate_card_statement_pdf",  # download PDF (last 90 days)
    ]

    # Masked card number for display
    def masked_number(self, obj):
        if obj.number and len(obj.number) >= 4:
            return f"**** **** **** {obj.number[-4:]}"
        return "****"
    masked_number.short_description = "Card Number"

    # Determine sign for statement rows by tx_type
    def _tx_sign(self, tx):
        debit_types = {"send", "bill", "convert", "card_debit", "withdraw"}
        credit_types = {"add", "receive", "card_credit", "fund"}
        if tx.tx_type in debit_types:
            return -1
        if tx.tx_type in credit_types:
            return 1
        return 0

    # Fetch transactions for card owner in range (adjust if you link Transaction -> Card)
    def _fetch_card_transactions(self, card, start_dt, end_dt):
        return (
            Transaction.objects
            .filter(wallet__user=card.user, created_at__range=(start_dt, end_dt))
            .order_by("created_at")
        )

    # ── Actions ───────────────────────────────────────────────

    @admin.action(description="Freeze selected cards (Admin)")
    def freeze_selected_cards(self, request, queryset):
        updated = 0
        for card in queryset:
            changed = False
            if hasattr(card, "frozen") and not card.frozen:
                card.frozen = True; changed = True
            if hasattr(card, "status") and card.status != "frozen":
                card.status = "frozen"; changed = True
            if hasattr(card, "frozen_by_admin") and not card.frozen_by_admin:
                card.frozen_by_admin = True; changed = True
            if changed:
                card.save()
                updated += 1
        self.message_user(request, f"Frozen {updated} card(s).")

    @admin.action(description="Unfreeze selected cards (Admin-only frozen)")
    def unfreeze_selected_cards(self, request, queryset):
        updated = 0
        blocked = 0
        for card in queryset:
            # Only unfreeze cards that were frozen by admin
            if getattr(card, "frozen", False) and getattr(card, "frozen_by_admin", False):
                card.frozen = False
                card.frozen_by_admin = False
                if hasattr(card, "status") and card.status != "active":
                    card.status = "active"
                card.save(update_fields=["frozen", "frozen_by_admin", "status"])
                updated += 1
            else:
                blocked += 1
        if updated:
            self.message_user(request, f"Unfrozen {updated} card(s).")
        if blocked:
            self.message_user(
                request,
                f"{blocked} card(s) could not be unfrozen (frozen by customer or system).",
                level=messages.ERROR,
            )

    @admin.action(description="Soft delete selected cards (status → inactive)")
    def soft_delete_cards(self, request, queryset):
        updated = 0
        for card in queryset:
            changed = False
            if hasattr(card, "status") and card.status != "inactive":
                card.status = "inactive"; changed = True
            if hasattr(card, "deleted_by_admin") and not getattr(card, "deleted_by_admin", False):
                card.deleted_by_admin = True; changed = True
            if changed:
                card.save()
                updated += 1
        self.message_user(request, f"Soft-deleted {updated} card(s).")

    @admin.action(description="Set balance to 0.00")
    def zero_balance(self, request, queryset):
        updated = queryset.update(balance=0)
        self.message_user(request, f"Zeroed balance on {updated} card(s).")

    @admin.action(description="Generate card statement (PDF, last 90 days)")
    def generate_card_statement_pdf(self, request, queryset):
        # Exactly one card
        if queryset.count() != 1:
            self.message_user(request, "Select exactly one card to generate a statement.", level=messages.ERROR)
            return

        card = queryset.first()
        end_dt = now()
        start_dt = end_dt - timedelta(days=90)
        txs = self._fetch_card_transactions(card, start_dt, end_dt)

        # Prepare HTTP response
        response = HttpResponse(content_type="application/pdf")
        email_or_id = (card.user.email or str(card.user.pk)).replace("@", "_")
        filename = f"{email_or_id}_card_statement_{end_dt.strftime('%Y%m%d')}.pdf"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

        # Build PDF
        doc = SimpleDocTemplate(response, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
        styles = getSampleStyleSheet()
        elements = []

        elements.append(Paragraph("Osvan Card Statement", styles["Title"]))
        elements.append(Spacer(1, 8))

        meta_lines = [
            f"Customer: {card.user.get_full_name() or card.user.email or card.user.username}",
            f"Email: {card.user.email or '—'}",
            f"Card: {card.provider.title()} {self.masked_number(card)} ({card.type})",
            f"Status: {card.status.title() if card.status else '—'}",
            f"Period: {start_dt.strftime('%d %b %Y')} — {end_dt.strftime('%d %b %Y')}",
            f"Generated: {now().strftime('%d %b %Y %H:%M')}",
        ]
        for line in meta_lines:
            elements.append(Paragraph(line, styles["Normal"]))
        elements.append(Spacer(1, 12))

        data = [["Date", "Description", "Debit", "Credit", "Currency"]]
        total_debit = Decimal("0.00")
        total_credit = Decimal("0.00")

        for tx in txs:
            sign = self._tx_sign(tx)
            debit = credit = ""
            # Ensure Decimal math even if tx.amount already Decimal
            amt = Decimal(tx.amount)
            if sign < 0:
                debit = f"{amt:.2f}"
                total_debit += amt
            elif sign > 0:
                credit = f"{amt:.2f}"
                total_credit += amt

            data.append([
                tx.created_at.strftime("%Y-%m-%d %H:%M"),
                (tx.tx_type or "").capitalize(),
                debit,
                credit,
                tx.currency,
            ])

        data.append(["", "Totals", f"{total_debit:.2f}", f"{total_credit:.2f}", ""])

        table = Table(data, colWidths=[110, 190, 70, 70, 60])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.black),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("ALIGN", (2, 1), (3, -2), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.whitesmoke, colors.lightgrey]),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#efefef")),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 12))

        elements.append(Paragraph(
            "This statement is system-generated by Osvan. For disputes or chargebacks, contact support@osvan.africa.",
            styles["Italic"],
        ))

        doc.build(elements)
        return response


# ─────────────────────────────────────────────────────────────
# Bill Payments
# ─────────────────────────────────────────────────────────────
@admin.register(BillPayment)
class BillPaymentAdmin(admin.ModelAdmin):
    list_display = ("user", "provider", "category", "amount", "reference", "status", "created_at")
    search_fields = ("user__email", "reference", "details", "provider")
    list_filter = ("country", "category", "provider", "status", "created_at")
    list_select_related = ("user",)
    ordering = ("-created_at",)
    list_per_page = 50


# ─────────────────────────────────────────────────────────────
# Transfer Charges
# ─────────────────────────────────────────────────────────────
@admin.register(TransferCharge)
class TransferChargeAdmin(admin.ModelAdmin):
    list_display = ("country_code", "method", "flat_fee", "percentage_fee")
    list_filter = ("country_code", "method")
    search_fields = ("country_code", "method")
    list_per_page = 50


# 👇 Load profile/KYC admin (UserProfile & KYCVerification) and crypto admin once
from .admin_profiles import *  # noqa
from . import admin_crypto  # noqa


# ─────────────────────────────────────────────────────────────
# Feature Flags & App Settings
# ─────────────────────────────────────────────────────────────
@admin.register(FeatureFlag)
class FeatureFlagAdmin(admin.ModelAdmin):
    list_display = ("key", "enabled", "notes")
    list_editable = ("enabled",)
    search_fields = ("key", "notes")
    ordering = ("key",)
    actions = ["enable_selected", "disable_selected"]

    @admin.action(description="Enable selected flags")
    def enable_selected(self, request, queryset):
        updated = queryset.update(enabled=True)
        self.message_user(request, f"{updated} feature flag(s) enabled.")

    @admin.action(description="Disable selected flags")
    def disable_selected(self, request, queryset):
        updated = queryset.update(enabled=False)
        self.message_user(request, f"{updated} feature flag(s) disabled.")


@admin.register(AppSetting)
class AppSettingAdmin(admin.ModelAdmin):
    list_display = ("key", "value", "notes")
    list_editable = ("value",)
    search_fields = ("key", "value", "notes")
    ordering = ("key",)
