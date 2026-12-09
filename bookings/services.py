import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .gateway import PaymentError, PaymentGateway
from .models import Booking, Payment

logger = logging.getLogger(__name__)


class BookingNotPayable(Exception):
    pass


def create_booking(passenger, journey):
    return Booking.objects.create(
        passenger=passenger,
        route=journey.route,
        is_ac=journey.is_ac,
        boarding_stop=journey.boarding,
        destination_stop=journey.destination,
        fare_paise=journey.fare_paise,
    )


def start_payment(booking, payment_method="upi", gateway=None):
    """Initiate the payment and submit a transaction for a pending booking.

    Every provider call here is idempotent on the provider side (same booking id ->
    same payment reference, same reference -> same transaction), so a retry after a
    partial failure, or two concurrent requests, converge on the same transaction.
    """
    if booking.status != Booking.Status.PENDING:
        raise BookingNotPayable(f"Booking is already {booking.status}.")

    payment = _get_or_create_payment(booking, payment_method)
    if payment.transaction_id:
        return payment

    gateway = gateway or PaymentGateway()
    try:
        if not payment.provider_reference:
            data = gateway.initiate_payment(
                booking_id=booking.reference,
                route_code=booking.route.code,
                boarding_stop_code=booking.boarding_stop.code,
                destination_stop_code=booking.destination_stop.code,
                amount_paise=payment.amount_paise,
            )
            if data.get("amount_paise") != payment.amount_paise:
                raise PaymentError(
                    f"Provider recorded {data.get('amount_paise')} paise, expected {payment.amount_paise}"
                )
            payment.provider_reference = data["payment_reference"]
            payment.save(update_fields=["provider_reference", "updated_at"])

        data = gateway.submit_transaction(payment.provider_reference, payment.method)
    except PaymentError as exc:
        payment.last_error = str(exc)
        payment.save(update_fields=["last_error", "updated_at"])
        raise

    payment.transaction_id = data["transaction_id"]
    payment.status = Payment.Status.PENDING
    payment.next_check_at = timezone.now() + timedelta(seconds=settings.PAYMENT_POLL_MIN_DELAY)
    payment.last_error = ""
    payment.save(
        update_fields=["transaction_id", "status", "next_check_at", "last_error", "updated_at"]
    )

    # A repeated submission returns the existing transaction, which may already be final.
    return apply_transaction_status(payment.pk, data.get("status"))


def _get_or_create_payment(booking, payment_method):
    defaults = {"amount_paise": booking.fare_paise, "method": payment_method}
    try:
        payment, _ = Payment.objects.get_or_create(booking=booking, defaults=defaults)
    except IntegrityError:
        payment = Payment.objects.get(booking=booking)
    return payment


@transaction.atomic
def apply_transaction_status(payment_id, provider_status):
    """Record the provider's latest status. Only a pending payment can move, so
    duplicate or late status checks are no-ops."""
    payment = Payment.objects.select_for_update().select_related("booking").get(pk=payment_id)
    if payment.status != Payment.Status.PENDING:
        return payment

    now = timezone.now()
    booking = payment.booking

    if provider_status == "succeeded":
        payment.status = Payment.Status.SUCCEEDED
        booking.status = Booking.Status.CONFIRMED
        booking.confirmed_at = now
    elif provider_status == "failed":
        payment.status = Payment.Status.FAILED
        booking.status = Booking.Status.FAILED
    else:
        if provider_status != "pending":
            logger.warning("payment %s: unexpected provider status %r", payment.pk, provider_status)
        return payment

    payment.resolved_at = now
    payment.next_check_at = None
    payment.save(update_fields=["status", "resolved_at", "next_check_at", "updated_at"])
    booking.save(update_fields=["status", "confirmed_at", "updated_at"])
    logger.info("booking %s: payment %s", booking.reference, payment.status)
    return payment


def next_check_delay(check_count):
    delay = settings.PAYMENT_POLL_MIN_DELAY * (2 ** min(check_count, 10))
    return timedelta(seconds=min(delay, settings.PAYMENT_POLL_MAX_DELAY))


def check_payment(payment_id, gateway=None):
    payment = Payment.objects.filter(pk=payment_id, status=Payment.Status.PENDING).first()
    if payment is None:
        return None

    gateway = gateway or PaymentGateway()
    now = timezone.now()
    payment.check_count += 1
    payment.last_checked_at = now
    payment.next_check_at = now + next_check_delay(payment.check_count)

    try:
        data = gateway.get_transaction(payment.transaction_id)
    except PaymentError as exc:
        logger.warning("payment %s: status check failed: %s", payment.pk, exc)
        payment.last_error = str(exc)
        payment.save(
            update_fields=["check_count", "last_checked_at", "next_check_at", "last_error", "updated_at"]
        )
        return payment

    payment.last_error = ""
    payment.save(
        update_fields=["check_count", "last_checked_at", "next_check_at", "last_error", "updated_at"]
    )
    return apply_transaction_status(payment.pk, data.get("status"))
