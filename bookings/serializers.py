from rest_framework import serializers

from transit.serializers import JourneySerializer

from .models import Booking, Payment


class BookingCreateSerializer(JourneySerializer):
    route_id = serializers.IntegerField()


class PayRequestSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=["upi"], default="upi")


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = (
            "status",
            "method",
            "amount_paise",
            "provider_reference",
            "transaction_id",
            "last_checked_at",
            "resolved_at",
        )


class BookedStopSerializer(serializers.Serializer):
    sequence = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class BookingSerializer(serializers.ModelSerializer):
    route = serializers.SerializerMethodField()
    boarding_stop = BookedStopSerializer()
    destination_stop = BookedStopSerializer()
    currency = serializers.SerializerMethodField()
    payment = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = (
            "reference",
            "status",
            "route",
            "is_ac",
            "boarding_stop",
            "destination_stop",
            "fare_paise",
            "currency",
            "payment",
            "confirmed_at",
            "created_at",
        )

    def get_route(self, obj):
        return {"id": obj.route_id, "code": obj.route.code}

    def get_currency(self, obj):
        return "INR"

    def get_payment(self, obj):
        payment = getattr(obj, "payment", None)
        return PaymentSerializer(payment).data if payment else None
