from rest_framework import serializers

from .models import Route, Stop


class StopSerializer(serializers.ModelSerializer):
    class Meta:
        model = Stop
        fields = ("sequence", "code", "name", "latitude", "longitude")


class RouteSerializer(serializers.ModelSerializer):
    num_stops = serializers.IntegerField(read_only=True)

    class Meta:
        model = Route
        fields = ("id", "code", "agency", "num_stops")


class RouteDetailSerializer(RouteSerializer):
    stops = StopSerializer(many=True, read_only=True)

    class Meta(RouteSerializer.Meta):
        fields = RouteSerializer.Meta.fields + ("stops",)


class JourneySerializer(serializers.Serializer):
    """Shared input for fare quotes and bookings."""

    boarding_sequence = serializers.IntegerField(min_value=0)
    destination_sequence = serializers.IntegerField(min_value=0)
    is_ac = serializers.BooleanField(default=False)


class FareQuoteSerializer(serializers.Serializer):
    route_id = serializers.IntegerField(source="route.id")
    route_code = serializers.CharField(source="route.code")
    is_ac = serializers.BooleanField()
    boarding_stop = StopSerializer(source="boarding")
    destination_stop = StopSerializer(source="destination")
    amount_paise = serializers.IntegerField(source="fare_paise")
    currency = serializers.SerializerMethodField()

    def get_currency(self, obj):
        return "INR"
