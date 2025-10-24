# core/models_otp.py  (keep separate or place at bottom of core/models.py)
from __future__ import annotations
from django.db import models
from django.utils import timezone

class OTP(models.Model):
    PURPOSES = [
        ("registration", "registration"),
        ("login", "login"),
        ("reset", "reset"),
    ]
    phone = models.CharField(max_length=32, db_index=True)
    purpose = models.CharField(max_length=16, choices=PURPOSES)
    code_hash = models.CharField(max_length=256)
    expires_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_expired(self) -> bool:
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"{self.phone} {self.purpose} ({self.created_at:%Y-%m-%d %H:%M})"
