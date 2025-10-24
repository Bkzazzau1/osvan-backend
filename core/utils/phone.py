# core/utils/phone.py
import phonenumbers

def normalize_phone(raw: str, default_region: str = "NG") -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    num = phonenumbers.parse(raw, default_region)
    if not phonenumbers.is_valid_number(num):
        raise ValueError("Invalid phone number")
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
