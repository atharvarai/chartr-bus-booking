from dataclasses import dataclass

from .models import Fare, Route, Stop


class InvalidJourney(Exception):
    pass


@dataclass(frozen=True)
class Journey:
    route: Route
    is_ac: bool
    boarding: Stop
    destination: Stop
    fare_paise: int


def quote_journey(route_id, boarding_sequence, destination_sequence, is_ac):
    """Validate a journey against the imported network and price it."""
    route = Route.objects.filter(pk=route_id, is_active=True).first()
    if route is None:
        raise InvalidJourney("Route not found.")

    if boarding_sequence >= destination_sequence:
        raise InvalidJourney("Destination must come after the boarding stop on this route.")

    stops = {
        s.sequence: s
        for s in route.stops.filter(sequence__in=(boarding_sequence, destination_sequence))
    }
    boarding = stops.get(boarding_sequence)
    destination = stops.get(destination_sequence)
    if boarding is None or destination is None:
        raise InvalidJourney("Stop is not on this route.")

    fare = Fare.objects.filter(
        route=route,
        is_ac=is_ac,
        boarding_sequence=boarding_sequence,
        destination_sequence=destination_sequence,
    ).first()
    if fare is None:
        raise InvalidJourney("No fare is published for this journey.")

    return Journey(
        route=route,
        is_ac=is_ac,
        boarding=boarding,
        destination=destination,
        fare_paise=fare.amount_paise,
    )
