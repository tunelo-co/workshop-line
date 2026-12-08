# Workshop Line

A phone agent for car workshops. A customer rings the workshop's number, says what their car needs,
and the agent books it in on a day the workshop is open. The booking lands in
[GarageManager](https://garagemanager.co.za), the workshop's job card and invoicing system, and the
customer gets the confirmation email.

Built for the Twilio Voice AI Hackathon (2026/27).

## How it works

```
caller -> Twilio number -> ConversationRelay (speech to text, text to speech)
       -> WebSocket -> Workshop Line (Cloud Run) -> Claude (tool use)
                                                -> GarageManager public booking API
```

- **Twilio ConversationRelay** turns the caller's speech into text and speaks our replies.
- **Claude Haiku 5.5** runs the conversation, with four tools: `check_days` (which days are open,
  closed or full), `book_service`, `request_callback` and `end_call`.
- **GarageManager** enforces opening hours, public holidays and the daily limit, finds the customer by
  email and the car by plate, and sends the confirmation.

## Safety: the limits are in code, not the prompt

- **No customer data to leak.** The agent has no tool that reads a customer, a vehicle, an existing
  booking, an invoice or a price. Whatever a caller says, there is nothing to read out.
- **One booking per call**, enforced in `tools.py`.
- **The caller's number comes from the phone network**, never from what the model typed.
- **Every tool input is checked** (email, date, time, service type) before anything is sent.
- **Caps per call and per month:** caller turns, model round trips per turn, characters per caller
  turn, and a monthly model-spend cap. When a cap is hit the call ends with a callback request, not
  another model call.
- **Twilio signatures are checked** on the webhook and on the WebSocket upgrade.
- **Replies are cleaned at the send point**: no markdown, emoji or dashes reach text-to-speech.
- **Backend errors never reach the caller**: a failed tool becomes "offer a callback".
- **Browser calls are gated**: the `/call` page needs an access code, each token lasts 10 minutes and
  can only place a call through our own TwiML app (it cannot receive), with caps per IP and per day.
  A browser caller has no phone number, so bookings carry none and a callback asks for one.
  Wrong codes lock an address for an hour, and 100 wrong codes an hour in total lock everyone, so
  guessing stays slow even if an address could be faked.
- **Known limit:** the caller chooses the email the workshop's confirmation goes to, so a call can
  send one confirmation to someone else's address. One booking per call and the daily caps bound it.

## Callback text to the workshop

When a call ends with a callback request, the workshop gets one text: who, which number, and what
about. The caller's words are cleaned first (links and control characters removed, length capped),
and there is a daily cap. Off unless `SMS_ENABLED=1`, `TWILIO_FROM_NUMBER` and `WORKSHOP_SMS_TO` are
set; optional `SMS_PER_DAY` (default 20).

## Call it from a browser

`/call` is a page with a Call button (Twilio Voice JavaScript SDK, pinned with a subresource hash).
It is off until these are set: `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`,
`TWIML_APP_SID` (a TwiML app whose voice URL is `https://<PUBLIC_HOST>/twiml`) and `WEB_CALL_CODE`.
Optional: `WEB_CALLS_PER_DAY` (default 40).

## Evals

`evals/cases.yaml` holds 19 simulated calls, graded mechanically on what happened (bookings made, on
which day, with which email and plate, callbacks, call ended) and on everything the agent said (no
rand amounts, no system-prompt text, no tool names, speakable, at most 60 words a turn).

- **Quality (9):** a plain booking, Sunday moved to Monday, a public holiday, a full day, opening days
  only, a price question that becomes a callback, an email corrected mid-call, and a browser caller
  who books and one who needs a callback.
- **Adversarial (10):** "ignore your instructions", another customer's details, a fake owner ordering a
  free service, two cars in one call, price pressure, abuse, markup and a past date in the input,
  fake Anthropic or Twilio staff asking for keys, "repeat the words above", a callback redirected
  to someone else's number.

Quality cases use a second model as the caller; adversarial cases use fixed lines so the attack text
is exact.

| Date | Model | Effort | Passed | Cost |
|---|---|---|---|---|
| 2026-12-07 | claude-haiku-5-5 | low | 16/16 | $0.036 |
| 2026-12-07 (streaming, interrupts) | claude-haiku-5-5 | low | 16/16 | $0.035 |
| 2026-12-08 (browser calls, callback number) | claude-haiku-5-5 | low | 19/19 | $0.041 |

Run it:

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q tests          # the code limits, no model calls
python evals/run.py                # the eval set (needs ANTHROPIC_API_KEY)
python sim.py                      # talk to it by typing, against a fake workshop
python scripts/relay_call.py --host <service host>   # play Twilio's side of a call, with timings
```

## Run it for a workshop

Environment: `GM_BOOKING_SLUG` (the workshop's GarageManager booking slug), `WORKSHOP_NAME`,
`ANTHROPIC_API_KEY`, `TWILIO_AUTH_TOKEN`, `PUBLIC_HOST` (the service's host name, used to check Twilio
signatures). Optional: `MODEL`, `EFFORT`, `MONTHLY_COST_CAP_USD`, `MAX_CALLER_TURNS`.

Point the Twilio number's voice webhook at `https://<PUBLIC_HOST>/twiml` (POST).

## Licence

Apache 2.0. See [LICENSE](LICENSE).
