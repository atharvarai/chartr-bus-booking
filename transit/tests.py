import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APITestCase

from .models import Fare, Route, Stop
from .services import InvalidJourney, quote_journey


def make_route(route_id=100, code="100UP", stops=("A", "B", "C", "D")):
    route = Route.objects.create(id=route_id, code=code, agency="DTC")
    for seq, stop in enumerate(stops):
        Stop.objects.create(
            route=route, sequence=seq, code=f"STOP_{stop}", name=f"Stop {stop}",
            latitude="28.6", longitude="77.2",
        )
    for start in range(len(stops)):
        for end in range(start + 1, len(stops)):
            hops = end - start
            Fare.objects.create(route=route, is_ac=False, boarding_sequence=start,
                                destination_sequence=end, amount_paise=500 * hops)
            Fare.objects.create(route=route, is_ac=True, boarding_sequence=start,
                                destination_sequence=end, amount_paise=1000 * hops)
    return route


class QuoteJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.route = make_route()

    def test_prices_forward_journey(self):
        journey = quote_journey(self.route.id, 0, 2, is_ac=False)
        self.assertEqual(journey.fare_paise, 1000)
        self.assertEqual(journey.boarding.code, "STOP_A")
        self.assertEqual(journey.destination.code, "STOP_C")

        self.assertEqual(quote_journey(self.route.id, 0, 2, is_ac=True).fare_paise, 2000)

    def test_rejects_invalid_journeys(self):
        cases = [
            (999, 0, 1),  # unknown route
            (self.route.id, 2, 1),  # backwards
            (self.route.id, 1, 1),  # same stop
            (self.route.id, 0, 9),  # stop not on route
        ]
        for route_id, start, end in cases:
            with self.subTest(route_id=route_id, start=start, end=end):
                with self.assertRaises(InvalidJourney):
                    quote_journey(route_id, start, end, is_ac=False)

    def test_inactive_route_is_not_bookable(self):
        Route.objects.filter(pk=self.route.pk).update(is_active=False)
        with self.assertRaises(InvalidJourney):
            quote_journey(self.route.id, 0, 1, is_ac=False)


class RouteApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.route = make_route()
        make_route(route_id=200, code="200DOWN", stops=("X", "Y"))

    def test_list_and_search(self):
        resp = self.client.get("/api/routes/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 2)

        resp = self.client.get("/api/routes/", {"search": "100"})
        self.assertEqual([r["code"] for r in resp.data["results"]], ["100UP"])

        resp = self.client.get("/api/routes/", {"stop": "stop y"})
        self.assertEqual([r["code"] for r in resp.data["results"]], ["200DOWN"])

    def test_detail_lists_stops_in_travel_order(self):
        resp = self.client.get(f"/api/routes/{self.route.id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["num_stops"], 4)
        self.assertEqual([s["sequence"] for s in resp.data["stops"]], [0, 1, 2, 3])

    def test_fare_lookup(self):
        url = f"/api/routes/{self.route.id}/fare/"
        resp = self.client.get(url, {"boarding_sequence": 1, "destination_sequence": 3, "is_ac": "true"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["amount_paise"], 2000)
        self.assertEqual(resp.data["boarding_stop"]["code"], "STOP_B")

        resp = self.client.get(url, {"boarding_sequence": 3, "destination_sequence": 1})
        self.assertEqual(resp.status_code, 400)

        resp = self.client.get(url, {"boarding_sequence": 1})
        self.assertEqual(resp.status_code, 400)


class ImportCommandTests(TestCase):
    ROUTES = (
        "route_id,name,type,agency,is_ac,num_of_stops,fare_matrix,is_active\n"
        "7,7UP,3,DTC,t,3,{},t\n"
        "7,7UP,3,DTC,f,3,{},t\n"
    )
    STOPS = (
        "name,code,route_id,sequence_in_route,latitude,longitude\n"
        "Alpha,ALPHA,7,0,28.665824,77.222057\n"
        "Beta,BETA,7,1,28.66816909433524,77.228586112204\n"
        "Gamma,GAMMA,7,2,28.67,77.23\n"
    )
    PAIRS = (
        "route_id,name,agency,is_ac,start_sequence,end_sequence,fare_details,"
        "start_stop_code,end_stop_code,start_stop_name,end_stop_name\n"
        '7,7UP,DTC,True,0,2,"{""bf"": 15, ""tl"": 0}",ALPHA,GAMMA,Alpha,Gamma\n'
        '7,7UP,DTC,False,0,2,"{""bf"": 10, ""tl"": 2}",ALPHA,GAMMA,Alpha,Gamma\n'
        '7,7UP,DTC,False,2,0,"{""bf"": 10, ""tl"": 0}",GAMMA,ALPHA,Gamma,Alpha\n'
    )

    def test_import_is_idempotent_and_skips_backward_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in (("routes", self.ROUTES), ("stops", self.STOPS), ("stops_pair", self.PAIRS)):
                Path(tmp, f"test_{name}.csv").write_text(body)

            for _ in range(2):
                call_command("import_transit_data", dir=tmp, prefix="test", stdout=StringIO())

        self.assertEqual(Route.objects.count(), 1)
        self.assertEqual(Stop.objects.filter(route_id=7).count(), 3)
        self.assertEqual(Fare.objects.count(), 2)
        self.assertEqual(Fare.objects.get(is_ac=True).amount_paise, 1500)
        self.assertEqual(Fare.objects.get(is_ac=False).amount_paise, 1200)
