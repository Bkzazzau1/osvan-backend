# core/views/system_views.py
from django.conf import settings
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

class HealthView(APIView):
    permission_classes = [AllowAny]
    def get(self, request):
        return Response({"status": "ok"})

class VersionView(APIView):
    permission_classes = [AllowAny]
    def get(self, request):
        env = getattr(settings, "DJANGO_ENV", "dev")
        return Response({"version": "v1", "env": env})
