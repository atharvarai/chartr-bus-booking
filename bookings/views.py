import logging

from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from transit.services import InvalidJourney, quote_journey

from .gateway import PaymentError
from .models import Booking
from .serializers import BookingCreateSerializer, BookingSerializer, PayRequestSerializer
from .services import BookingNotPayable, create_booking, start_payment

logger = logging.getLogger(__name__)


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"


class PaymentProviderError(APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = "Payment provider is unavailable. Please retry."
    default_code = "payment_provider_error"


class BookingViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = BookingSerializer
    lookup_field = "reference"

    def get_queryset(self):
        return (
            Booking.objects.filter(passenger=self.request.user)
            .select_related("route", "boarding_stop", "destination_stop", "payment")
        )

    def create(self, request):
        params = BookingCreateSerializer(data=request.data)
        params.is_valid(raise_exception=True)
        try:
            journey = quote_journey(**params.validated_data)
        except InvalidJourney as exc:
            raise ValidationError({"detail": str(exc)})

        booking = create_booking(request.user, journey)
        return Response(BookingSerializer(booking).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def pay(self, request, reference=None):
        booking = self.get_object()
        params = PayRequestSerializer(data=request.data)
        params.is_valid(raise_exception=True)

        try:
            start_payment(booking, params.validated_data["payment_method"])
        except BookingNotPayable as exc:
            raise Conflict(str(exc))
        except PaymentError:
            logger.exception("booking %s: payment start failed", booking.reference)
            raise PaymentProviderError()

        booking = self.get_queryset().get(pk=booking.pk)
        return Response(BookingSerializer(booking).data, status=status.HTTP_202_ACCEPTED)
