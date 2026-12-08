"""One text message to the workshop when a call ends with a callback request.

The text carries words the caller said (name, reason), so it is cleaned first: no links, no
control characters, short. A cap per day stops a flood of calls becoming a flood of texts.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Callable

from .config import Settings

log = logging.getLogger("workshop_line")

_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|co|za|ly|me|link|app|xyz)\b\S*")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def clean(text: str, limit: int) -> str:
    text = _URL.sub("[link removed]", str(text or ""))
    text = _CTRL.sub(" ", text).replace("—", ",").replace("–", ",")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def callback_text(workshop: str, callbacks: list[dict], channel: str) -> str:
    number = next((c["number"] for c in callbacks if c.get("number")), "")
    name = next((c["name"] for c in callbacks if c.get("name")), "")
    reasons = "; ".join(clean(c.get("reason", ""), 200) for c in callbacks)
    who = clean(name, 60) or "A caller"
    call_on = f"Call back on {number}." if number else "No number was left."
    via = " (browser call)" if channel == "web" else ""
    return clean(f"{workshop}: {who} asked for a callback{via}. {call_on} About: {reasons}", 480)


class WorkshopNotifier:
    def __init__(self, settings: Settings, send: Callable[[str, str, str], None] | None = None, clock=time.time):
        self.s = settings
        self._send = send
        self.clock = clock
        self._lock = threading.Lock()
        self._day, self._count = "", 0

    @property
    def enabled(self) -> bool:
        return self.s.sms_enabled and bool(self.s.sms_from and self.s.workshop_sms_to)

    def _sender(self) -> Callable[[str, str, str], None]:
        if self._send is None:
            from twilio.rest import Client
            client = Client(self.s.twilio_account_sid, self.s.twilio_auth_token)
            self._send = lambda to, frm, body: client.messages.create(to=to, from_=frm, body=body)
        return self._send

    def call_ended(self, call_id: str, callbacks: list[dict], channel: str) -> bool:
        """Text the workshop about this call's callback. True if a text was sent."""
        if not callbacks or not self.enabled:
            return False
        with self._lock:
            day = time.strftime("%Y-%m-%d", time.gmtime(self.clock()))
            if day != self._day:
                self._day, self._count = day, 0
            if self._count >= self.s.sms_per_day:
                log.warning(json.dumps({"event": "sms_cap", "call": call_id}))
                return False
            self._count += 1
        try:
            self._sender()(self.s.workshop_sms_to, self.s.sms_from,
                           callback_text(self.s.workshop_name, callbacks, channel))
        except Exception as e:  # a failed text must never break the call's clean-up
            log.warning(json.dumps({"event": "sms_failed", "call": call_id, "error": type(e).__name__}))
            return False
        log.info(json.dumps({"event": "sms_sent", "call": call_id}))
        return True
