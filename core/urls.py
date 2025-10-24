from django.urls import path
from django.http import JsonResponse
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from core.api.auth import EmailOrUsernameTokenObtainPairView
from core.api.views import (
    WalletListView,
    WalletCreateView,
    WalletAddMoneyView,
    TransactionListView,
    VirtualAccountView,  # ← NEW
)


def health(request):
    return JsonResponse({"ok": True})


urlpatterns = [
    # Auth (SimpleJWT)
    path("token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("token/login/", EmailOrUsernameTokenObtainPairView.as_view(), name="token_login"),

    # Health
    path("health/", health, name="api_health"),

    # Wallets
    path("wallets/", WalletListView.as_view(), name="wallet_list"),
    path("wallets/create/", WalletCreateView.as_view(), name="wallet_create"),
    path("wallets/<int:pk>/add_money/", WalletAddMoneyView.as_view(), name="wallet_add_money"),

    # Virtual Account (Nigeria)
    path("wallets/virtual-account/", VirtualAccountView.as_view(), name="wallet_virtual_account"),

    # Transactions
    path("transactions/", TransactionListView.as_view(), name="transaction_list"),
]

