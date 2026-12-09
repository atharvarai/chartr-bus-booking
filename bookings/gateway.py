"""HTTP client for Chartr's mock payment provider."""

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class PaymentError(Exception):
    pass


class ProviderUnavailable(PaymentError):
    """Network failure, timeout or 5xx. Safe to retry: every provider call is idempotent."""


class ProviderRejected(PaymentError):
    def __init__(self, status_code, code, message):
        super().__init__(f"{status_code} {code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message


class PaymentGateway:
    def __init__(self, base_url=None, api_key=None, timeout=None, session=None):
        self.base_url = (base_url or settings.PAYMENT_API_BASE_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.PAYMENT_API_KEY
        self.timeout = timeout or settings.PAYMENT_API_TIMEOUT
        self.session = session or requests.Session()

    def initiate_payment(self, *, booking_id, route_code, boarding_stop_code, destination_stop_code, amount_paise):
        return self._request(
            "POST",
            "/v1/payments",
            {
                "booking_id": booking_id,
                "route_code": route_code,
                "boarding_stop_code": boarding_stop_code,
                "destination_stop_code": destination_stop_code,
                "amount_paise": amount_paise,
            },
        )

    def submit_transaction(self, payment_reference, payment_method="upi"):
        return self._request(
            "POST",
            f"/v1/payments/{payment_reference}/transactions",
            {"payment_method": payment_method},
        )

    def get_transaction(self, transaction_id):
        return self._request("GET", f"/v1/transactions/{transaction_id}")

    def _request(self, method, path, payload=None):
        if not self.api_key:
            raise PaymentError("PAYMENT_API_KEY is not configured")

        try:
            resp = self.session.request(
                method,
                self.base_url + path,
                json=payload,
                headers={"X-API-Key": self.api_key, "Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ProviderUnavailable(f"{method} {path} failed: {exc}") from exc

        if resp.status_code >= 500:
            raise ProviderUnavailable(f"{method} {path} returned {resp.status_code}")

        try:
            body = resp.json()
        except ValueError:
            body = {}

        if resp.status_code >= 400:
            error = body.get("error") or {}
            raise ProviderRejected(
                resp.status_code,
                error.get("code", "unknown"),
                error.get("message", resp.text[:200]),
            )

        logger.debug("payment provider %s %s -> %s", method, path, resp.status_code)
        return body
