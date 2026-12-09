from django.db.models import Count, Q
from rest_framework import generics
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Route, Stop
from .serializers import FareQuoteSerializer, JourneySerializer, RouteDetailSerializer, RouteSerializer
from .services import InvalidJourney, quote_journey


class RouteListView(generics.ListAPIView):
    """GET /api/routes/?search=<route code>&stop=<stop name or code>"""

    permission_classes = [AllowAny]
    serializer_class = RouteSerializer

    def get_queryset(self):
        qs = Route.objects.filter(is_active=True).annotate(num_stops=Count("stops")).order_by("code")
        search = self.request.query_params.get("search")
        stop = self.request.query_params.get("stop")
        if search:
            qs = qs.filter(code__icontains=search)
        if stop:
            matching = Stop.objects.filter(Q(name__icontains=stop) | Q(code__iexact=stop))
            qs = qs.filter(id__in=matching.values("route_id"))
        return qs


class RouteDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = RouteDetailSerializer

    def get_queryset(self):
        return (
            Route.objects.filter(is_active=True)
            .annotate(num_stops=Count("stops"))
            .prefetch_related("stops")
        )


class FareView(APIView):
    """GET /api/routes/<id>/fare/?boarding_sequence=0&destination_sequence=5&is_ac=false"""

    permission_classes = [AllowAny]

    def get(self, request, pk):
        params = JourneySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        try:
            journey = quote_journey(route_id=pk, **params.validated_data)
        except InvalidJourney as exc:
            raise ValidationError({"detail": str(exc)})
        return Response(FareQuoteSerializer(journey).data)
