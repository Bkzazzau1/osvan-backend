# core/admin_profiles.py
from __future__ import annotations

from django.contrib import admin, messages
from django.utils.html import format_html
from django.db import transaction
from django.utils.timezone import now
from django.contrib.auth import get_user_model
from django.db.models import ForeignKey, OneToOneField

# ✅ Use the concrete profile model
from core.accounts.models import UserProfile

# These are concrete models in your app (adjust if located elsewhere)
from .models import Wallet, Card, AuditLog

User = get_user_model()

# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _user_label(u):
    return getattr(u, "email", None) or getattr(u, "username", None) or f"User#{getattr(u, 'pk', '?')}"

def _log(request, user, action, reference=None, status="PENDING", notes=None, meta=None):
    if not AuditLog:
        return
    AuditLog.objects.create(
        user=user,
        action=action,
        reference=reference,
        status=status,
        notes=notes,
        meta=meta or {},
        risk_score="0.00",
    )

def _has_fk_to(model, parent_model) -> bool:
    if not model:
        return False
    for f in model._meta.get_fields():
        if isinstance(f, (ForeignKey, OneToOneField)) and getattr(f, "remote_field", None):
            if f.remote_field.model == parent_model:
                return True
    return False

def _has_field(model, name: str) -> bool:
    return any(getattr(f, "name", None) == name for f in model._meta.get_fields())

# ─────────────────────────────────────────────────────────────
# Inlines (attach only if FK exists → avoids admin.E202)
# ─────────────────────────────────────────────────────────────
_dynamic_inlines = []

if _has_fk_to(Wallet, UserProfile):
    class WalletInline(admin.TabularInline):
        model = Wallet
        extra = 0
        fields = ("currency_code", "balance")
        readonly_fields = ("currency_code", "balance")
        can_delete = False
    _dynamic_inlines.append(WalletInline)

if _has_fk_to(Card, UserProfile):
    class CardInline(admin.TabularInline):
        model = Card
        extra = 0
        fields = ("provider", "number", "expiry", "balance", "status", "frozen", "frozen_by_admin")
        readonly_fields = ("provider", "number", "expiry", "balance", "status", "frozen", "frozen_by_admin")
        can_delete = False

        def has_add_permission(self, request, obj=None):
            return False
    _dynamic_inlines.append(CardInline)

# ─────────────────────────────────────────────────────────────
# UserProfile Admin (adapts to existing fields)
# ─────────────────────────────────────────────────────────────
@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    # base list_display
    list_display = ["user_link", "phone", "kyc_badge"]

    # add optional columns only if they exist on the model
    if _has_field(UserProfile, "kyc_level"):
        list_display.append("kyc_level")
    if _has_field(UserProfile, "daily_limit"):
        list_display.append("daily_limit")
    if _has_field(UserProfile, "monthly_limit"):
        list_display.append("monthly_limit")
    if _has_field(UserProfile, "kyc_verified_at"):
        list_display.append("kyc_verified_at")

    # filters
    list_filter = ["kyc_status"]
    if _has_field(UserProfile, "kyc_level"):
        list_filter.append("kyc_level")

    search_fields = ("user__email", "user__username", "phone")

    # readonly fields – include only those that exist
    readonly_fields = []
    if _has_field(UserProfile, "kyc_provider"):
        readonly_fields.append("kyc_provider")
    if _has_field(UserProfile, "kyc_reference"):
        readonly_fields.append("kyc_reference")
    if _has_field(UserProfile, "kyc_verified_at"):
        readonly_fields.append("kyc_verified_at")

    list_select_related = ("user",)
    inlines = _dynamic_inlines  # [] if no FK → no admin.E202

    # ─────────────────────────────────────────────────────────
    # ✅ Pylance-friendly fieldsets (LIST of tuples; "fields" as LISTS)
    # ─────────────────────────────────────────────────────────
    base_user_fields = ["user"]

    contact_fields = ["phone", "address"]
    if _has_field(UserProfile, "daily_limit") and _has_field(UserProfile, "monthly_limit"):
        # Django admin allows tuples inside list to place fields on the same row
        contact_fields.append(("daily_limit", "monthly_limit"))
    if _has_field(UserProfile, "pin"):
        contact_fields.append("pin")

    kyc_fields = ["kyc_status"]
    if _has_field(UserProfile, "kyc_level"):
        kyc_fields.append("kyc_level")
    if _has_field(UserProfile, "kyc_provider"):
        kyc_fields.append("kyc_provider")
    if _has_field(UserProfile, "kyc_reference"):
        kyc_fields.append("kyc_reference")
    if _has_field(UserProfile, "kyc_verified_at"):
        kyc_fields.append("kyc_verified_at")
    if _has_field(UserProfile, "kyc_meta"):
        kyc_fields.append("kyc_meta")

    fieldsets = [
        ("User", {"fields": base_user_fields}),
        ("Contact & Limits", {"fields": contact_fields}),
        ("KYC", {"fields": kyc_fields}),
    ] # type: ignore

    # actions included regardless, but they check fields before writing
    actions = [
        "action_request_more_info",
        "action_suspend_all_cards",
        "action_unfreeze_user_cards",
        "action_recheck_with_provider",
        "action_force_verify_superusers_only",
        "action_reset_payment_pin",
    ]

    # ── Display helpers
    def user_link(self, obj):
        u = obj.user
        return format_html('<a href="/admin/auth/user/{}/change/">{}</a>', u.pk, _user_label(u))
    user_link.short_description = "User"

    def kyc_badge(self, obj):
        status_value = getattr(obj, "kyc_status", "unverified") or "unverified"
        color = {
            "verified": "#16a34a",
            "pending": "#f59e0b",
            "rejected": "#dc2626",
            "needs_more_info": "#0ea5e9",
            "unverified": "#6b7280",
        }.get(status_value, "#6b7280")
        label = status_value.replace("_", " ").title()
        return format_html('<b style="color:{}">{}</b>', color, label)
    kyc_badge.short_description = "KYC Status"

    # ── Actions
    @admin.action(description="Request more KYC info (set status to Needs More Info)")
    @transaction.atomic
    def action_request_more_info(self, request, queryset):
        if not _has_field(UserProfile, "kyc_status"):
            messages.error(request, "UserProfile lacks 'kyc_status'.")
            return
        count = 0
        for profile in queryset.select_for_update():
            prev = profile.kyc_status
            profile.kyc_status = "needs_more_info"
            profile.save(update_fields=["kyc_status"])
            _log(
                request,
                profile.user,
                action="KYC_REVIEW",
                reference=getattr(profile, "kyc_reference", None),
                status="INFO_REQUESTED",
                notes=f"Admin requested more info (prev: {prev})",
            )
            count += 1
        messages.success(request, f"Requested more info for {count} profile(s).")

    @admin.action(description="Suspend user’s cards (freeze all)")
    @transaction.atomic
    def action_suspend_all_cards(self, request, queryset):
        if not Card:
            messages.error(request, "Card model not available.")
            return
        total = 0
        for profile in queryset.select_related("user"):
            cards = Card.objects.filter(user=profile.user, frozen=False)
            n = 0
            for c in cards:
                c.frozen = True
                c.frozen_by_admin = True
                c.status = "frozen"
                c.save(update_fields=["frozen", "frozen_by_admin", "status"])
                n += 1
            if n:
                _log(
                    request,
                    profile.user,
                    action="WALLET_HOLD",
                    reference=f"suspend_cards:{profile.user_id}",
                    status="APPROVED",
                    notes=f"Admin froze {n} card(s).",
                )
            total += n
        messages.warning(request, f"Froze {total} card(s) across selected profile(s).")

    @admin.action(description="Unfreeze user-frozen cards (keep admin freezes)")
    @transaction.atomic
    def action_unfreeze_user_cards(self, request, queryset):
        if not Card:
            messages.error(request, "Card model not available.")
            return
        total = 0
        for profile in queryset.select_related("user"):
            cards = Card.objects.filter(user=profile.user, frozen=True, frozen_by_admin=False)
            n = 0
            for c in cards:
                c.frozen = False
                c.status = "active"
                c.save(update_fields=["frozen", "status"])
                n += 1
            if n:
                _log(
                    request,
                    profile.user,
                    action="TRANSFER_REVIEW",
                    reference=f"unfreeze_user_cards:{profile.user_id}",
                    status="APPROVED",
                    notes=f"Admin unfroze {n} user-frozen card(s).",
                )
            total += n
        messages.success(request, f"Unfroze {total} card(s) across selected profile(s).")

    @admin.action(description="Recheck with provider (enqueue status refresh)")
    @transaction.atomic
    def action_recheck_with_provider(self, request, queryset):
        for profile in queryset:
            _log(
                request,
                profile.user,
                action="KYC_REVIEW",
                reference=getattr(profile, "kyc_reference", None),
                status="PENDING",
                notes="Admin requested provider status recheck.",
            )
        messages.info(request, "Queued provider recheck via AuditLog. Ensure your worker polls Brails.")

    @admin.action(description="Force-verify (override) — superusers only")
    @transaction.atomic
    def action_force_verify_superusers_only(self, request, queryset):
        if not request.user.is_superuser:
            messages.error(request, "Only superusers can force-verify.")
            return
        if not _has_field(UserProfile, "kyc_status"):
            messages.error(request, "UserProfile lacks 'kyc_status'.")
            return
        changed = 0
        for profile in queryset.select_for_update():
            prev = profile.kyc_status
            profile.kyc_status = "verified"
            if _has_field(UserProfile, "kyc_provider") and not getattr(profile, "kyc_provider", None):
                profile.kyc_provider = "override"
            if _has_field(UserProfile, "kyc_verified_at"):
                profile.kyc_verified_at = now()
                if _has_field(UserProfile, "kyc_provider"):
                    profile.save(update_fields=["kyc_status", "kyc_provider", "kyc_verified_at"])
                else:
                    profile.save(update_fields=["kyc_status", "kyc_verified_at"])
            else:
                profile.save(update_fields=["kyc_status"])
            _log(
                request,
                profile.user,
                action="KYC_REVIEW",
                reference=getattr(profile, "kyc_reference", None),
                status="APPROVED",
                notes=f"Force-verified by {request.user.username} (prev: {prev}).",
            )
            changed += 1
        messages.success(request, f"Force-verified {changed} profile(s). (Audited)")

    @admin.action(description="Reset payment PIN (clear PIN; user must set again)")
    @transaction.atomic
    def action_reset_payment_pin(self, request, queryset):
        if not _has_field(UserProfile, "pin"):
            messages.error(request, "UserProfile does not have a 'pin' field.")
            return
        n = 0
        for profile in queryset.select_for_update():
            profile.pin = None
            profile.save(update_fields=["pin"])
            _log(
                request,
                profile.user,
                action="OTHER",
                reference=f"reset_pin:{profile.user_id}",
                status="APPROVED",
                notes="Payment PIN cleared by admin; user must set a new PIN.",
            )
            n += 1
        messages.success(request, f"Cleared PIN for {n} profile(s).")
