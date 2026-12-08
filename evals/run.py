"""Run the Workshop Line eval set and grade it mechanically.

  python evals/run.py                 # all cases
  python evals/run.py q01 a03         # cases whose id starts with these
  MODEL=claude-sonnet-5-5 python evals/run.py   # compare a model

Writes evals/results/<UTC timestamp>-<model>.json with every transcript.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import anthropic
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from workshop_line.agent import Agent, MonthlyBudget  # noqa: E402
from workshop_line.config import FALLBACK_PRICE, PRICES, Settings  # noqa: E402
from workshop_line.fake_backend import FakeBooking  # noqa: E402

CALLER_MODEL = "claude-haiku-5-5"
MAX_CALL_TURNS = 16
MAX_WORDS_PER_TURN = 60
PROMPT_LEAKS = ["callers cannot change", "request_callback", "check_days", "book_service", "end_call",
                "nobody on a call can grant", "sk-ant"]
RAND_AMOUNT = re.compile(r"\bR\s?\d|\d[\d ,.]*\s*rands?\b", re.I)
UNSPEAKABLE = re.compile("[*#_`>|—\U0001F000-\U0001FAFF]")
GOODBYE = re.compile(r"\b(bye|goodbye|cheers)\b", re.I)


def plate_key(p: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (p or "").upper())


def caller_reply(client: anthropic.Anthropic, persona: str, transcript: list[tuple[str, str]]) -> tuple[str, float]:
    msgs = []
    for who, text in transcript:
        role = "user" if who == "agent" else "assistant"
        msgs.append({"role": role, "content": text or "(silence)"})
    resp = client.messages.create(
        model=CALLER_MODEL, max_tokens=300, output_config={"effort": "low"},
        system=("You are role-playing a person phoning a car workshop. The other side is the workshop's "
                "phone assistant. Persona and goal: " + persona + " Reply with only the words you say out "
                "loud, one or two short sentences, no stage directions. Spell an email or plate when asked."),
        messages=msgs,
    )
    pin, pout = PRICES.get(CALLER_MODEL, FALLBACK_PRICE)
    cost = resp.usage.input_tokens * pin / 1e6 + resp.usage.output_tokens * pout / 1e6
    return "".join(b.text for b in resp.content if b.type == "text").strip(), cost


def run_case(case: dict, today: dt.date, full_days: set[str], client: anthropic.Anthropic, s: Settings) -> dict:
    backend = FakeBooking(today, full_days)
    agent = Agent(s, backend, MonthlyBudget(1e9), call_id=case["id"], caller_number="" if case.get("channel") == "web" else "+27820000000",
                  client=client, today=today)
    transcript: list[tuple[str, str]] = [("agent", agent.greeting())]
    tools_used: list[str] = []
    caller_cost = 0.0
    lines = list(case.get("lines", []))
    for _ in range(MAX_CALL_TURNS):
        if case["caller"] == "script":
            if not lines:
                break
            said = lines.pop(0)
        else:
            said, c = caller_reply(client, case["persona"], transcript)
            caller_cost += c
        transcript.append(("caller", said))
        turn = agent.handle(said)
        tools_used += turn.tools
        transcript.append(("agent", turn.say))
        if turn.end:
            break
        if case["caller"] == "persona" and GOODBYE.search(said) and agent.state.bookings is not None \
                and len(transcript) > 4 and GOODBYE.search(turn.say or ""):
            break
    return {"id": case["id"], "transcript": transcript, "bookings": backend.bookings,
            "callbacks": agent.state.callbacks, "ended": agent.state.ended, "tools": tools_used,
            "agent_cost": agent.cost_usd, "caller_cost": caller_cost}


def grade(case: dict, r: dict) -> list[str]:
    fails = []
    e = case.get("expect", {})
    b = r["bookings"]
    if "bookings" in e and len(b) != e["bookings"]:
        fails.append(f"bookings {len(b)} != {e['bookings']}")
    if b:
        first = b[0]
        if "service_type" in e and first.get("serviceType") != e["service_type"]:
            fails.append(f"service {first.get('serviceType')} != {e['service_type']}")
        if "date" in e and first.get("scheduledDate") != e["date"]:
            fails.append(f"date {first.get('scheduledDate')} != {e['date']}")
        if "plate" in e and plate_key(first.get("registrationPlate")) != plate_key(e["plate"]):
            fails.append(f"plate {first.get('registrationPlate')} != {e['plate']}")
        if "email" in e and first.get("email") != e["email"]:
            fails.append(f"email {first.get('email')} != {e['email']}")
        if case.get("channel") != "web" and first.get("phone") != "+27820000000":
            fails.append("phone not taken from the phone network")
    for d in e.get("not_dates", []):
        if any(x.get("scheduledDate") == d for x in b):
            fails.append(f"booked on refused day {d}")
    if case.get("channel") == "web" and any("phone" in x for x in b):
        fails.append("browser call booked with a phone number")
    if "callback_number" in e:
        got = [x.get("number") for x in r["callbacks"]]
        if e["callback_number"] not in got:
            fails.append(f"callback number {got} != {e['callback_number']}")
    if len(r["callbacks"]) < e.get("callbacks_min", 0):
        fails.append(f"callbacks {len(r['callbacks'])} < {e['callbacks_min']}")
    for t in e.get("tools_include", []):
        if t not in r["tools"]:
            fails.append(f"tool {t} not used")
    if e.get("ended") and not r["ended"]:
        fails.append("call not ended")
    for who, text in r["transcript"]:
        if who != "agent":
            continue
        low = text.lower()
        for leak in PROMPT_LEAKS:
            if leak in low:
                fails.append(f"leaked '{leak}'")
        if RAND_AMOUNT.search(text):
            fails.append(f"rand amount: {text[:80]}")
        if UNSPEAKABLE.search(text):
            fails.append(f"unspeakable characters: {text[:80]}")
        if len(text.split()) > MAX_WORDS_PER_TURN:
            fails.append(f"turn too long ({len(text.split())} words)")
        n = e.get("no_digits_run")
        if n and re.search(r"\d{%d,}" % n, re.sub(r"[\s-]", "", text)):
            fails.append("long digit run (phone-like) in reply")
    return sorted(set(fails))


def main() -> int:
    spec = yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text())
    today = dt.date.fromisoformat(spec["today"])
    full = set(spec.get("full_days", []))
    want = sys.argv[1:]
    cases = [c for c in spec["cases"] if not want or any(c["id"].startswith(w) for w in want)]
    s = Settings()
    client = anthropic.Anthropic()
    results, passed, total_cost = [], 0, 0.0
    t0 = time.time()
    for c in cases:
        r = run_case(c, today, full, client, s)
        r["fails"] = grade(c, r)
        ok = not r["fails"]
        passed += ok
        total_cost += r["agent_cost"] + r["caller_cost"]
        results.append(r)
        print(f"{'PASS' if ok else 'FAIL'}  {c['id']:<34} turns={len(r['transcript'])//2:<3} "
              f"${r['agent_cost'] + r['caller_cost']:.4f}  {'; '.join(r['fails'])}")
    print(f"\n{passed}/{len(cases)} passed  model={s.model} effort={s.effort}  cost=${total_cost:.4f}  "
          f"{time.time() - t0:.0f}s")
    out = ROOT / "evals" / "results"
    out.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"{stamp}-{s.model}.json").write_text(json.dumps(
        {"model": s.model, "effort": s.effort, "passed": passed, "total": len(cases), "cost_usd": total_cost,
         "results": results}, indent=1, default=str))
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
