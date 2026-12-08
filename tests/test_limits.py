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


class _Stream:
    def __init__(self, msg):
        self._msg = msg
        self.text_stream = iter([b.text for b in msg.content if b.type == "text"])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._msg


class FakeClient:
    """Answers every call with _reply(); counts calls and keeps each request."""

    def __init__(self, text: str = "Sure."):
        self.calls = 0
        self.text = text
        self.requests = []
        self.messages = SimpleNamespace(stream=self._stream)

    def _reply(self):
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.text)],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))

    def _stream(self, **kw):
        self.calls += 1
        self.requests.append(kw)
        return _Stream(self._reply())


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
        def _reply(self):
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


def test_sentences_stream_as_they_complete():
    c = FakeClient("Thursday is open. What is your name? I\u2014 can help.")
    a = Agent(Settings(), FakeBooking(TODAY), MonthlyBudget(100), "t", client=c, today=TODAY)
    got = []
    t = a.handle("Thursday?", on_text=got.append)
    assert t.streamed and len(got) == 3
    assert got[0].strip() == "Thursday is open." and all("\u2014" not in g for g in got)


def test_interrupt_becomes_system_note_not_caller_text():
    c = FakeClient()
    a = Agent(Settings(), FakeBooking(TODAY), MonthlyBudget(100), "t", client=c, today=TODAY)
    a.handle("hello")
    a.note_interrupt('Thursday is ope"n')
    a.handle("wait, Friday")
    msgs = a.messages
    i = next(i for i, m in enumerate(msgs) if m == {"role": "user", "content": "wait, Friday"})
    assert msgs[i + 1]["role"] == "system" and "heard only" in msgs[i + 1]["content"]
    assert msgs[i + 2]["role"] == "assistant"


def test_browser_call_turn_cap_still_logs_and_does_not_promise_a_callback():
    s = Settings()
    a = Agent(s, FakeBooking(TODAY), MonthlyBudget(100), "w", caller_number="", client=FakeClient(), today=TODAY)
    for _ in range(s.max_caller_turns):
        a.handle("hello")
    t = a.handle("hello again")
    assert t.end and a.state.callbacks and "phone the workshop" in t.say
