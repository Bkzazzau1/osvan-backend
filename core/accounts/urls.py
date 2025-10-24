# core/accounts/urls.py
from django.urls import path
from .views import (
    RegisterView, LoginView, RefreshView,
    ProfileView, MeView,
    LogoutView, LogoutAllView,
    KYCUploadView, KYCStatusView,
    forgot_password, reset_password,
)

# Optional but recommended for namespacing: include as include("core.accounts.urls", namespace="accounts")
app_name = "accounts"

urlpatterns = [
    # --- Auth ---
    path("auth/register", RegisterView.as_view(), name="auth_register"),
    path("auth/login", LoginView.as_view(), name="auth_login"),
    path("auth/refresh", RefreshView.as_view(), name="auth_refresh"),
    path("auth/logout", LogoutView.as_view(), name="auth_logout"),
    path("auth/logout-all", LogoutAllView.as_view(), name="auth_logout_all"),
    path("auth/forgot-password", forgot_password, name="auth_forgot_password"),
    path("auth/reset-password", reset_password, name="auth_reset_password"),

    # --- Me & Profile ---
    path("me", MeView.as_view(), name="me"),
    path("profile", ProfileView.as_view(), name="profile"),

    # --- KYC ---
    path("kyc/upload", KYCUploadView.as_view(), name="kyc_upload"),
    path("kyc/status", KYCStatusView.as_view(), name="kyc_status"),
]
