#!/usr/bin/env python3
"""
One-off survey for Track B (V3): save a snapshot of every open event and its
markets to logs/events_snapshot.json, so ladder markets ("by March / by June",
"above $100k / above $110k") can be studied offline.

Read-only. Takes about 5 minutes (it pages through the events list gently).

    python tools/snapshot_events.py
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pma import orderbook  # noqa: E402

KEEP_EVENT = ["id", "slug", "title", "negRisk", "negRiskAugmented", "enableNegRisk",
              "endDate", "startDate", "volume", "liquidity", "tags"]
KEEP_MARKET = ["id", "question", "slug", "groupItemTitle", "groupItemThreshold",
               "endDate", "bestBid", "bestAsk", "lastTradePrice", "outcomes",
               "clobTokenIds", "negRisk", "closed", "active", "acceptingOrders",
               "enableOrderBook", "volume", "liquidity", "feesEnabled", "feeSchedule",
               "umaResolutionStatus", "description"]


def slim(ev):
    out = {k: ev.get(k) for k in KEEP_EVENT}
    tags = ev.get("tags") or []
    out["tags"] = [t.get("label") for t in tags if isinstance(t, dict)]
    out["markets"] = []
    for m in ev.get("markets") or []:
        if not isinstance(m, dict):
            continue
        row = {k: m.get(k) for k in KEEP_MARKET}
        if isinstance(row.get("description"), str):
            row["description"] = row["description"][:600]
        out["markets"].append(row)
    return out


def main():
    started = time.time()
    print("Downloading open events (about 5 minutes)...", flush=True)
    events = orderbook.discover_events(10000)
    snap = {
        "taken_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "events": [slim(e) for e in events if isinstance(e, dict)],
    }
    os.makedirs("logs", exist_ok=True)
    with open("logs/events_snapshot.json", "w") as f:
        json.dump(snap, f)
    n_mk = sum(len(e["markets"]) for e in snap["events"])
    multi = sum(1 for e in snap["events"] if len(e["markets"]) > 1)
    print(f"Saved {len(snap['events'])} events ({n_mk} markets, {multi} with more "
          f"than one market) to logs/events_snapshot.json in "
          f"{time.time() - started:.0f}s.")


if __name__ == "__main__":
    main()
