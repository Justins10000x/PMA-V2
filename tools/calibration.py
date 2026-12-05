#!/usr/bin/env python3
"""
Calibration study: are Polymarket's prices right?

For every resolved market in logs/calib/ (from tools/collect_resolved.py), take
the price of its first outcome a fixed time before it resolved (1, 7 and 30
days), then compare prices with what happened:

  calibration   in each price band, how often did the outcome happen?
  slope         logistic fit of outcome on logit(price): 1 = calibrated,
                above 1 = prices too cautious (longshots overpriced,
                favourites underpriced), below 1 = prices too extreme
  returns       average return from buying at that price and holding to
                resolution, before fees and spread
  splits        thin vs liquid markets, negRisk legs vs standalone, category

Confidence intervals resample whole events, because outcomes within an event
are linked (in a negRisk event exactly one leg wins).

    python tools/calibration.py              # rebuild snapshots + report
    python tools/calibration.py --cached     # reuse logs/calib/snapshots.json
"""

import argparse
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

DIR = "logs/calib"
HORIZONS = [1, 7, 30]                  # days before the scheduled end date
MAX_STALE_DAYS = 2.0                   # snapshot price must be this fresh
BINS = [0, .02, .05, .10, .20, .30, .40, .50, .60, .70, .80, .90, .95, .98, 1.0001]
REPS = 400
RNG = np.random.default_rng(7)


def parse_time(s):
    if not s or not isinstance(s, str):
        return None
    s = s.strip().replace(" ", "T").replace("Z", "+00:00")
    if s.endswith("+00"):
        s += ":00"
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def category(tags):
    t = set(tags or [])
    if "Sports" in t or "Games" in t:
        return "Sports"
    if "Crypto" in t or "Crypto Prices" in t:
        return "Crypto"
    if t & {"Politics", "Elections", "US Election", "Global Elections", "World Elections"}:
        return "Politics"
    if t & {"Finance", "Economy", "Stocks", "Equities", "Fed", "Inflation"}:
        return "Economy & finance"
    if t & {"Culture", "Awards", "Movies", "Music", "Tech", "AI"}:
        return "Culture & tech"
    return "Other"


def build_snapshots():
    markets = {}
    for line in open(f"{DIR}/markets.jsonl"):
        m = json.loads(line)
        if m.get("token"):
            markets[m["token"]] = m
    rows, skipped = [], defaultdict(int)
    for line in open(f"{DIR}/history.jsonl"):
        h = json.loads(line)
        m = markets.get(h["token"])
        pts = h.get("points") or []
        if not m or not pts:
            skipped["no history"] += 1
            continue
        # Snapshots are anchored on the SCHEDULED end date, known in advance,
        # and a market counts at a horizon only if it was still open then
        # (also known at the time). Anchoring on the actual closing time
        # would leak the outcome: markets that resolve Yes early close early.
        t_end = parse_time(m.get("end"))
        t_close = parse_time(m.get("closed_time")) or t_end
        if t_end is None:
            skipped["no scheduled end date"] += 1
            continue
        t_res = t_close
        pts = sorted((p for p in pts if p[0] is not None and p[1] is not None), key=lambda p: p[0])
        ts = np.array([p[0] for p in pts], dtype=float)
        px = np.array([p[1] for p in pts], dtype=float)
        snap = {}
        for hd in HORIZONS:
            target = t_end - hd * 86400
            if t_close <= target:
                continue                      # already resolved by then
            i = np.searchsorted(ts, target, side="right") - 1
            if i < 0 or target - ts[i] > MAX_STALE_DAYS * 86400:
                continue
            p = float(px[i])
            if 0 <= p <= 1:
                snap[str(hd)] = p
        if not snap:
            skipped["no fresh price at any horizon"] += 1
            continue
        rows.append({
            "event": m["event_id"], "won": int(bool(m["first_outcome_won"])),
            "neg_risk": int(bool(m.get("neg_risk"))), "volume": m.get("volume") or 0.0,
            "cat": category(m.get("tags")), "month": m["_month"], "p": snap,
            # Days the market closed before its scheduled end. Large = it
            # resolved early, so its closing time depended on the outcome.
            "early_days": (t_end - t_close) / 86400,
            "q": (m.get("question") or "")[:120],
        })
    json.dump({"rows": rows, "skipped": skipped}, open(f"{DIR}/snapshots.json", "w"))
    return rows, dict(skipped)


# ---------------------------------------------------------------- statistics
def event_index(events):
    uniq, inv = np.unique(np.array(events, dtype=object).astype(str), return_inverse=True)
    return inv, len(uniq)


def boot_weights(n_events):
    """REPS x n_events resampling counts (each row sums to n_events)."""
    return RNG.multinomial(n_events, np.full(n_events, 1.0 / n_events), size=REPS)


def calib_table(p, y, ev, n_ev, W):
    b = np.digitize(p, BINS) - 1
    out = []
    for k in range(len(BINS) - 1):
        sel = b == k
        if sel.sum() == 0:
            continue
        cnt = np.bincount(ev[sel], minlength=n_ev).astype(float)
        hit = np.bincount(ev[sel], weights=y[sel], minlength=n_ev)
        pr = np.bincount(ev[sel], weights=p[sel], minlength=n_ev)
        bc, bh = W @ cnt, W @ hit
        ok = bc > 0
        freq_b = bh[ok] / bc[ok]
        ret = np.bincount(ev[sel], weights=y[sel] / np.maximum(p[sel], 1e-3), minlength=n_ev)
        ret_b = (W @ ret)[ok] / bc[ok] - 1
        out.append({
            "bin": f"{BINS[k]:.2f}-{min(BINS[k+1], 1):.2f}", "n": int(sel.sum()),
            "events": int((cnt > 0).sum()),
            "price": float(pr.sum() / cnt.sum()), "freq": float(hit.sum() / cnt.sum()),
            "freq_lo": float(np.percentile(freq_b, 2.5)), "freq_hi": float(np.percentile(freq_b, 97.5)),
            "ret": float(ret.sum() / cnt.sum() - 1),
            "ret_lo": float(np.percentile(ret_b, 2.5)), "ret_hi": float(np.percentile(ret_b, 97.5)),
        })
    return out


def logit(p):
    p = np.clip(p, 0.01, 0.99)
    return np.log(p / (1 - p))


def fit_logistic(x, y, w):
    """Weighted logistic regression y ~ a + b x by IRLS. Returns (a, b)."""
    beta = np.array([0.0, 1.0])
    X = np.column_stack([np.ones_like(x), x])
    for _ in range(25):
        eta = X @ beta
        mu = 1 / (1 + np.exp(-eta))
        s = np.maximum(mu * (1 - mu), 1e-9) * w
        H = X.T @ (X * s[:, None])
        g = X.T @ (w * (y - mu))
        step = np.linalg.solve(H, g)
        beta = beta + step
        if np.abs(step).max() < 1e-8:
            break
    return beta


def slope(p, y, ev, n_ev, W, lo=0.02, hi=0.98):
    sel = (p >= lo) & (p <= hi)
    if sel.sum() < 50:
        return None
    x, yy, e = logit(p[sel]), y[sel], ev[sel]
    a, b = fit_logistic(x, yy, np.ones_like(x))
    bs = []
    for r in range(min(REPS, 200)):
        w = W[r][e].astype(float)
        if w.sum() == 0:
            continue
        bs.append(fit_logistic(x, yy, w)[1])
    return {"n": int(sel.sum()), "a": float(a), "b": float(b),
            "b_lo": float(np.percentile(bs, 2.5)), "b_hi": float(np.percentile(bs, 97.5))}


def brier(p, y):
    return float(np.mean((p - y) ** 2))


def summarise(rows, hd, label, pick=lambda r: True, full=False):
    rs = [r for r in rows if str(hd) in r["p"] and pick(r)]
    if len(rs) < 100:
        return None
    p = np.array([r["p"][str(hd)] for r in rs])
    y = np.array([r["won"] for r in rs], dtype=float)
    ev, n_ev = event_index([r["event"] for r in rs])
    W = boot_weights(n_ev)
    mid = (p >= 0.02) & (p <= 0.98)
    res = {"label": label, "horizon": hd, "n": len(rs), "events": n_ev,
           "brier": brier(p, y), "brier_mid": brier(p[mid], y[mid]) if mid.any() else None,
           "n_mid": int(mid.sum()), "slope": slope(p, y, ev, n_ev, W)}
    if full:
        res["table"] = calib_table(p, y, ev, n_ev, W)
    return res


MIN_VOLUME = 20000          # below this, recorded prices are often the
                            # midpoint of a very wide spread, not a probability


def clean(r):
    return r["volume"] >= MIN_VOLUME


def print_table(m):
    s = m["slope"]
    print(f"\n=== {m['label']}, {m['horizon']} day(s) before resolution: {m['n']} markets, "
          f"{m['events']} events; Brier {m['brier']:.4f} (2-98c only: {m['brier_mid']:.4f}, "
          f"n={m['n_mid']}); slope {s['b']:.3f} [{s['b_lo']:.3f}, {s['b_hi']:.3f}], intercept {s['a']:.3f}")
    print(f"{'band':<10}{'n':>7}{'events':>8}{'price':>8}{'actual':>8}{'95% CI':>16}{'return':>9}{'95% CI':>18}")
    for t in m["table"]:
        print(f"{t['bin']:<10}{t['n']:>7}{t['events']:>8}{t['price']:>8.3f}{t['freq']:>8.3f}"
              f"   [{t['freq_lo']:.3f},{t['freq_hi']:.3f}]{t['ret']:>+9.1%}   [{t['ret_lo']:+.1%},{t['ret_hi']:+.1%}]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cached", action="store_true")
    args = ap.parse_args()
    if args.cached and os.path.exists(f"{DIR}/snapshots.json"):
        d = json.load(open(f"{DIR}/snapshots.json"))
        rows, skipped = d["rows"], d["skipped"]
    else:
        rows, skipped = build_snapshots()
    print(f"{len(rows)} markets with a price snapshot (skipped {skipped}); "
          f"{sum(1 for r in rows if clean(r))} traded ${MIN_VOLUME:,}+")
    vols = np.array([r["volume"] for r in rows])
    t1, t2 = np.percentile(vols, [33.3, 66.7])
    results = {"n_markets": len(rows), "min_volume": MIN_VOLUME,
               "volume_terciles": [float(t1), float(t2)], "main": [], "splits": []}
    for hd in HORIZONS:
        m = summarise(rows, hd, f"${MIN_VOLUME // 1000}k+ traded", clean, full=True)
        results["main"].append(m)
        print_table(m)

    hd = 7
    splits = [
        ("All markets, no volume filter", lambda r: True, False),
        ("Volume: lowest third", lambda r: r["volume"] < t1, True),
        ("Volume: middle third", lambda r: t1 <= r["volume"] < t2, True),
        ("Volume: highest third", lambda r: r["volume"] >= t2, True),
        ("Clean: $100k+ traded", lambda r: r["volume"] >= 100000, False),
        ("Clean: negRisk legs", lambda r: clean(r) and r["neg_risk"] == 1, False),
        ("Clean: standalone markets", lambda r: clean(r) and r["neg_risk"] == 0, False),
    ] + [(f"Clean: {c}", (lambda c: lambda r: clean(r) and r["cat"] == c)(c), False)
         for c in ["Sports", "Politics", "Crypto", "Economy & finance", "Culture & tech", "Other"]]
    print(f"\n=== comparisons, {hd} days before the scheduled end (volume terciles "
          f"at ${t1:,.0f} and ${t2:,.0f})")
    for label, pick, full in splits:
        s = summarise(rows, hd, label, pick, full=full)
        if not s:
            continue
        results["splits"].append(s)
        sl = s["slope"]
        sl_txt = "-" if not sl else f"{sl['b']:.3f} [{sl['b_lo']:.3f}, {sl['b_hi']:.3f}]"
        print(f"{label:<34} n={s['n']:>6} events={s['events']:>5}  Brier(2-98c) "
              f"{(s['brier_mid'] or 0):.4f}  slope {sl_txt}")
    json.dump(results, open(f"{DIR}/results.json", "w"), indent=1)


if __name__ == "__main__":
    main()
