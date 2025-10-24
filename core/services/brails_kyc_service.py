# core/services/brails_kyc_service.py
from typing import Tuple, Dict, Any

BRAILS_KYC_STATUS_MAP = {
    "approved": "verified",
    "rejected": "rejected",
    "pending": "pending",
    "resubmit": "needs_more_info",
}

def start_kyc(user, form_data: Dict[str, Any]) -> Tuple[str, str]:
    """
    Call Brails to create a KYC session.
    Return (reference, redirect_url) for the Flutter app to open.
    """
    # TODO: real HTTP call to Brails
    reference = f"BR-{user.id}-KYC"
    redirect_url = f"https://brails.example/kyc/{reference}"
    return reference, redirect_url

def normalize_status(provider_status: str) -> str:
    return BRAILS_KYC_STATUS_MAP.get(provider_status.lower(), "pending")
