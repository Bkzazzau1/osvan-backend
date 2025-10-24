# core/services/brails_meta_service.py
from __future__ import annotations
from typing import Dict, List

# ✅ Static bootstrap (replace with live API call later)
# currency, min, max, supported methods
BRAILS_PAYOUT_COUNTRIES: Dict[str, dict] = {
    "NG": {"country": "Nigeria", "currency": "NGN", "min": 500, "max": 20_000_000, "methods": ["Bank Transfer"]},
    "GH": {"country": "Ghana", "currency": "GHS", "min": 20, "max": 300_000, "methods": ["Mobile Money", "Bank Transfer"]},
    "KE": {"country": "Kenya", "currency": "KES", "min": 20, "max": 150_000, "methods": ["Mobile Money", "Bank Transfer"]},
    "UG": {"country": "Uganda", "currency": "UGX", "min": 5_000, "max": 1_000_000, "methods": ["Mobile Money", "Bank Transfer"]},
    "BJ": {"country": "Benin", "currency": "XOF", "min": 200, "max": 1_000_000, "methods": ["Mobile Money"]},
    "TG": {"country": "Togo", "currency": "XOF", "min": 200, "max": 1_000_000, "methods": ["Mobile Money"]},
    "SN": {"country": "Senegal", "currency": "XOF", "min": 100, "max": 1_500_000, "methods": ["Mobile Money"]},
    "CI": {"country": "Côte d’Ivoire", "currency": "XOF", "min": 500, "max": 2_000_000, "methods": ["Mobile Money"]},
    "CM": {"country": "Cameroon", "currency": "XAF", "min": 200, "max": 1_000_000, "methods": ["Mobile Money"]},
    "BF": {"country": "Burkina Faso", "currency": "XOF", "min": 500, "max": 1_000_000, "methods": ["Mobile Money"]},
    "RW": {"country": "Rwanda", "currency": "RWF", "min": 20, "max": 300_000, "methods": ["Mobile Money"]},
    "GB": {"country": "United Kingdom", "currency": "GBP", "min": 1, "max": 10_000, "methods": ["Bank Transfer"]},
    "US": {"country": "United States", "currency": "USD", "min": 1, "max": 100_000, "methods": ["Bank Transfer"]},
    # add more as needed...
}

# Required fields per method/country for beneficiary collection
# Use this to render Flutter forms dynamically
BENEFICIARY_SCHEMAS: Dict[str, Dict[str, List[dict]]] = {
    "NG": {
        "Bank Transfer": [
            {"key": "account_name", "label": "Account Name", "type": "text", "required": True},
            {"key": "account_number", "label": "Account Number", "type": "text", "required": True},
            {"key": "bank_name", "label": "Bank Name", "type": "select", "required": True, "options": [
                "Providus Bank", "Access Bank", "GTBank", "UBA", "Zenith Bank"
            ]},
            {"key": "narration", "label": "Narration", "type": "text", "required": False},
        ],
    },
    "GH": {
        "Mobile Money": [
            {"key": "full_name", "label": "Full Name", "type": "text", "required": True},
            {"key": "mobile_number", "label": "Mobile Number", "type": "phone", "required": True},
            {"key": "provider", "label": "Provider", "type": "select", "required": True, "options": [
                "MTN", "AirtelTigo", "Vodafone"
            ]},
            {"key": "narration", "label": "Narration", "type": "text", "required": False},
        ],
        "Bank Transfer": [
            {"key": "account_name", "label": "Account Name", "type": "text", "required": True},
            {"key": "account_number", "label": "Account Number/IBAN", "type": "text", "required": True},
            {"key": "bank_name", "label": "Bank Name", "type": "text", "required": True},
            {"key": "narration", "label": "Narration", "type": "text", "required": False},
        ],
    },
    "KE": {
        "Mobile Money": [
            {"key": "full_name", "label": "Full Name", "type": "text", "required": True},
            {"key": "mobile_number", "label": "M‑Pesa Number", "type": "phone", "required": True},
            {"key": "provider", "label": "Provider", "type": "select", "required": True, "options": ["M‑Pesa"]},
            {"key": "narration", "label": "Narration", "type": "text", "required": False},
        ],
    },
    "UG": {
        "Mobile Money": [
            {"key": "full_name", "label": "Full Name", "type": "text", "required": True},
            {"key": "mobile_number", "label": "Mobile Number", "type": "phone", "required": True},
            {"key": "provider", "label": "Provider", "type": "select", "required": True, "options": ["MTN", "Airtel"]},
            {"key": "narration", "label": "Narration", "type": "text", "required": False},
        ],
    },
    "US": {
        "Bank Transfer": [
            {"key": "account_name", "label": "Account Name", "type": "text", "required": True},
            {"key": "account_number", "label": "Account Number", "type": "text", "required": True},
            {"key": "routing_number", "label": "Routing Number", "type": "text", "required": True},
            {"key": "narration", "label": "Memo", "type": "text", "required": False},
        ],
    },
    "GB": {
        "Bank Transfer": [
            {"key": "account_name", "label": "Account Name", "type": "text", "required": True},
            {"key": "account_number", "label": "Account Number", "type": "text", "required": True},
            {"key": "sort_code", "label": "Sort Code", "type": "text", "required": True},
            {"key": "narration", "label": "Reference", "type": "text", "required": False},
        ],
    },
}

def list_payout_countries():
    return [{"code": code, **meta} for code, meta in BRAILS_PAYOUT_COUNTRIES.items()]

def get_beneficiary_schema(country_code: str, method: str):
    country_code = (country_code or "").upper()
    return BENEFICIARY_SCHEMAS.get(country_code, {}).get(method, [])
