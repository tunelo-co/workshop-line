"""The workshop's booking backend: GarageManager's public booking API.

Only two calls, and neither can read a customer: availability (open/closed/full per day)
and create-booking (GarageManager looks the customer up by email and the car by plate,
never changes either, and enforces opening hours, holidays and the daily limit itself).
"""
from __future__ import annotations

from typing import Any, Protocol

import httpx

SERVICE_TYPES = ["Oil Change", "Minor Service", "Major Service", "Other"]


class BookingBackend(Protocol):
    def availability(self) -> dict[str, Any]: ...
    def book(self, booking: dict[str, Any]) -> dict[str, Any]: ...


class GarageManagerBooking:
    def __init__(self, base: str, slug: str, timeout: float = 10.0):
        if not slug:
            raise ValueError("GM_BOOKING_SLUG is not set")
        self._url = f"{base.rstrip('/')}/api/booking/{slug}"
        self._http = httpx.Client(timeout=timeout, headers={"user-agent": "workshop-line/0.1"})

    def availability(self) -> dict[str, Any]:
        r = self._http.get(f"{self._url}/availability")
        r.raise_for_status()
        return r.json()

    def book(self, booking: dict[str, Any]) -> dict[str, Any]:
        r = self._http.post(self._url, json=booking)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code >= 400:
            # GarageManager's refusals carry a customer-safe message and a code.
            return {"ok": False, "code": body.get("code", f"http_{r.status_code}"),
                    "message": body.get("error", "The booking could not be made.")}
        return {"ok": True, "reference": body.get("serviceProgressId")}
