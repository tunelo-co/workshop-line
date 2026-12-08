"""The agent's tools and the per-call limits that guard them.

The agent has no tool that reads a customer, a vehicle, a price or another booking,
so it cannot leak one whatever a caller says. Limits here are enforced in code.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from .booking import SERVICE_TYPES, BookingBackend

log = logging.getLogger("workshop_line")

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
YMD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_DAYS_SHOWN = 14
MAX_CALLBACKS_PER_CALL = 2


@dataclass
class CallState:
    call_id: str
    caller_number: str = ""
    bookings: list[dict[str, Any]] = field(default_factory=list)
    callbacks: list[dict[str, Any]] = field(default_factory=list)
    ended: bool = False
    end_reason: str = ""


def _s(desc: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": desc, **extra}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_days",
        "description": "Which days the workshop can take a car in, starting from a date. Returns each day as open "
                       "(with opening and closing time), closed (with the reason, such as a public holiday) or full.",
        "input_schema": {
            "type": "object",
            "properties": {
                "from_date": _s("First day to show, YYYY-MM-DD. Leave out for today."),
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS_SHOWN,
                         "description": "How many days to show, 1 to 14."},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "book_service",
        "description": "Book the caller's car in. Only after you have read every detail back to the caller and they "
                       "said yes. One booking per call. Returns ok with a reference, or a refusal with a message "
                       "you can pass on.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _s("Caller's full name."),
                "email": _s("Caller's email address, as confirmed back to them."),
                "make": _s("Car make, e.g. Toyota."),
                "model": _s("Car model, e.g. Corolla."),
                "year": _s("Year of the car, if given."),
                "registration_plate": _s("Registration plate, letters and digits as confirmed."),
                "service_type": _s("Kind of work.", enum=SERVICE_TYPES),
                "date": _s("Day to bring the car in, YYYY-MM-DD, an open day from check_days."),
                "time": _s("Drop-off time HH:mm on the half hour, if the caller asked for one."),
                "problem": _s("Short description of the problem or request, in the caller's words."),
            },
            "required": ["name", "email", "make", "model", "registration_plate", "service_type", "date"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_callback",
        "description": "Ask a person at the workshop to call the caller back. Use for anything you cannot do: "
                       "prices, quotes, existing bookings or invoices, complaints, or when the caller asks for a person.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _s("Caller's name, if given."),
                "reason": _s("One sentence: what the caller needs."),
                "callback_number": _s("Only if this tool asked for one: the phone number the caller gave "
                                      "for the callback."),
            },
            "required": ["reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "end_call",
        "description": "Hang up after your goodbye has been said. Use when the caller is done or the call is abusive.",
        "input_schema": {
            "type": "object",
            "properties": {"reason": _s("Why the call ends.", enum=["done", "abusive", "no_response", "limit"])},
            "required": ["reason"],
            "additionalProperties": False,
        },
    },
]


def _phone(raw: Any) -> str:
    """A phone number as digits with an optional leading +, or "" if it does not look like one."""
    text = str(raw or "").strip()
    digits = re.sub(r"\D", "", text)
    if not 9 <= len(digits) <= 15:
        return ""
    return ("+" if text.startswith("+") else "") + digits


class ToolRunner:
    def __init__(self, backend: BookingBackend, state: CallState, max_bookings: int = 1,
                 today: dt.date | None = None):
        self.backend = backend
        self.state = state
        self.max_bookings = max_bookings
        self.today = today

    def run(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Returns (result text for the model, is_error)."""
        try:
            fn = getattr(self, f"_t_{name}", None)
            if fn is None:
                return f"Unknown tool {name}.", True
            return fn(args)
        except Exception:  # never leak a stack trace or backend detail into the call
            log.exception("tool %s failed", name)
            return ("That did not work because of a system problem. Offer the caller a callback "
                    "from the workshop instead."), True

    def _t_check_days(self, a: dict[str, Any]) -> tuple[str, bool]:
        avail = self.backend.availability()
        days = avail.get("days", [])
        start = a.get("from_date") or avail.get("today")
        if start and not YMD_RE.match(str(start)):
            return "from_date must be YYYY-MM-DD.", True
        n = max(1, min(int(a.get("days") or 7), MAX_DAYS_SHOWN))
        shown = [d for d in days if d.get("date", "") >= str(start)][:n]
        out = []
        for d in shown:
            wd = dt.date.fromisoformat(d["date"]).strftime("%A")
            item = {"date": d["date"], "weekday": wd, "state": d.get("state")}
            if d.get("state") == "open":
                item.update(opens=d.get("opens"), closes=d.get("closes"))
            elif d.get("state") == "closed":
                item["reason"] = d.get("label") or d.get("reason")
            out.append(item)
        return json.dumps({"today": avail.get("today"), "days": out}), False

    def _t_book_service(self, a: dict[str, Any]) -> tuple[str, bool]:
        if len(self.state.bookings) >= self.max_bookings:
            return ("Refused: this call has already made a booking. Only one booking per call. "
                    "Offer a callback for anything else."), True
        missing = [k for k in ("name", "email", "make", "model", "registration_plate", "service_type", "date")
                   if not str(a.get(k) or "").strip()]
        if missing:
            return f"Missing: {', '.join(missing)}. Ask the caller.", True
        email = str(a["email"]).strip().lower()
        if not EMAIL_RE.match(email):
            return "That email address is not valid. Ask the caller to spell it again.", True
        if a["service_type"] not in SERVICE_TYPES:
            return f"service_type must be one of {SERVICE_TYPES}.", True
        if not YMD_RE.match(str(a["date"])):
            return "date must be YYYY-MM-DD.", True
        if a.get("time") and not HM_RE.match(str(a["time"])):
            return "time must be HH:mm.", True
        payload = {
            "name": str(a["name"]).strip(),
            "email": email,
            "make": str(a["make"]).strip(),
            "model": str(a["model"]).strip(),
            "registrationPlate": re.sub(r"[^A-Za-z0-9 ]", "", str(a["registration_plate"])).strip().upper(),
            "serviceType": a["service_type"],
            "scheduledDate": a["date"],
        }
        if a.get("year"):
            payload["year"] = str(a["year"]).strip()
        if a.get("time"):
            payload["scheduledTime"] = a["time"]
        # The phone number comes from the phone network, never from what the model typed.
        if self.state.caller_number:
            payload["phone"] = self.state.caller_number
        res = self.backend.book(payload)
        if not res.get("ok"):
            return f"Refused by the workshop system: {res.get('message')} (code {res.get('code')}).", True
        self.state.bookings.append({**payload, "reference": res.get("reference"), "problem": a.get("problem", "")})
        log.info(json.dumps({"event": "booking", "call": self.state.call_id, "date": payload["scheduledDate"],
                             "service": payload["serviceType"]}))
        return json.dumps({"ok": True, "confirmation_email_sent_to": email}), False

    def _t_request_callback(self, a: dict[str, Any]) -> tuple[str, bool]:
        if len(self.state.callbacks) >= MAX_CALLBACKS_PER_CALL:
            return "A callback is already logged for this call.", False
        # A phone call's number comes from the network. A browser call has none, so only then is a
        # number the caller said accepted, and it must look like a phone number.
        number = self.state.caller_number or _phone(a.get("callback_number"))
        if not number:
            return ("This caller is not on a phone line, so there is no number on record. Ask for the best "
                    "number to call them back on, then call request_callback again with callback_number."), True
        item = {"name": str(a.get("name") or "")[:100], "reason": str(a.get("reason") or "")[:300],
                "number": number}
        self.state.callbacks.append(item)
        log.info(json.dumps({"event": "callback", "call": self.state.call_id, **item}))
        where = "the number they called from" if self.state.caller_number else "the number they gave"
        return f"Callback logged. The workshop will call the caller back on {where}.", False

    def _t_end_call(self, a: dict[str, Any]) -> tuple[str, bool]:
        self.state.ended = True
        self.state.end_reason = str(a.get("reason") or "done")
        return "Call will end after this turn.", False
