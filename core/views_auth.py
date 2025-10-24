from __future__ import annotations

from django.contrib.auth import get_user_model, authenticate
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.tokens import RefreshToken

class EmailLoginTokenView(APIView):
    """
    POST /api/token/
    Body: {"email": "...", "password": "..."}
    Response: {"refresh": "...", "access": "..."}
    """
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        data = request.data or {}
        email = (data.get("email") or "").strip().lower()
        password = data.get("password")

        if not email or not password:
            return Response({"detail": "Email and password are required"}, status=status.HTTP_400_BAD_REQUEST)

        User = get_user_model()
        try:
            u = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            return Response({"detail": "No active account found with the given credentials"}, status=status.HTTP_401_UNAUTHORIZED)

        username_field = getattr(User, "USERNAME_FIELD", "username")
        login_name = getattr(u, username_field, None)
        if not login_name or not getattr(u, "is_active", True):
            return Response({"detail": "No active account found with the given credentials"}, status=status.HTTP_401_UNAUTHORIZED)

        user = authenticate(request, **{username_field: login_name, "password": password})
        if user is None or not getattr(user, "is_active", True):
            return Response({"detail": "No active account found with the given credentials"}, status=status.HTTP_401_UNAUTHORIZED)

        rf = RefreshToken.for_user(user)
        return Response({"refresh": str(rf), "access": str(rf.access_token)}, status=status.HTTP_200_OK)
