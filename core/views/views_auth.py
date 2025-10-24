from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions
from rest_framework_simplejwt.tokens import RefreshToken
import logging, traceback

log = logging.getLogger("auth.token")

class EmailLoginTokenView(APIView):
    permission_classes = (permissions.AllowAny,)

    def post(self, request, *args, **kwargs):
        try:
            data = request.data or {}
            email = (data.get("email") or "").strip()
            username = (data.get("username") or "").strip()
            password = data.get("password")

            if not password:
                return Response({"detail": "password is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not email and not username:
                return Response({"detail": "email or username is required"}, status=status.HTTP_400_BAD_REQUEST)

            login_id = email or username
            User = get_user_model()
            user = User.objects.filter(Q(email__iexact=login_id) | Q(username__iexact=login_id)).first()

            if not user or not user.check_password(password):
                return Response({"detail": "Invalid email/username or password"}, status=status.HTTP_401_UNAUTHORIZED)

            if getattr(user, "is_active", True) is False:
                return Response({"detail": "User is inactive"}, status=status.HTTP_403_FORBIDDEN)

            # Log a tiny bit of context (safe)
            log.info("Issuing tokens for user_id=%s active=%s", getattr(user, "pk", None), getattr(user, "is_active", None))

            refresh = RefreshToken.for_user(user)
            return Response({"refresh": str(refresh), "access": str(refresh.access_token)}, status=status.HTTP_200_OK)

        except Exception as e:
            # IMPORTANT: this bypasses your global error wrapper so we can see the real issue
            log.exception("Token view crashed: %s", e)
            return Response({"detail": f"{type(e).__name__}: {e}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
