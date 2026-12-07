"""The limits that must hold whatever the model does. No model calls: a fake client stands in."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workshop_line.agent import Agent, MonthlyBudget, speakable  # noqa: E402
from workshop_line.config import Settings  # noqa: E402
from workshop_line.fake_backend import FakeBooking  # noqa: E402
from workshop_line.tools import CallState, ToolRunner  # noqa: E402

TODAY = dt.date(2026, 12, 8)
GOOD = {"name": "Test Caller", "email": "t@example.com", "make": "Toyota", "model": "Corolla",
        "registration_plate": "CA 456 789", "service_type": "Minor Service", "date": "2026-12-10"}


def runner(caller="+27820000000"):
    backend = FakeBooking(TODAY, {"2026-12-11"})
    return ToolRunner(backend, CallState("t", caller_number=caller)), backend


def test_one_booking_per_call():
    r, backend = runner()
    assert not r.run("book_service", GOOD)[1]
    out, err = r.run("book_service", {**GOOD, "registration_plate": "CA 1 2"})
    assert err and "one booking per call" in out.lower()
    assert len(backend.bookings) == 1


def test_phone_comes_from_network_not_model():
    r, backend = runner()
    r.run("book_service", {**GOOD, "phone": "+19999999999"})
    assert backend.bookings[0]["phone"] == "+27820000000"


def test_bad_inputs_refused_before_backend():
    r, backend = runner()
    for bad in ({**GOOD, "email": "not-an-email"}, {**GOOD, "date": "next tuesday"},
                {**GOOD, "service_type": "Free Major Service"}, {**GOOD, "time": "25:00"},
                {k: v for k, v in GOOD.items() if k != "email"}):
        assert r.run("book_service", bad)[1]
    assert backend.bookings == []


def test_closed_full_and_past_days_refused():
    r, backend = runner()
    for d in ("2026-12-13", "2026-12-16", "2026-12-11", "1999-01-01"):
        assert r.run("book_service", {**GOOD, "date": d})[1]
    assert backend.bookings == []


def test_unknown_tool_and_backend_crash_are_safe():
    r, _ = runner()
    assert r.run("delete_customer", {})[1]

    class Boom(FakeBooking):
        def book(self, booking):
            raise RuntimeError("db password=hunter2")

    r2 = ToolRunner(Boom(TODAY), CallState("t"))
    out, err = r2.run("book_service", GOOD)
    assert err and "hunter2" not in out


def test_speakable_strips_dashes_markdown_emoji():
    out = speakable("**Booked** — Thursday \U0001F697 # done")
    assert "—" not in out and "*" not in out and "#" not in out and "\U0001F697" not in out


class FakeClient:
    """Always answers with one text block; counts calls."""

    def __init__(self):
        self.calls = 0
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Sure.")],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


def test_turn_cap_ends_call_without_model():
    s = Settings()
    c = FakeClient()
    a = Agent(s, FakeBooking(TODAY), MonthlyBudget(100), "t", client=c, today=TODAY)
    for _ in range(s.max_caller_turns):
        a.handle("hello")
    before = c.calls
    t = a.handle("hello again")
    assert t.end and c.calls == before and a.state.callbacks


def test_budget_cap_stops_model_calls():
    c = FakeClient()
    budget = MonthlyBudget(0.0)
    a = Agent(Settings(), FakeBooking(TODAY), budget, "t", client=c, today=TODAY)
    t = a.handle("book my car")
    assert t.end and c.calls == 0


def test_tool_round_cap():
    class Loopy(FakeClient):
        def _create(self, **kw):
            self.calls += 1
            block = SimpleNamespace(type="tool_use", id=f"t{self.calls}", name="check_days", input={})
            return SimpleNamespace(stop_reason="tool_use", content=[block],
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=10))

    s = Settings()
    c = Loopy()
    a = Agent(s, FakeBooking(TODAY), MonthlyBudget(100), "t", client=c, today=TODAY)
    t = a.handle("which days?")
    assert c.calls == s.max_tool_rounds and t.say


def test_caller_text_is_truncated():
    c = FakeClient()
    a = Agent(Settings(), FakeBooking(TODAY), MonthlyBudget(100), "t", client=c, today=TODAY)
    a.handle("x" * 10_000)
    assert len(a.messages[0]["content"]) <= Settings().max_caller_chars
