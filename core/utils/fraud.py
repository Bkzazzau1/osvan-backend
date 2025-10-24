from datetime import timedelta
from django.utils.timezone import now
from core.models import CollectionLog

def check_suspicious_collection(user, amount_usd, sender, country, phone):
    suspicious = False
    reason = None

    # Rule 1: Large amount in single deposit
    if amount_usd > 9000:
        suspicious = True
        reason = "Single deposit > $9,000"

    # Rule 2: Too many deposits today
    recent_count = CollectionLog.objects.filter(
        user=user, received_at__gte=now() - timedelta(minutes=5)
    ).count()
    if recent_count >= 3:
        suspicious = True
        reason = "3+ deposits within 5 minutes"

    # Rule 3: New user with high deposit
    account_age_days = (now() - user.date_joined).days
    if account_age_days < 3 and amount_usd > 2000:
        suspicious = True
        reason = "New account with high deposit"

    # Rule 4: Repeated sender phone
    same_sender = CollectionLog.objects.filter(phone=phone).exclude(user=user).count()
    if same_sender >= 3:
        suspicious = True
        reason = "Sender used across multiple accounts"

    return suspicious, reason
