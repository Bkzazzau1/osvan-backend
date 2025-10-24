from rest_framework import viewsets, permissions
from rest_framework.response import Response
from rest_framework.decorators import action

from core.models import UserProfile
from core.serializers import UserProfileSerializer


class UserProfileViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def get_profile(self, request):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        return profile

    def list(self, request):
        profile = self.get_profile(request)
        serializer = UserProfileSerializer(profile)
        return Response(serializer.data)

    def update(self, request):
        profile = self.get_profile(request)
        serializer = UserProfileSerializer(profile, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=400)

    @action(detail=False, methods=["post"])
    def change_pin(self, request):
        new_pin = request.data.get("new_pin")
        if not new_pin or len(new_pin) != 4:
            return Response({"detail": "PIN must be 4 digits"}, status=400)
        profile = self.get_profile(request)
        profile.pin = new_pin
        profile.save()
        return Response({"detail": "PIN changed successfully"})

    @action(detail=False, methods=["post"])
    def set_limits(self, request):
        profile = self.get_profile(request)
        profile.daily_limit = request.data.get("daily_limit", 0)
        profile.monthly_limit = request.data.get("monthly_limit", 0)
        profile.save()
        return Response({"detail": "Limits updated"})
