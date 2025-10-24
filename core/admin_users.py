# core/admin_users.py
from datetime import timedelta
from typing import ClassVar, Tuple

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.timezone import now
from django.utils.html import format_html
from django.http import HttpResponse
import csv

from .models_profiles import UserProfile, NewRegister

User = get_user_model()


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def _user_label(u):
    return getattr(u, "email", None) or getattr(u, "username", None) or f"User#{getattr(u, 'pk', '?')}"


def _kyc_badge(profile):
    status = (getattr(profile, "kyc_status", None) or "unverified").lower()
    color = {
        "verified": "#16a34a",
        "pending": "#f59e0b",
        "rejected": "#dc2626",
        "needs_more_info": "#0ea5e9",
        "unverified": "#6b7280",
    }.get(status, "#6b7280")
    label = status.replace("_", " ").title()
    return format_html('<b style="color:{}">{}</b>', color, label)


# ─────────────────────────────────────────────────────────────
# Filters
# ─────────────────────────────────────────────────────────────
class RecentJoinedFilter(admin.SimpleListFilter):
    title = "Joined"
    parameter_name = "joined"

    def lookups(self, request, model_admin):
        return (
            ("1d", "Last 24 hours"),
            ("7d", "Last 7 days"),
            ("30d", "Last 30 days"),
            ("90d", "Last 90 days"),
        )

    def queryset(self, request, queryset):
        value = self.value()
        if not value:
            return queryset
        days = int(value.replace("d", ""))
        return queryset.filter(date_joined__gte=now() - timedelta(days=days))


# ─────────────────────────────────────────────────────────────
# Actions
# ─────────────────────────────────────────────────────────────
@admin.action(description="Export selected to CSV")
def export_users_csv(modeladmin, request, queryset):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = "attachment; filename=new_registers.csv"
    writer = csv.writer(response)
    writer.writerow(["id", "email", "username", "date_joined", "last_login", "kyc_status", "phone"])
    qs = queryset.select_related("userprofile")
    for u in qs:
        profile = getattr(u, "userprofile", None)
        writer.writerow([
            u.id,
            getattr(u, "email", ""),
            getattr(u, "username", ""),
            getattr(u, "date_joined", "") or "",
            getattr(u, "last_login", "") or "",
            getattr(profile, "kyc_status", "unverified") if profile else "unverified",
            getattr(profile, "phone", "") if profile else "",
        ])
    return response


# ─────────────────────────────────────────────────────────────
# User Admin (enhanced)
# ─────────────────────────────────────────────────────────────
class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    extra = 0
    fields = (
        "phone", "address",
        ("daily_limit", "monthly_limit"),
        "kyc_status", "kyc_level", "kyc_provider", "kyc_reference", "kyc_verified_at",
    )
    readonly_fields = ("kyc_status", "kyc_level", "kyc_provider", "kyc_reference", "kyc_verified_at")


class UserAdmin(BaseUserAdmin):
    list_display = ("email", "username", "is_active", "date_joined", "last_login", "kyc_status_col")
    # ✅ Make typing explicit so Pylance is happy
    list_filter: ClassVar[Tuple[object, ...]] = tuple(BaseUserAdmin.list_filter) + (RecentJoinedFilter,)
    search_fields = ("email", "username")
    inlines = [UserProfileInline]
    actions = [export_users_csv]

    def get_queryset(self, request):
        # Prefetch profile for performance
        return super().get_queryset(request).select_related("userprofile")

    def kyc_status_col(self, obj):
        profile = getattr(obj, "userprofile", None)
        return _kyc_badge(profile) if profile else _kyc_badge(None)

    kyc_status_col.short_description = "KYC"


# Unregister default and register our enhanced admin
try:
    admin.site.unregister(User)
except Exception:
    pass
admin.site.register(User, UserAdmin)


# ─────────────────────────────────────────────────────────────
# "New Registers" Admin (proxy over User, last 30 days)
# ─────────────────────────────────────────────────────────────
@admin.register(NewRegister)
class NewRegisterAdmin(UserAdmin):
    """Shows only users who joined in the last 30 days."""
    actions = [export_users_csv]

    def get_queryset(self, request):
        base = super().get_queryset(request)
        return base.filter(date_joined__gte=now() - timedelta(days=30))
