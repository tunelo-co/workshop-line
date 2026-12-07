"""Talk to the agent by typing, as if you were the caller. No phone line needed.

  python sim.py              # fake workshop backend (nothing is booked anywhere)
  python sim.py --live       # real GarageManager booking API (needs GM_BOOKING_SLUG)
"""
from __future__ import annotations

import argparse
import datetime as dt
from zoneinfo import ZoneInfo

from workshop_line.agent import Agent, MonthlyBudget
from workshop_line.booking import GarageManagerBooking
from workshop_line.config import Settings
from workshop_line.fake_backend import FakeBooking


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--caller", default="+27820000000")
    args = ap.parse_args()
    s = Settings()
    today = dt.datetime.now(ZoneInfo("Africa/Johannesburg")).date()
    backend = GarageManagerBooking(s.gm_base, s.booking_slug) if args.live else FakeBooking(today)
    agent = Agent(s, backend, MonthlyBudget(s.monthly_cost_cap_usd), call_id="sim", caller_number=args.caller)
    print(f"AGENT: {agent.greeting()}")
    while True:
        try:
            said = input("YOU:   ")
        except (EOFError, KeyboardInterrupt):
            break
        turn = agent.handle(said)
        print(f"AGENT: {turn.say}   [{', '.join(turn.tools) or 'no tools'}; ${turn.cost_usd:.5f}]")
        if turn.end:
            break
    print(f"\nbookings: {agent.state.bookings}\ncallbacks: {agent.state.callbacks}\ncost: ${agent.cost_usd:.5f}")


if __name__ == "__main__":
    main()
