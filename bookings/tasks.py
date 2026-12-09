from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from .models import Payment
from .services import check_payment

SWEEP_BATCH_SIZE = 200
# A claimed payment is not picked up again by the sweep for this long, so a slow
# worker does not get the same payment queued several times.
CLAIM_TTL = timedelta(seconds=60)


@shared_task
def poll_pending_payments():
    now = timezone.now()
    with transaction.atomic():
        ids = list(
            Payment.objects.select_for_update(skip_locked=True)
            .filter(status=Payment.Status.PENDING, next_check_at__lte=now)
            .order_by("next_check_at")
            .values_list("pk", flat=True)[:SWEEP_BATCH_SIZE]
        )
        Payment.objects.filter(pk__in=ids).update(next_check_at=now + CLAIM_TTL)

    for pk in ids:
        check_payment_status.delay(pk)
    return len(ids)


@shared_task
def check_payment_status(payment_id):
    payment = check_payment(payment_id)
    return payment.status if payment else None
