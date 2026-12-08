"""Browser calls: the gate in front of the token endpoint, and the token itself.

Every browser call costs Twilio and model money, so a token is issued only for the right code,
a few per IP per hour, and a fixed number per day across everyone. Counters are per instance
(max 2 instances), which is fine for caps this small.
"""
from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque

from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant

from .config import Settings


class WebCallGate:
    def __init__(self, settings: Settings, clock=time.time):
        self.s = settings
        self.clock = clock
        self._bad: dict[str, deque] = defaultdict(deque)
        self._bad_all: deque = deque()
        self._ok: dict[str, deque] = defaultdict(deque)
        self._day = ""
        self._today_count = 0

    @staticmethod
    def _recent(q: deque, now: float, window: float = 3600) -> int:
        while q and now - q[0] > window:
            q.popleft()
        return len(q)

    def check(self, code: str, ip: str) -> tuple[bool, str]:
        """(allowed, reason). Reason is one of: ok, off, locked, wrong, busy, day."""
        if not self.s.web_calls_enabled:
            return False, "off"
        now = self.clock()
        # The total cap holds even if an address could be faked: guessing stays slow for everyone.
        if (self._recent(self._bad[ip], now) >= self.s.web_bad_codes_per_ip_hour
                or self._recent(self._bad_all, now) >= self.s.web_bad_codes_total_hour):
            return False, "locked"
        if not hmac.compare_digest((code or "").strip().encode(), self.s.web_call_code.encode()):
            self._bad[ip].append(now)
            self._bad_all.append(now)
            return False, "wrong"
        if self._recent(self._ok[ip], now) >= self.s.web_tokens_per_ip_hour:
            return False, "busy"
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if day != self._day:
            self._day, self._today_count = day, 0
        if self._today_count >= self.s.web_calls_per_day:
            return False, "day"
        self._ok[ip].append(now)
        self._today_count += 1
        return True, "ok"


def mint_token(s: Settings) -> str:
    """A short-lived token that can only place a call through our TwiML app; it cannot receive."""
    tok = AccessToken(s.twilio_account_sid, s.twilio_api_key_sid, s.twilio_api_key_secret,
                      identity=f"web-{secrets.token_hex(4)}", ttl=s.web_token_ttl_s)
    tok.add_grant(VoiceGrant(outgoing_application_sid=s.twiml_app_sid, incoming_allow=False))
    jwt = tok.to_jwt()
    return jwt.decode() if isinstance(jwt, bytes) else jwt
