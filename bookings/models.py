import secrets

from django.conf import settings
from django.db import models

from transit.models import Route, Stop

REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_reference():
    return "BK-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(10))


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        CONFIRMED = "confirmed"
        FAILED = "failed"

    reference = models.CharField(max_length=20, unique=True, default=generate_reference, editable=False)
    passenger = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bookings"
    )
    route = models.ForeignKey(Route, on_delete=models.PROTECT, related_name="+")
    is_ac = models.BooleanField()
    boarding_stop = models.ForeignKey(Stop, on_delete=models.PROTECT, related_name="+")
    destination_stop = models.ForeignKey(Stop, on_delete=models.PROTECT, related_name="+")
    fare_paise = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=("passenger", "-created_at"))]

    def __str__(self):
        return self.reference


class Payment(models.Model):
    class Status(models.TextChoices):
        CREATED = "created"  # row exists, provider not reached yet (or the call failed)
        PENDING = "pending"  # transaction submitted, waiting on the provider
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="payment")
    amount_paise = models.PositiveIntegerField()
    method = models.CharField(max_length=16, default="upi")
    provider_reference = models.CharField(max_length=64, blank=True)
    transaction_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATED)

    check_count = models.PositiveIntegerField(default=0)
    next_check_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("status", "next_check_at"))]

    def __str__(self):
        return f"{self.booking.reference} {self.status}"
