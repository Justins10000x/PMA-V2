#!/usr/bin/env python3
"""Survey ladder markets in logs/events_snapshot.json using the quoted prices
saved with it. A pair (HARD implies EASY) is out of order when someone bids
more for HARD than EASY is offered at: bid(HARD) > ask(EASY)."""

import json
import os
import sys
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pma.ladders import find_ladders  # noqa: E402


def f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main(path="logs/events_snapshot.json"):
    snap = json.load(open(path))
    now = datetime.fromisoformat(snap["taken_at"].replace("Z", "+00:00"))
    ladders = []
    for ev in snap["events"]:
        ladders += find_ladders(ev, now)
    kinds = Counter(l.kind for l in ladders)
    rungs = sum(len(l.rungs) for l in ladders)
    pairs = sum(len(l.rungs) * (len(l.rungs) - 1) // 2 for l in ladders)
    print(f"{len(ladders)} ladders in {len({l.slug for l in ladders})} events: {dict(kinds)}; "
          f"{rungs} markets, {pairs} ordered pairs")
    out, quoted = [], 0
    for l in ladders:
        for hard, easy in l.pairs():
            hb, ea = f(hard.market.get("bestBid")), f(easy.market.get("bestAsk"))
            if hb is None or ea is None or ea <= 0:
                continue
            quoted += 1
            if hb > ea:
                ends = [e for e in (hard.end, easy.end) if e]
                days = (max(ends) - now).total_seconds() / 86400 if ends else None
                out.append((hb - ea, l, hard, easy, hb, ea, days))
    out.sort(key=lambda t: t[0], reverse=True)
    print(f"{quoted} pairs with both quotes; {len(out)} out of order on quoted prices (before fees and depth)\n")
    by_kind = Counter(t[1].kind for t in out)
    print("out of order by kind:", dict(by_kind))
    for edge, l, hard, easy, hb, ea, days in out[:30]:
        d = "?" if days is None else f"{days:.0f}d"
        print(f"{edge*100:5.1f}c  {l.kind:<4} {d:>5}  {l.title[:48]:<48} | hard {hard.label[:22]} bid {hb} > easy {easy.label[:22]} ask {ea}")


if __name__ == "__main__":
    main(*sys.argv[1:])
