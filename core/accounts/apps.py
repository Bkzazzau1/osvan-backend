# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false

# File: accounts/apps.py
from django.apps import AppConfig
from django.db.models.signals import post_save
from django.contrib.auth import get_user_model




class AccountsConfig(AppConfig):
	default_auto_field = "django.db.models.BigAutoField"
	name = "accounts"

	def ready(self):
		# Inline signal to auto-create a UserProfile for every new user
		from .models import UserProfile  # noqa: WPS433

		User = get_user_model()

		def _create_profile(sender, instance, created, **kwargs):  # noqa: WPS430
			if created:
				UserProfile.objects.get_or_create(user=instance)

		post_save.connect(_create_profile, sender=User, dispatch_uid="accounts.user.create_profile")

