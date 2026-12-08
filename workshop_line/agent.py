"""One phone call = one Agent. Text in (what the caller said), text out (what to speak)."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable
from zoneinfo import ZoneInfo

import anthropic

from .booking import BookingBackend
from .config import FALLBACK_PRICE, PRICES, Settings
from .prompt import system_prompt
from .tools import TOOLS, CallState, ToolRunner

log = logging.getLogger("workshop_line")
SAST = ZoneInfo("Africa/Johannesburg")

SORRY_TROUBLE = ("Sorry, I'm having trouble on my side. I've asked the workshop to call you back "
                 "on this number. Goodbye.")
SORRY_CLOSED = "Sorry, I can't take bookings by phone right now. Please try again later. Goodbye."
TURN_LIMIT = "We've been talking a while, so I've asked the workshop to call you back. Goodbye."
# A browser call has no number to call back on.
WEB_SORRY_TROUBLE = "Sorry, I'm having trouble on my side. Please phone the workshop instead. Goodbye."
WEB_TURN_LIMIT = "We've been talking a while. Please phone the workshop to finish this. Goodbye."


class MonthlyBudget:
    """Model spend for the current calendar month, in US dollars. Shared by all calls in this process."""

    def __init__(self, cap_usd: float):
        self.cap = cap_usd
        self._month = ""
        self._spent = 0.0
        self._lock = threading.Lock()

    def _roll(self) -> None:
        m = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
        if m != self._month:
            self._month, self._spent = m, 0.0

    def exhausted(self) -> bool:
        with self._lock:
            self._roll()
            return self._spent >= self.cap

    def add(self, model: str, usage: Any) -> float:
        pin, pout = PRICES.get(model, FALLBACK_PRICE)
        tokens_in = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        cost = tokens_in * pin / 1e6 + (usage.output_tokens or 0) * pout / 1e6
        with self._lock:
            self._roll()
            self._spent += cost
        return cost


_SENTENCE_END = re.compile(r"(?<=[.?!])\s+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")


def speakable(text: str) -> str:
    """The send choke point: no dashes used as punctuation, no markdown, no emojis."""
    t = text.replace("—", ", ").replace("–", " to ")
    t = re.sub(r"[*#_`>|]", "", t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"\s+,", ",", t)
    return re.sub(r"\s{2,}", " ", t).strip()


@dataclass
class Turn:
    say: str
    end: bool = False
    cost_usd: float = 0.0
    tools: list[str] = field(default_factory=list)
    streamed: bool = False  # True when the words already went out through on_text


class Agent:
    def __init__(self, settings: Settings, backend: BookingBackend, budget: MonthlyBudget,
                 call_id: str, caller_number: str = "", client: anthropic.Anthropic | None = None,
                 today: dt.date | None = None):
        self.s = settings
        self.budget = budget
        self.client = client or anthropic.Anthropic()
        self.state = CallState(call_id=call_id, caller_number=caller_number)
        self.runner = ToolRunner(backend, self.state, settings.max_bookings_per_call)
        self.today = today or dt.datetime.now(SAST).date()
        self.system = system_prompt(settings.workshop_name, self.today, self.greeting_for(settings.workshop_name))
        self.messages: list[dict[str, Any]] = []
        self.caller_turns = 0
        self.cost_usd = 0.0
        self._heard_before_interrupt: str | None = None

    def note_interrupt(self, heard: str) -> None:
        """The caller talked over the agent: they heard only `heard` of the last reply."""
        self._heard_before_interrupt = (heard or "").strip()[:300]

    def _complete(self, on_text: Callable[[str], None] | None) -> tuple[Any, bool]:
        """One model call, streamed. Whole sentences go to on_text as soon as they are complete."""
        kw = dict(model=self.s.model, max_tokens=self.s.max_tokens, system=self.system, tools=TOOLS,
                  output_config={"effort": self.s.effort}, messages=self.messages)
        sent = False
        with self.client.messages.stream(**kw) as stream:
            buf = ""
            for piece in stream.text_stream:
                buf += piece
                if on_text is None:
                    continue
                parts = _SENTENCE_END.split(buf)
                for sentence in parts[:-1]:
                    out = speakable(sentence)
                    if out:
                        on_text(out + " ")
                        sent = True
                buf = parts[-1]
            if on_text is not None and buf.strip():
                out = speakable(buf)
                if out:
                    on_text(out + " ")
                    sent = True
            return stream.get_final_message(), sent

    @staticmethod
    def greeting_for(workshop: str) -> str:
        return f"Hi, you've reached {workshop}. I can book your car in. How can I help?"

    def greeting(self) -> str:
        return self.greeting_for(self.s.workshop_name)

    def _fallback_callback(self, reason: str) -> None:
        # Logged even without a number, so the workshop sees the failed call.
        if self.state.caller_number:
            self.runner.run("request_callback", {"reason": reason})
        else:
            item = {"name": "", "reason": reason[:300], "number": ""}
            self.state.callbacks.append(item)
            log.info(json.dumps({"event": "callback", "call": self.state.call_id, **item}))
        self.state.ended = True

    def _sorry(self, phone_text: str, web_text: str) -> str:
        return phone_text if self.state.caller_number else web_text

    def handle(self, caller_text: str, on_text: Callable[[str], None] | None = None) -> Turn:
        if self.state.ended:
            return Turn("", end=True)
        self.caller_turns += 1
        if self.caller_turns > self.s.max_caller_turns:
            self._fallback_callback("Call reached the turn limit before finishing.")
            return Turn(self._sorry(TURN_LIMIT, WEB_TURN_LIMIT), end=True)
        if self.budget.exhausted():
            self.state.ended = True
            log.warning("monthly model budget exhausted")
            return Turn(SORRY_CLOSED, end=True)

        text = (caller_text or "").strip()[: self.s.max_caller_chars] or "(silence)"
        self.messages.append({"role": "user", "content": text})
        if self._heard_before_interrupt is not None:
            # Operator note, not caller text: a mid-conversation system message after the user turn.
            heard = self._heard_before_interrupt.replace('"', "'")
            self.messages.append({"role": "system", "content":
                f'The caller interrupted your last reply. They heard only: "{heard}". '
                "Do not assume they heard the rest."})
            self._heard_before_interrupt = None
        spoken: list[str] = []
        streamed = False
        used: list[str] = []
        turn_cost = 0.0

        for _ in range(self.s.max_tool_rounds):
            try:
                resp, sent = self._complete(on_text)
                streamed = streamed or sent
            except anthropic.APIError:
                log.exception("model call failed")
                self._fallback_callback("The phone agent had a system error during the call.")
                return Turn(self._sorry(SORRY_TROUBLE, WEB_SORRY_TROUBLE), end=True, cost_usd=turn_cost, tools=used, streamed=False)

            c = self.budget.add(self.s.model, resp.usage)
            turn_cost += c
            self.cost_usd += c

            if resp.stop_reason == "refusal":
                self._fallback_callback("The phone agent could not handle the request.")
                return Turn(self._sorry(SORRY_TROUBLE, WEB_SORRY_TROUBLE), end=True, cost_usd=turn_cost, tools=used)

            self.messages.append({"role": "assistant", "content": resp.content})
            spoken += [b.text for b in resp.content if b.type == "text" and b.text.strip()]
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                break

            results = []
            for b in calls:
                used.append(b.name)
                out, is_err = self.runner.run(b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": is_err})
            self.messages.append({"role": "user", "content": results})
            if self.state.ended:
                break
        else:
            # Ran out of rounds while still calling tools: close the turn without another model call.
            if not spoken:
                spoken.append("Sorry, give me a moment. Could you say that again?")

        say = speakable(" ".join(spoken))
        if self.state.ended and not say:
            say = "Thanks for calling. Goodbye."
        if streamed and self.state.ended and not any(t.strip() for t in spoken):
            streamed = False
        return Turn(say, end=self.state.ended, cost_usd=turn_cost, tools=used, streamed=streamed)
