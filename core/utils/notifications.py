from django.core.mail import send_mail
from django.conf import settings
from django.contrib.auth import get_user_model

User = get_user_model()

# -----------------------------
# 🔹 Core Communication Methods
# -----------------------------

def send_email_to_user(user, subject, message):
    if not user.email:
        return

    full_subject = f"{subject} - Osvan"
    send_mail(
        full_subject,
        message,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@osvan.africa"),
        recipient_list=[user.email],
        fail_silently=True,
    )


def send_email_to_admin(subject, message):
    admin_email = getattr(settings, "ADMIN_EMAIL", "admin@osvan.africa")
    send_mail(
        subject,
        message,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@osvan.africa"),
        recipient_list=[admin_email],
        fail_silently=True,
    )


def send_fcm_to_user(user, message):
    # Replace with Firebase or OneSignal SDK
    print(f"[FCM] To {user.email or user.id}: {message}")


def send_sms_to_user(phone, message):
    # Replace with real SMS integration like Termii or Africa's Talking
    print(f"[SMS] To {phone}: {message}")


# -----------------------------
# 🔹 Transactional Notifications
# -----------------------------

def notify_transfer_success(user, amount, currency, to_name):
    message = f"You have successfully sent {currency} {amount} to {to_name}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Transfer Successful", message)


def notify_transfer_failed(user, reason="Transfer failed"):
    message = f"{reason}. Please try again or contact support."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Transfer Failed", message)


def notify_card_funded(user, amount, currency):
    message = f"Your card has been funded with {currency} {amount}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Card Funded", message)


def notify_card_deducted(user, amount, currency, merchant=None):
    merchant_info = f" at {merchant}" if merchant else ""
    message = f"{currency} {amount} was deducted from your card{merchant_info}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Card Debit Alert", message)


def notify_card_failed(user, reason="Card transaction failed"):
    message = f"{reason}. Please review your balance or contact support."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Card Transaction Failed", message)


def notify_bill_payment(user, service, amount, currency):
    message = f"You paid {currency} {amount} for {service}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Bill Payment Successful", message)


def notify_wallet_funded(user, amount, currency, method="bank"):
    message = f"Your wallet has been funded with {currency} {amount} via {method}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Wallet Funded", message)


def notify_wallet_deducted(user, amount, currency, action="Transaction"):
    message = f"{currency} {amount} was deducted from your wallet for {action}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, f"{action} Alert", message)


def notify_crypto_sent(user, amount, coin, address):
    message = f"You sent {amount} {coin} to {address}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Crypto Sent", message)


def notify_crypto_received(user, amount, coin, sender=None):
    sender_info = f" from {sender}" if sender else ""
    message = f"You received {amount} {coin}{sender_info}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Crypto Received", message)


def notify_conversion(user, from_amount, from_currency, to_amount, to_currency):
    message = f"You converted {from_currency} {from_amount} to {to_currency} {to_amount}."
    send_fcm_to_user(user, message)
    send_email_to_user(user, "Currency Conversion", message)


# -----------------------------
# 🔹 Broadcast & Admin Messaging
# -----------------------------

def broadcast_message(subject, message, users=None, send_email=True, send_fcm=True):
    """
    Send an announcement or update to all (or selected) users.

    Params:
    - subject: Email subject
    - message: Main message content
    - users: Queryset or list of users (optional)
    - send_email: Send via email
    - send_fcm: Send via FCM/push
    """
    if users is None:
        users = User.objects.filter(is_active=True).exclude(email="")

    for user in users:
        if send_fcm:
            send_fcm_to_user(user, message)
        if send_email:
            send_email_to_user(user, subject, message)


def notify_downtime_notice():
    subject = "Scheduled Downtime Notification"
    message = (
        "We will be performing scheduled maintenance on our platform. "
        "Some services may be temporarily unavailable. "
        "We apologize for the inconvenience and appreciate your patience."
    )
    broadcast_message(subject, message)
