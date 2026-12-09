from datetime import timedelta
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from transit.services import quote_journey
from transit.tests import make_route

from .gateway import PaymentGateway, ProviderRejected, ProviderUnavailable
from .models import Booking, Payment
from .services import check_payment, create_booking, start_payment
from .tasks import poll_pending_payments

User = get_user_model()


class FakeGateway:
    """Behaves like the mock provider: idempotent initiate/submit, scripted statuses."""

    def __init__(self, statuses=("pending",)):
        self.statuses = list(statuses)
        self.calls = []
        self.fail_next = None

    def _maybe_fail(self):
        if self.fail_next:
            exc, self.fail_next = self.fail_next, None
            raise exc

    def initiate_payment(self, **payload):
        self.calls.append(("initiate", payload))
        self._maybe_fail()
        return {"payment_reference": f"pay_{payload['booking_id']}",
                "booking_id": payload["booking_id"],
                "amount_paise": payload["amount_paise"], "currency": "INR"}

    def submit_transaction(self, payment_reference, payment_method="upi"):
        self.calls.append(("submit", payment_reference))
        self._maybe_fail()
        return {"transaction_id": f"txn_{payment_reference}",
                "payment_reference": payment_reference, "status": "pending"}

    def get_transaction(self, transaction_id):
        self.calls.append(("status", transaction_id))
        self._maybe_fail()
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"transaction_id": transaction_id, "status": status}

    def count(self, kind):
        return sum(1 for name, _ in self.calls if name == kind)


class BookingFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.route = make_route()
        cls.user = User.objects.create_user("asha", password="bus-ride-2026")
        cls.other = User.objects.create_user("ravi", password="bus-ride-2026")

    def book(self, user=None, boarding=0, destination=2, is_ac=False):
        journey = quote_journey(self.route.id, boarding, destination, is_ac)
        return create_booking(user or self.user, journey)


class BookingApiTests(BookingFixtures, APITestCase):
    def setUp(self):
        self.client.force_authenticate(self.user)
        self.gateway = FakeGateway()
        patcher = mock.patch("bookings.services.PaymentGateway", return_value=self.gateway)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_create_booking_prices_on_the_server(self):
        resp = self.client.post("/api/bookings/", {
            "route_id": self.route.id, "boarding_sequence": 1, "destination_sequence": 3,
            "is_ac": True, "fare_paise": 1,
        }, format="json")

        self.assertEqual(resp.status_code, 201)
        self.assertRegex(resp.data["reference"], r"^BK-[A-Z2-9]{10}$")
        self.assertEqual(resp.data["fare_paise"], 2000)
        self.assertEqual(resp.data["status"], "pending")
        self.assertIsNone(resp.data["payment"])
        self.assertEqual(Booking.objects.get().passenger, self.user)

    def test_create_booking_rejects_invalid_journey(self):
        resp = self.client.post("/api/bookings/", {
            "route_id": self.route.id, "boarding_sequence": 3, "destination_sequence": 1,
        }, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Booking.objects.exists())

    def test_requires_authentication(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/bookings/").status_code, 401)
        self.assertEqual(self.client.post("/api/bookings/", {}).status_code, 401)

    def test_passengers_only_see_their_own_bookings(self):
        mine = self.book()
        theirs = self.book(user=self.other)

        resp = self.client.get("/api/bookings/")
        self.assertEqual([b["reference"] for b in resp.data["results"]], [mine.reference])

        self.assertEqual(self.client.get(f"/api/bookings/{mine.reference}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/bookings/{theirs.reference}/").status_code, 404)
        self.assertEqual(self.client.post(f"/api/bookings/{theirs.reference}/pay/").status_code, 404)

    def test_pay_initiates_and_submits_with_recorded_fare(self):
        booking = self.book()

        resp = self.client.post(f"/api/bookings/{booking.reference}/pay/", {"payment_method": "upi"})

        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.data["status"], "pending")
        self.assertEqual(resp.data["payment"]["status"], "pending")
        self.assertEqual(resp.data["payment"]["transaction_id"], f"txn_pay_{booking.reference}")
        self.assertEqual(self.gateway.calls[0], ("initiate", {
            "booking_id": booking.reference,
            "route_code": "100UP",
            "boarding_stop_code": "STOP_A",
            "destination_stop_code": "STOP_C",
            "amount_paise": 1000,
        }))

    def test_pay_twice_does_not_resubmit(self):
        booking = self.book()
        self.client.post(f"/api/bookings/{booking.reference}/pay/")
        resp = self.client.post(f"/api/bookings/{booking.reference}/pay/")

        self.assertEqual(resp.status_code, 202)
        self.assertEqual(self.gateway.count("initiate"), 1)
        self.assertEqual(self.gateway.count("submit"), 1)

    def test_pay_rejects_unsupported_method(self):
        booking = self.book()
        resp = self.client.post(f"/api/bookings/{booking.reference}/pay/", {"payment_method": "card"})
        self.assertEqual(resp.status_code, 400)

    def test_provider_outage_leaves_booking_pending_and_retry_resumes(self):
        booking = self.book()
        # initiate goes through, the submit call times out
        submit = self.gateway.submit_transaction
        self.gateway.submit_transaction = mock.Mock(side_effect=ProviderUnavailable("timeout"))

        with self.assertLogs("bookings.views", "ERROR"):
            resp = self.client.post(f"/api/bookings/{booking.reference}/pay/")
        self.assertEqual(resp.status_code, 502)
        payment = Payment.objects.get(booking=booking)
        self.assertEqual(payment.status, Payment.Status.CREATED)
        self.assertEqual(payment.provider_reference, f"pay_{booking.reference}")

        self.gateway.submit_transaction = submit
        resp = self.client.post(f"/api/bookings/{booking.reference}/pay/")
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.data["payment"]["status"], "pending")
        self.assertEqual(self.gateway.count("initiate"), 1)

    def test_cannot_pay_resolved_booking(self):
        booking = self.book()
        Booking.objects.filter(pk=booking.pk).update(status=Booking.Status.CONFIRMED)
        resp = self.client.post(f"/api/bookings/{booking.reference}/pay/")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self.gateway.calls, [])


class PaymentStatusTests(BookingFixtures, TestCase):
    def pending_payment(self, statuses):
        gateway = FakeGateway(statuses)
        booking = self.book()
        payment = start_payment(booking, gateway=gateway)
        return payment, gateway

    def test_success_confirms_booking_and_stops_checking(self):
        payment, gateway = self.pending_payment(["pending", "succeeded"])

        self.assertEqual(check_payment(payment.pk, gateway).status, "pending")
        self.assertEqual(check_payment(payment.pk, gateway).status, "succeeded")

        payment.refresh_from_db()
        self.assertEqual(payment.booking.status, Booking.Status.CONFIRMED)
        self.assertIsNotNone(payment.booking.confirmed_at)
        self.assertIsNone(payment.next_check_at)

        self.assertIsNone(check_payment(payment.pk, gateway))
        self.assertEqual(gateway.count("status"), 2)

    def test_failure_marks_booking_failed(self):
        payment, gateway = self.pending_payment(["failed"])
        check_payment(payment.pk, gateway)

        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(payment.booking.status, Booking.Status.FAILED)
        self.assertIsNone(payment.booking.confirmed_at)

    @override_settings(PAYMENT_POLL_MIN_DELAY=5, PAYMENT_POLL_MAX_DELAY=30)
    def test_pending_and_errors_back_off(self):
        payment, gateway = self.pending_payment(["pending"])

        delays = []
        for _ in range(4):
            before = timezone.now()
            check_payment(payment.pk, gateway)
            payment.refresh_from_db()
            delays.append(round((payment.next_check_at - before).total_seconds()))
        self.assertEqual(delays, [10, 20, 30, 30])

        gateway.fail_next = ProviderUnavailable("connection reset")
        with self.assertLogs("bookings.services", "WARNING"):
            check_payment(payment.pk, gateway)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertIn("connection reset", payment.last_error)
        self.assertEqual(payment.check_count, 5)


class PollTaskTests(BookingFixtures, TestCase):
    def test_sweep_enqueues_only_due_pending_payments(self):
        now = timezone.now()
        due = Payment.objects.create(booking=self.book(), amount_paise=1000, transaction_id="t1",
                                     status=Payment.Status.PENDING, next_check_at=now - timedelta(seconds=1))
        Payment.objects.create(booking=self.book(), amount_paise=1000, transaction_id="t2",
                               status=Payment.Status.PENDING, next_check_at=now + timedelta(minutes=5))
        Payment.objects.create(booking=self.book(), amount_paise=1000, transaction_id="t3",
                               status=Payment.Status.SUCCEEDED, next_check_at=None)

        with mock.patch("bookings.tasks.check_payment_status.delay") as delay:
            self.assertEqual(poll_pending_payments(), 1)
            self.assertEqual(poll_pending_payments(), 0)  # claimed, not re-queued

        delay.assert_called_once_with(due.pk)


class GatewayTests(TestCase):
    def gateway(self, status_code=200, body=None, exc=None):
        session = mock.Mock()
        if exc:
            session.request.side_effect = exc
        else:
            resp = mock.Mock(status_code=status_code, text="")
            resp.json.return_value = body or {}
            session.request.return_value = resp
        return PaymentGateway(base_url="http://provider/", api_key="test-key", timeout=3, session=session), session

    def test_sends_key_and_json(self):
        gw, session = self.gateway(201, {"transaction_id": "txn_1", "status": "pending"})
        self.assertEqual(gw.submit_transaction("pay_1")["transaction_id"], "txn_1")

        method, url = session.request.call_args.args
        kwargs = session.request.call_args.kwargs
        self.assertEqual((method, url), ("POST", "http://provider/v1/payments/pay_1/transactions"))
        self.assertEqual(kwargs["json"], {"payment_method": "upi"})
        self.assertEqual(kwargs["headers"]["X-API-Key"], "test-key")
        self.assertEqual(kwargs["timeout"], 3)

    def test_error_mapping(self):
        gw, _ = self.gateway(409, {"error": {"code": "conflict", "message": "different details"}})
        with self.assertRaises(ProviderRejected) as ctx:
            gw.get_transaction("txn_1")
        self.assertEqual((ctx.exception.status_code, ctx.exception.code), (409, "conflict"))

        gw, _ = self.gateway(503)
        with self.assertRaises(ProviderUnavailable):
            gw.get_transaction("txn_1")

        gw, _ = self.gateway(exc=requests.ConnectionError("refused"))
        with self.assertRaises(ProviderUnavailable):
            gw.get_transaction("txn_1")
