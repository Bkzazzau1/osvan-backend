# core/views/kyc_views.py
from django.utils.timezone import now
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.db import transaction
from core.models import UserProfile, KYCVerification
from core.services.brails_kyc_service import start_kyc, normalize_status

class KYCStartView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        user = request.user
        form_data = request.data or {}
        ref, url = start_kyc(user, form_data)

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.kyc_status = "pending"
        profile.kyc_provider = "brails"
        profile.kyc_reference = ref
        profile.save(update_fields=["kyc_status", "kyc_provider", "kyc_reference"])

        KYCVerification.objects.update_or_create(
            reference=ref,
            defaults={"user": user, "status": "pending", "provider": "brails"}
        )
        return Response({"reference": ref, "redirect_url": url}, status=200)

class KYCStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile = UserProfile.objects.get(user=request.user)
        return Response({
            "kyc_status": profile.kyc_status,
            "kyc_provider": profile.kyc_provider,
            "kyc_level": profile.kyc_level,
            "kyc_verified_at": profile.kyc_verified_at,
        })

class BrailsKYCWebhookView(APIView):
    permission_classes = [AllowAny]  # validate via signature/secret!

    @transaction.atomic
    def post(self, request):
        payload = request.data
        # TODO: verify HMAC signature from Brails header before proceeding

        ref = payload.get("reference")
        provider_status = payload.get("status")
        level = payload.get("level")

        try:
            kyc = KYCVerification.objects.select_related("user").get(reference=ref)
        except KYCVerification.DoesNotExist:
            return Response({"detail": "unknown reference"}, status=404)

        normalized = normalize_status(provider_status)
        kyc.status = normalized
        kyc.level = level
        kyc.raw_payload = payload
        kyc.save()

        profile, _ = UserProfile.objects.get_or_create(user=kyc.user)
        profile.kyc_status = normalized
        profile.kyc_level = level
        profile.kyc_provider = "brails"
        if normalized == "verified":
            profile.kyc_verified_at = now()
        profile.save()

        return Response({"ok": True}, status=200)
