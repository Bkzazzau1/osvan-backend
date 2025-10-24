from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from core.models import CollectionLog
import uuid

class CollectionDetailsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        country = request.query_params.get("country")
        if not country:
            return Response({"status": "error", "message": "Country is required."}, status=400)

        supported = {
            "Kenya": {
                "provider": "M-Pesa",
                "receiver_type": "paybill",
                "receiver_value": "247247",
            },
            "Uganda": {
                "provider": "MTN Uganda",
                "receiver_type": "mobile_number",
                "receiver_value": "+256700123456",
            }
        }

        if country not in supported:
            return Response({
                "status": "coming_soon",
                "message": f"Funding for {country} will be available soon."
            }, status=400)

        # Generate unique reference ID
        reference_id = f"{request.user.id}-{uuid.uuid4().hex[:10]}"

        # Optional: save to log
        CollectionLog.objects.create(
            user=request.user,
            country=country,
            provider=supported[country]["provider"],
            reference=reference_id,
            status="pending"
        )

        return Response({
            "status": "available",
            "provider": supported[country]["provider"],
            "receiver_type": supported[country]["receiver_type"],
            "receiver_value": supported[country]["receiver_value"],
            "reference": reference_id
        })
