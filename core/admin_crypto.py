# core/admin_crypto.py
from django.contrib import admin, messages
from core.models_crypto import (  # ⬅️ fixed import
    Stablecoin,
    UserCryptoAddress,
    CryptoWallet,
    CryptoTransaction,
)

# ---------- helpers: pick existing model fields safely ----------
def field_exists(model, name: str) -> bool:
    return name in {f.name for f in model._meta.get_fields()}

def pick(model, *candidates):
    """Return the first field name that exists on model from candidates, else None."""
    for c in candidates:
        if c and field_exists(model, c):
            return c
    return None

def if_relation(model, relation_field: str, value_if_true: str | None):
    """Return value_if_true only if relation_field exists on model."""
    return value_if_true if field_exists(model, relation_field) else None

def build_list(*items):
    """Return tuple of non-empty items."""
    return tuple(i for i in items if i)

# ===================
# Stablecoin Admin
# ===================
@admin.register(Stablecoin)
class StablecoinAdmin(admin.ModelAdmin):
    # common name variants
    f_ticker = pick(Stablecoin, "ticker", "symbol", "code")
    f_name = pick(Stablecoin, "name", "title", "label")
    f_is_active = pick(Stablecoin, "is_active", "active", "enabled")
    f_min_w = pick(Stablecoin, "min_withdrawal", "min_withdraw", "min_withdraw_amount", "min_amount")
    f_max_w = pick(Stablecoin, "max_withdrawal", "max_withdraw", "max_withdraw_amount", "max_amount")
    f_created = pick(Stablecoin, "created_at", "created", "timestamp")

    list_display = build_list(f_ticker, f_name, f_is_active, f_min_w, f_max_w, f_created)
    list_filter = build_list(f_is_active)
    search_fields = build_list(f_ticker, f_name)

    actions = ["activate_selected", "deactivate_selected"]

    def activate_selected(self, request, queryset):
        if self.f_is_active:
            updated = queryset.update(**{self.f_is_active: True})
            self.message_user(request, f"{updated} stablecoin(s) activated.", messages.SUCCESS)
        else:
            self.message_user(request, "No 'is_active' field on Stablecoin.", messages.ERROR)

    def deactivate_selected(self, request, queryset):
        if self.f_is_active:
            updated = queryset.update(**{self.f_is_active: False})
            self.message_user(request, f"{updated} stablecoin(s) deactivated.", messages.WARNING)
        else:
            self.message_user(request, "No 'is_active' field on Stablecoin.", messages.ERROR)

# ==========================
# User Crypto Address Admin
# ==========================
@admin.register(UserCryptoAddress)
class UserCryptoAddressAdmin(admin.ModelAdmin):
    f_user = pick(UserCryptoAddress, "user")
    f_ticker = pick(UserCryptoAddress, "ticker", "symbol", "code", "coin")
    f_address = pick(UserCryptoAddress, "address", "wallet_address")
    f_is_blacklisted = pick(UserCryptoAddress, "is_blacklisted", "blacklisted")
    f_is_whitelisted = pick(UserCryptoAddress, "is_whitelisted", "whitelisted")
    f_created = pick(UserCryptoAddress, "created_at", "created", "timestamp")

    list_display = build_list(f_user, f_ticker, f_address, f_is_blacklisted, f_is_whitelisted, f_created)
    list_filter = build_list(f_is_blacklisted, f_is_whitelisted, f_ticker)

    # For nested lookups, only include if the relation exists
    sf_user = (
        if_relation(UserCryptoAddress, "user", "user__email")
        or if_relation(UserCryptoAddress, "user", "user__username")
        or if_relation(UserCryptoAddress, "user", "user__phone")
    )

    search_fields = build_list(sf_user, f_address)

    actions = ["blacklist_selected", "whitelist_selected", "remove_flags"]

    def blacklist_selected(self, request, queryset):
        if self.f_is_blacklisted and self.f_is_whitelisted:
            updated = queryset.update(**{self.f_is_blacklisted: True, self.f_is_whitelisted: False})
            self.message_user(request, f"{updated} address(es) blacklisted.", messages.WARNING)
        else:
            self.message_user(request, "Blacklist/whitelist fields not found.", messages.ERROR)

    def whitelist_selected(self, request, queryset):
        if self.f_is_blacklisted and self.f_is_whitelisted:
            updated = queryset.update(**{self.f_is_blacklisted: False, self.f_is_whitelisted: True})
            self.message_user(request, f"{updated} address(es) whitelisted.", messages.SUCCESS)
        else:
            self.message_user(request, "Blacklist/whitelist fields not found.", messages.ERROR)

    def remove_flags(self, request, queryset):
        if self.f_is_blacklisted and self.f_is_whitelisted:
            updated = queryset.update(**{self.f_is_blacklisted: False, self.f_is_whitelisted: False})
            self.message_user(request, f"{updated} address(es) flags removed.", messages.INFO)
        else:
            self.message_user(request, "Blacklist/whitelist fields not found.", messages.ERROR)

# ===================
# Crypto Wallet Admin
# ===================
@admin.register(CryptoWallet)
class CryptoWalletAdmin(admin.ModelAdmin):
    f_user = pick(CryptoWallet, "user")
    f_ticker = pick(CryptoWallet, "ticker", "symbol", "code", "coin")
    f_balance = pick(CryptoWallet, "balance", "amount")
    f_is_frozen = pick(CryptoWallet, "is_frozen", "frozen")
    f_created = pick(CryptoWallet, "created_at", "created", "timestamp")

    list_display = build_list(f_user, f_ticker, f_balance, f_is_frozen, f_created)
    list_filter = build_list(f_is_frozen, f_ticker)

    sf_user = (
        if_relation(CryptoWallet, "user", "user__email")
        or if_relation(CryptoWallet, "user", "user__username")
        or if_relation(CryptoWallet, "user", "user__phone")
    )

    search_fields = build_list(sf_user)

    actions = ["freeze_selected", "unfreeze_selected"]

    def freeze_selected(self, request, queryset):
        if self.f_is_frozen:
            updated = queryset.update(**{self.f_is_frozen: True})
            self.message_user(request, f"{updated} wallet(s) frozen.", messages.WARNING)
        else:
            self.message_user(request, "No 'is_frozen/frozen' field on CryptoWallet.", messages.ERROR)

    def unfreeze_selected(self, request, queryset):
        if self.f_is_frozen:
            updated = queryset.update(**{self.f_is_frozen: False})
            self.message_user(request, f"{updated} wallet(s) unfrozen.", messages.SUCCESS)
        else:
            self.message_user(request, "No 'is_frozen/frozen' field on CryptoWallet.", messages.ERROR)

# =======================
# Crypto Transaction Admin
# =======================
@admin.register(CryptoTransaction)
class CryptoTransactionAdmin(admin.ModelAdmin):
    f_user = pick(CryptoTransaction, "user")
    f_ticker = pick(CryptoTransaction, "ticker", "symbol", "code", "coin")
    f_amount = pick(CryptoTransaction, "amount", "value")
    f_tx_type = pick(CryptoTransaction, "tx_type", "type", "direction", "action")
    f_status = pick(CryptoTransaction, "status", "state")  # pending/processing/completed/failed/cancelled
    f_review = pick(CryptoTransaction, "review_status", "review")  # approved/rejected/flagged/auto_clear
    f_tx_hash = pick(CryptoTransaction, "tx_hash", "hash", "txid", "reference", "ref")
    f_created = pick(CryptoTransaction, "created_at", "created", "timestamp")

    list_display = build_list(f_user, f_ticker, f_amount, f_tx_type, f_status, f_review, f_tx_hash, f_created)
    list_filter = build_list(f_status, f_review, f_tx_type, f_ticker)

    sf_user = (
        if_relation(CryptoTransaction, "user", "user__email")
        or if_relation(CryptoTransaction, "user", "user__username")
        or if_relation(CryptoTransaction, "user", "user__phone")
    )

    search_fields = build_list(sf_user, f_tx_hash)

    actions = ["approve_selected", "reject_selected", "mark_pending"]

    # Review actions → review_status
    def approve_selected(self, request, queryset):
        if self.f_review:
            updated = queryset.update(**{self.f_review: "approved"})
            self.message_user(request, f"{updated} transaction(s) approved.", messages.SUCCESS)
        else:
            self.message_user(request, "No 'review_status' field on CryptoTransaction.", messages.ERROR)

    def reject_selected(self, request, queryset):
        if self.f_review:
            updated = queryset.update(**{self.f_review: "rejected"})
            self.message_user(request, f"{updated} transaction(s) rejected.", messages.WARNING)
        else:
            self.message_user(request, "No 'review_status' field on CryptoTransaction.", messages.ERROR)

    # Status action → status
    def mark_pending(self, request, queryset):
        if self.f_status:
            updated = queryset.update(**{self.f_status: "pending"})
            self.message_user(request, f"{updated} transaction(s) marked pending.", messages.INFO)
        else:
            self.message_user(request, "No 'status' field on CryptoTransaction.", messages.ERROR)
