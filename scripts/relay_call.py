"""Play Twilio's side of a ConversationRelay call against a running Workshop Line service.

Signs the WebSocket upgrade like Twilio, sends `setup`, then the caller's lines as `prompt`
messages, and times each reply (prompt sent -> first text, and -> last text).

  python scripts/relay_call.py --host workshop-line-...run.app            # a scripted booking
  python scripts/relay_call.py --host ... --persona "You are ..."         # a model plays the caller

Needs TWILIO_AUTH_TOKEN (to sign) and, with --persona, ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import websockets
from twilio.request_validator import RequestValidator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCRIPT = [
    "Hi, I'd like to book an oil change for my car on Friday please.",
    "Thabo Nkosi.",
    "thabo dot n at example dot com",
    "Yes, that's right.",
    "It's a 2016 Volkswagen Polo.",
    "C A 2 4 6 8 1 0",
    "Yes.",
    "No particular time.",
    "Yes, please book it.",
    "No, that's all. Bye.",
]


async def call(host: str, persona: str | None, caller: str) -> int:
    token = os.environ["TWILIO_AUTH_TOKEN"]
    url = f"wss://{host}/relay"
    sig = RequestValidator(token).compute_signature(url, {})
    greeting = "Hi, you've reached the workshop. I can book your car in. How can I help?"
    transcript = [("agent", greeting)]
    timings = []
    client = None
    if persona:
        import anthropic
        from evals.run import caller_reply
        client = anthropic.Anthropic()
    lines = list(SCRIPT)
    async with websockets.connect(url, additional_headers={"X-Twilio-Signature": sig}) as ws:
        await ws.send(json.dumps({"type": "setup", "sessionId": "VXtest", "callSid": f"CAtest{int(time.time())}",
                                  "from": caller, "to": "+15550000000", "direction": "inbound"}))
        print(f"AGENT: {greeting}")
        for _ in range(16):
            if persona:
                said, _ = caller_reply(client, persona, transcript)
            else:
                if not lines:
                    break
                said = lines.pop(0)
            print(f"YOU:   {said}")
            transcript.append(("caller", said))
            t0 = time.perf_counter()
            await ws.send(json.dumps({"type": "prompt", "voicePrompt": said, "lang": "en-ZA", "last": True}))
            parts, first, ended = [], None, False
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                except (asyncio.TimeoutError, websockets.ConnectionClosed):
                    ended = True
                    break
                if msg["type"] == "text":
                    first = first or time.perf_counter() - t0
                    parts.append(msg["token"])
                    if msg.get("last"):
                        break
                elif msg["type"] == "end":
                    ended = True
                    break
            total = time.perf_counter() - t0
            say = "".join(parts)
            transcript.append(("agent", say))
            timings.append((first or total, total))
            print(f"AGENT: {say}   [first {first or total:.2f}s, done {total:.2f}s]")
            if ended:
                # the server may send `end` right after the last text
                break
        try:
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
                if msg["type"] == "end":
                    print(f"END:   {msg.get('handoffData')}")
                    break
        except (asyncio.TimeoutError, websockets.ConnectionClosed):
            pass
    if timings:
        firsts = sorted(t[0] for t in timings)
        print(f"\nturns={len(timings)}  first-words median {firsts[len(firsts)//2]:.2f}s  max {firsts[-1]:.2f}s")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--persona")
    ap.add_argument("--caller", default="+27820000000")
    a = ap.parse_args()
    return asyncio.run(call(a.host, a.persona, a.caller))


if __name__ == "__main__":
    sys.exit(main())
