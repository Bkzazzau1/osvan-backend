# core/signals.py
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth import get_user_model
from django.apps import apps

User = get_user_model()
UserProfile = apps.get_model("core", "UserProfile")
Wallet = apps.get_model("core", "Wallet")

@receiver(post_save, sender=User)
def ensure_profile_and_wallet(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)
        Wallet.objects.get_or_create(user=instance, currency_code="NGN", defaults={"balance": 0})
