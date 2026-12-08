"""Settings, read once from the environment. Hard limits live here, not in the prompt."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    workshop_name: str = field(default_factory=lambda: os.environ.get("WORKSHOP_NAME", "Workshop Line Demo"))
    # The workshop's GarageManager booking slug (app.garagemanager.co.za/book/<slug>).
    booking_slug: str = field(default_factory=lambda: os.environ.get("GM_BOOKING_SLUG", ""))
    gm_base: str = field(default_factory=lambda: os.environ.get("GM_BASE", "https://app.garagemanager.co.za"))

    model: str = field(default_factory=lambda: os.environ.get("MODEL", "claude-haiku-5-5"))
    effort: str = field(default_factory=lambda: os.environ.get("EFFORT", "low"))
    max_tokens: int = field(default_factory=lambda: _int("MAX_TOKENS", 1024))

    # Per call: caller turns before the agent wraps up, model round trips per caller turn,
    # and bookings (one: a call books one car).
    max_caller_turns: int = field(default_factory=lambda: _int("MAX_CALLER_TURNS", 30))
    max_tool_rounds: int = field(default_factory=lambda: _int("MAX_TOOL_ROUNDS", 4))
    max_bookings_per_call: int = 1
    max_caller_chars: int = field(default_factory=lambda: _int("MAX_CALLER_CHARS", 600))

    # Spend cap for the model, US dollars per calendar month (per instance; max 2 instances).
    monthly_cost_cap_usd: float = field(default_factory=lambda: _float("MONTHLY_COST_CAP_USD", 20.0))

    # Twilio: the auth token signs webhooks; the public URL is what Twilio signed.
    twilio_auth_token: str = field(default_factory=lambda: os.environ.get("TWILIO_AUTH_TOKEN", ""))
    public_host: str = field(default_factory=lambda: os.environ.get("PUBLIC_HOST", ""))
    validate_twilio: bool = field(default_factory=lambda: os.environ.get("VALIDATE_TWILIO", "1") != "0")

    # Browser calling (the /call page). Off unless every value below is set.
    twilio_account_sid: str = field(default_factory=lambda: os.environ.get("TWILIO_ACCOUNT_SID", ""))
    twilio_api_key_sid: str = field(default_factory=lambda: os.environ.get("TWILIO_API_KEY_SID", ""))
    twilio_api_key_secret: str = field(default_factory=lambda: os.environ.get("TWILIO_API_KEY_SECRET", ""))
    twiml_app_sid: str = field(default_factory=lambda: os.environ.get("TWIML_APP_SID", ""))
    # The code judges type on the page; it keeps strangers from spending the Twilio balance.
    web_call_code: str = field(default_factory=lambda: os.environ.get("WEB_CALL_CODE", ""))
    web_calls_per_day: int = field(default_factory=lambda: _int("WEB_CALLS_PER_DAY", 40))
    web_bad_codes_per_ip_hour: int = 5
    web_bad_codes_total_hour: int = 100
    web_tokens_per_ip_hour: int = 6
    web_token_ttl_s: int = 600

    # Callback text to the workshop at the end of a call. Off unless SMS_ENABLED=1 and both numbers set.
    sms_enabled: bool = field(default_factory=lambda: os.environ.get("SMS_ENABLED", "0") == "1")
    sms_from: str = field(default_factory=lambda: os.environ.get("TWILIO_FROM_NUMBER", ""))
    workshop_sms_to: str = field(default_factory=lambda: os.environ.get("WORKSHOP_SMS_TO", ""))
    sms_per_day: int = field(default_factory=lambda: _int("SMS_PER_DAY", 20))

    @property
    def web_calls_enabled(self) -> bool:
        return all((self.twilio_account_sid, self.twilio_api_key_sid, self.twilio_api_key_secret,
                    self.twiml_app_sid, self.web_call_code))


# US dollars per million tokens: (input, output). Unknown models count at the dearest rate.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}
FALLBACK_PRICE = (4.00, 20.00)
