#!/usr/bin/env python3
"""
Calibration study, step 1: collect resolved Polymarket markets and their price
histories into logs/calib/.

  1. Resolved events, month by month (June 2025 to mid-November 2026), up to
     600 a month with at least $1,000 traded; up to 20 markets per event.
     Kept only when the market resolved cleanly to Yes or No.
  2. The full price history of each market's YES token, in 12-hour steps.

Read-only and resumable: it saves as it goes, so if it stops (Ctrl+C, sleep,
lost Wi-Fi), run it again and it carries on. Takes a few hours; run it in its
own terminal tab. Paced at about 4 requests a second, far below Polymarket's
published limit of 200 per 10 seconds for price history.

    python tools/collect_resolved.py
"""

import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pma import config, orderbook  # noqa: E402

OUT = "logs/calib"
EVENTS = f"{OUT}/markets.jsonl"
HISTORY = f"{OUT}/history.jsonl"
MONTHS = [(2025, m) for m in range(6, 13)] + [(2026, m) for m in range(1, 12)]
LAST_END = datetime(2026, 11, 15, tzinfo=timezone.utc)
PER_MONTH = 600
PER_EVENT = 20
MIN_VOLUME = 1000
PAUSE = 0.25
DATA_API = "https://data-api.polymarket.com"


def fetch(url, tries=6):
    """GET with retries; waits out lost connections instead of failing."""
    for attempt in range(tries):
        try:
            return orderbook._fetch(url)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 422):
                raise
            time.sleep(min(60, 5 * 2 ** attempt))
        except Exception as e:  # noqa: BLE001
            if orderbook.is_network_error(e):
                print(f"  no connection ({e!r}); waiting 60s", flush=True)
                time.sleep(60)
            else:
                time.sleep(min(60, 5 * 2 ** attempt))
    raise RuntimeError(f"giving up on {url}")


def as_list(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def winner(m):
    """'yes' / 'no' for a clean binary resolution, else None."""
    prices = as_list(m.get("outcomePrices"))
    outs = [str(o).strip().lower() for o in as_list(m.get("outcomes"))]
    if len(prices) != 2 or len(outs) != 2:
        return None
    try:
        p = [float(x) for x in prices]
    except ValueError:
        return None
    if sorted(p) != [0.0, 1.0]:
        return None
    won = outs[p.index(1.0)]
    first = outs[0]
    return "yes" if won == first else "no"   # relative to the FIRST outcome's token


def slim_market(ev, m, rng):
    w = winner(m)
    ids = as_list(m.get("clobTokenIds"))
    if w is None or len(ids) != 2 or m.get("closed") is not True:
        return None
    def num(k):
        try:
            return float(m.get(k))
        except (TypeError, ValueError):
            return None
    return {
        "event_id": ev.get("id"), "event_slug": ev.get("slug"), "event_title": ev.get("title"),
        "event_neg_risk": bool(ev.get("negRisk")),
        "event_markets": len(as_list(ev.get("markets"))),
        "tags": [t.get("label") for t in ev.get("tags") or [] if isinstance(t, dict)],
        "market_id": m.get("id"), "question": m.get("question"),
        "group_item": m.get("groupItemTitle"), "outcomes": as_list(m.get("outcomes")),
        "token": str(ids[0]), "first_outcome_won": w == "yes",
        "start": m.get("startDate") or ev.get("startDate"), "end": m.get("endDate"),
        "closed_time": m.get("closedTime"), "volume": num("volumeNum") or num("volume"),
        "liquidity": num("liquidityNum") or num("liquidity"),
        "neg_risk": bool(m.get("negRisk")),
    }


def collect_events():
    os.makedirs(OUT, exist_ok=True)
    done_months, seen = set(), set()
    if os.path.exists(EVENTS):
        for line in open(EVENTS):
            r = json.loads(line)
            done_months.add(r["_month"])
            seen.add(r["market_id"])
    rng = random.Random(42)
    for y, mo in MONTHS:
        key = f"{y}-{mo:02d}"
        if key in done_months:
            continue
        start = datetime(y, mo, 1, tzinfo=timezone.utc)
        end = datetime(y + (mo == 12), mo % 12 + 1, 1, tzinfo=timezone.utc)
        end = min(end, LAST_END)
        if start >= end:
            continue
        events, cursor = [], None
        while len(events) < PER_MONTH:
            params = [("closed", "true"), ("limit", "50"), ("version", "v1"), ("version", "v2"),
                      ("end_date_min", start.strftime("%Y-%m-%dT%H:%M:%SZ")),
                      ("end_date_max", end.strftime("%Y-%m-%dT%H:%M:%SZ")),
                      ("volume_min", str(MIN_VOLUME))]
            if cursor:
                params.append(("after_cursor", cursor))
            page = fetch(f"{config.GAMMA_API}/events/keyset?{urllib.parse.urlencode(params)}")
            batch = page.get("events", []) if isinstance(page, dict) else page
            events += [e for e in batch if isinstance(e, dict)]
            cursor = page.get("next_cursor") if isinstance(page, dict) else None
            if not batch or not cursor:
                break
            time.sleep(PAUSE)
        rows = []
        for ev in events[:PER_MONTH]:
            ms = [m for m in as_list(ev.get("markets")) if isinstance(m, dict)]
            if len(ms) > PER_EVENT:
                ms = rng.sample(ms, PER_EVENT)
            for m in ms:
                r = slim_market(ev, m, rng)
                if r and r["market_id"] not in seen:
                    seen.add(r["market_id"])
                    r["_month"] = key
                    rows.append(r)
        with open(EVENTS, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
            if not rows:     # remember an empty month too
                f.write(json.dumps({"_month": key, "market_id": f"_empty_{key}"}) + "\n")
        print(f"{key}: {len(events[:PER_MONTH])} events -> {len(rows)} resolved markets", flush=True)


def collect_history():
    markets = [json.loads(l) for l in open(EVENTS)]
    tokens = [m["token"] for m in markets if m.get("token")]
    done = set()
    if os.path.exists(HISTORY):
        for line in open(HISTORY):
            done.add(json.loads(line)["token"])
    todo = [t for t in dict.fromkeys(tokens) if t not in done]
    print(f"price histories: {len(done)} saved, {len(todo)} to fetch "
          f"(about {len(todo) * (PAUSE + 0.15) / 3600:.1f} hours)", flush=True)
    started = time.time()
    with open(HISTORY, "a") as f:
        for i, tok in enumerate(todo, 1):
            points, cursor = [], None
            try:
                while True:
                    q = {"token_id": tok, "interval": "max", "bucket_seconds": 43200}
                    if cursor:
                        q["cursor"] = cursor
                    page = fetch(f"{DATA_API}/v2/prices-history?{urllib.parse.urlencode(q)}")
                    points += [[p.get("timestamp"), p.get("price")] for p in page.get("data", [])]
                    pg = page.get("pagination") or {}
                    cursor = pg.get("next_cursor")
                    if not pg.get("has_more") or not cursor:
                        break
                    time.sleep(PAUSE)
            except Exception as e:  # noqa: BLE001
                points = None
                print(f"  skipped one market ({e!r})", flush=True)
            f.write(json.dumps({"token": tok, "points": points}) + "\n")
            if i % 200 == 0:
                f.flush()
                rate = i / (time.time() - started)
                print(f"  {i}/{len(todo)} ({rate:.1f}/s, about "
                      f"{(len(todo) - i) / rate / 60:.0f} min left)", flush=True)
            time.sleep(PAUSE)
    print("done.", flush=True)


if __name__ == "__main__":
    print("Step 1 of 2: resolved events, month by month", flush=True)
    collect_events()
    print("Step 2 of 2: price histories", flush=True)
    collect_history()
