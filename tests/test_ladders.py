"""
Tests for ladder markets and ladder pairs (V3). No network needed.

Run with:  python -m pytest -q   (or: python tests/test_ladders.py)
"""

import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pma import config  # noqa: E402
from pma.baskets import LadderPair, ladder_pairs  # noqa: E402
from pma.ladders import find_ladders, last_number  # noqa: E402
from pma.pricing import price_pairs, tokens_for  # noqa: E402

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def mk(label, question, end="2027-03-01T00:00:00Z", bid=None, ask=None,
       outcomes=("Yes", "No"), **extra):
    m = {"groupItemTitle": label, "question": question, "endDate": end,
         "closed": False, "active": True, "acceptingOrders": True,
         "outcomes": json.dumps(list(outcomes)),
         "clobTokenIds": json.dumps([f"{label}|A", f"{label}|B"]),
         "bestBid": bid, "bestAsk": ask, "feesEnabled": False}
    m.update(extra)
    return m


def ev(markets, title="Demo", slug="demo", neg=False):
    return {"slug": slug, "title": title, "negRisk": neg, "markets": markets}


# --- number parsing ----------------------------------------------------------
def test_last_number():
    assert last_number("$1.58B") == (1.58e9, "#")
    assert last_number("1,174.5+ receiving yards") == (1174.5, "#+ receiving yards")
    assert last_number("Total Corners: O/U 7.5") == (7.5, "Total Corners: O/U #")
    assert last_number("Below 4.18%")[0] == 4.18
    assert last_number("2nd Half Total Corners: O/U 3.5")[1] == "2nd Half Total Corners: O/U #"
    assert last_number("no numbers here") is None


# --- classification ----------------------------------------------------------
def test_date_ladder_orders_earliest_deadline_first():
    lads = find_ladders(ev([
        mk("June 30, 2027", "Will X happen by June 30, 2027?", end="2027-07-01T00:00:00Z"),
        mk("December 31", "Will X happen by December 31?", end="2027-01-01T00:00:00Z"),
        mk("March 31, 2027", "Will X happen by March 31, 2027?", end="2027-04-01T00:00:00Z"),
    ]), NOW)
    assert len(lads) == 1 and lads[0].kind == "date"
    assert [r.label for r in lads[0].rungs] == ["December 31", "March 31, 2027", "June 30, 2027"]
    pairs = [(h.label, e.label) for h, e in lads[0].pairs()]
    assert ("December 31", "June 30, 2027") in pairs and len(pairs) == 3


def test_up_down_and_over_under_ladders():
    up = find_ladders(ev([mk("$100", "Will it close above $100?"),
                          mk("$120", "Will it close above $120?"),
                          mk("$110", "Will it close above $110?")]), NOW)
    assert up[0].kind == "up" and [r.key for r in up[0].rungs] == [120, 110, 100]
    down = find_ladders(ev([mk("Below 4.30%", "Will the yield go below 4.30%?"),
                            mk("Below 4.18%", "Will the yield go below 4.18%?")]), NOW)
    assert down[0].kind == "down" and [r.key for r in down[0].rungs] == [4.18, 4.30]
    ou = find_ladders(ev([mk("Total Corners: O/U 8.5", "Corners O/U 8.5", outcomes=("Over", "Under")),
                          mk("Total Corners: O/U 9.5", "Corners O/U 9.5", outcomes=("Over", "Under"))]), NOW)
    assert ou[0].kind == "up" and ou[0].rungs[0].key == 9.5
    assert ou[0].rungs[0].yes_token == "Total Corners: O/U 9.5|A"      # "Over" pays


def test_rank_ladder_is_down_even_with_a_plus_in_the_question():
    q = "Will the next model (5.6+) debut in the top {} of the leaderboard by June 30, 2027?"
    lads = find_ladders(ev([mk(f"Top {n}", q.format(n)) for n in (10, 1, 5, 3)]), NOW)
    assert len(lads) == 1 and lads[0].kind == "down"
    assert [r.key for r in lads[0].rungs] == [1, 3, 5, 10]             # Top 1 is hardest
    assert ("Top 1", "Top 10") in [(h.label, e.label) for h, e in lads[0].pairs()]
    # A "+" outside the label no longer makes a threshold rung "up".
    assert find_ladders(ev([mk("$100", "Token v2+: price $100?"), mk("$120", "Token v2+: price $120?")]), NOW) == []
    # Two different players told apart by a number are not a ladder.
    assert find_ladders(ev([mk("E. Pettersson (40)", "Will E. Pettersson (40) score 50+ goals?"),
                            mk("E. Pettersson (25)", "Will E. Pettersson (25) score 50+ goals?")]), NOW) == []
    pct = find_ladders(ev([mk("40%+", "Will the model (5.6+) score 40%+?"), mk("50%+", "Will the model (5.6+) score 50%+?")]), NOW)
    assert pct[0].kind == "up" and [r.key for r in pct[0].rungs] == [50, 40]


def test_groups_by_subject_and_skips_what_it_cannot_order():
    lads = find_ladders(ev([mk("Ana: 2+ shots", "Ana: 2+ shots"), mk("Ana: 3+ shots", "Ana: 3+ shots"),
                            mk("Bo: 1+ saves", "Bo: 1+ saves")]), NOW)
    assert len(lads) == 1 and lads[0].stem == "Ana: #+ shots"
    # negRisk events, spreads with team outcomes, past or closed markets are skipped.
    assert find_ladders(ev([mk("$1", "above $1"), mk("$2", "above $2")], neg=True), NOW) == []
    assert find_ladders(ev([mk("Spread -1.5", "Spread: Rams (-1.5)", outcomes=("Rams", "Jets")),
                            mk("Spread -2.5", "Spread: Rams (-2.5)", outcomes=("Rams", "Jets"))]), NOW) == []
    assert find_ladders(ev([mk("$1", "above $1", end="2026-01-01T00:00:00Z"),
                            mk("$2", "above $2")]), NOW) == []


# --- pairs and pricing -------------------------------------------------------
def test_ladder_pairs_prefilter_on_quotes():
    e = ev([mk("$100", "above $100?", bid=0.60, ask=0.62),
            mk("$110", "above $110?", bid=0.63, ask=0.66)])         # hard bid 0.63 > easy ask 0.62
    lps = ladder_pairs([e], NOW, slack=0.0, limit=10)
    assert len(lps) == 1 and abs(lps[0].quoted_edge - 0.01) < 1e-9
    assert lps[0].tokens() == ["$100|A", "$110|B"]                  # YES easy, NO hard
    e2 = ev([mk("$100", "above $100?", bid=0.60, ask=0.62),
             mk("$110", "above $110?", bid=0.50, ask=0.55)])
    assert ladder_pairs([e2], NOW, slack=0.02, limit=10) == []


def test_ladder_pair_prices_as_a_set_paying_one_dollar():
    lad = find_ladders(ev([mk("$100", "above $100?"), mk("$110", "above $110?")]), NOW)[0]
    hard, easy = next(lad.pairs())
    lp = LadderPair(lad, hard, easy, now=NOW)
    books = {"$100|A": [(0.40, 1000)], "$110|B": [(0.55, 1000)]}     # 0.95 for $1
    old = config.MIN_NET_PROFIT
    config.MIN_NET_PROFIT = 0.0
    try:
        found, rows, priced, unpriced = price_pairs([(lp, lp.side)], books, cap=95)
    finally:
        config.MIN_NET_PROFIT = old
    assert len(found) == 1 and found[0].side == "LADDER"
    assert abs(found[0].shares - 100) < 1e-6 and abs(found[0].net_profit - 5.0) < 1e-6
    assert [p["outcome"] for p in found[0].per_leg_plan] == ["YES $100", "NO $110"]
    assert rows[0]["side"] == "LADDER" and rows[0]["legs"] == 2
    assert tokens_for([(lp, lp.side)]) == ["$100|A", "$110|B"]
    # Same books summing above $1: no gap, but still priced and logged.
    found, rows, _, _ = price_pairs([(lp, lp.side)], {"$100|A": [(0.46, 1000)], "$110|B": [(0.55, 1000)]}, cap=95)
    assert found == [] and len(rows) == 1 and rows[0]["edge_pct"] < 0
    # A missing book leaves the pair unpriced.
    _, _, _, unpriced = price_pairs([(lp, lp.side)], {"$100|A": [(0.4, 10)]}, cap=95)
    assert unpriced["LADDER"] == 1


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  PASS  {fn.__name__}")
    print(f"\n{len(fns)}/{len(fns)} tests passed.")
