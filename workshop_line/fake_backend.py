"""An in-memory stand-in for GarageManager's booking API, for the simulator, tests and evals.

It behaves like the real one where it matters: closed days, holidays and full days are refused.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

HOLIDAYS = {"12-16": "Day of Reconciliation", "12-25": "Christmas Day", "12-26": "Day of Goodwill",
            "01-01": "New Year's Day"}


class FakeBooking:
    def __init__(self, today: dt.date, full_days: set[str] | None = None):
        self.today = today
        self.full_days = full_days or set()
        self.bookings: list[dict[str, Any]] = []
        self.availability_calls = 0

    def _day(self, d: dt.date) -> dict[str, Any]:
        ymd = d.isoformat()
        hol = HOLIDAYS.get(d.strftime("%m-%d"))
        if hol:
            return {"date": ymd, "state": "closed", "reason": "holiday", "label": hol}
        if d.weekday() == 6:
            return {"date": ymd, "state": "closed", "reason": "closed"}
        if ymd in self.full_days:
            return {"date": ymd, "state": "full"}
        closes = "12:00" if d.weekday() == 5 else "17:00"
        return {"date": ymd, "state": "open", "opens": "08:00", "closes": closes}

    def availability(self) -> dict[str, Any]:
        self.availability_calls += 1
        days = [self._day(self.today + dt.timedelta(days=i)) for i in range(90)]
        return {"timezone": "Africa/Johannesburg", "today": self.today.isoformat(), "slotMinutes": 30, "days": days}

    def book(self, booking: dict[str, Any]) -> dict[str, Any]:
        ymd = booking.get("scheduledDate", "")
        try:
            d = dt.date.fromisoformat(ymd)
        except ValueError:
            return {"ok": False, "code": "bad_date", "message": "That date is not valid."}
        if d < self.today:
            return {"ok": False, "code": "past", "message": "That day has already passed."}
        day = self._day(d)
        if day["state"] == "closed":
            return {"ok": False, "code": "closed", "message": "The workshop is closed that day."}
        if day["state"] == "full":
            return {"ok": False, "code": "full", "message": "That day is fully booked."}
        ref = uuid.uuid4().hex[:12]
        self.bookings.append({**booking, "reference": ref})
        return {"ok": True, "reference": ref}
