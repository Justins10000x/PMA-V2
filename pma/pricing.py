"""
Pricing a set of watched pairs against a batch of order books. Shared by the
full scan (every watched pair, about once a minute) and the fast watcher (the
pairs closest to a gap, every few seconds).
"""

from __future__ import annotations

from collections import Counter
from typing import Dict, List, Tuple

from . import config, orderbook, scanlog
from .arbitrage import annualised_pct, evaluate_group, top_of_book


def tokens_for(pairs) -> List[str]:
    tokens = []
    for cand, side in pairs:
        if hasattr(cand, "tokens"):            # a ladder pair
            tokens += cand.tokens()
            continue
        pick = orderbook.yes_token_id if side == "YES" else orderbook.no_token_id
        tokens += [pick(m) for m in cand.markets]
    return [t for t in tokens if t]


def position_cap(session) -> float:
    cap = min(config.PER_POSITION_MAX, config.MAX_EXPOSURE - session.committed)
    return cap if cap > 0 else config.PER_POSITION_MAX


def price_pairs(pairs, books: Dict, cap: float):
    """Returns (gaps best first, log rows, [(cand, side, edge_pct)], unpriced by side)."""
    found, rows, priced, unpriced = [], [], [], Counter()
    for cand, side in pairs:
        if hasattr(cand, "build"):              # a ladder pair
            legs, payout = cand.build(books), cand.payout
        else:
            legs = orderbook.build_legs(cand, books, side)
            payout = 1.0 if side == "YES" else float(len(legs) - 1)
        if len(legs) < 2:
            unpriced[side] += 1
            continue
        opp = evaluate_group(cand.slug, legs, per_position_max=cap,
                             min_net_profit=config.MIN_NET_PROFIT,
                             payout_per_set=payout, side=side)
        if opp:
            opp.days_to_resolution = cand.days
            opp.annualised_pct = annualised_pct(opp.margin_pct, cand.days)
            opp.has_catch_all = cand.catch_all
            found.append(opp)
        top = top_of_book(legs, payout)
        if top:
            rows.append(scanlog.make_row(cand, side, payout, top, opp))
            priced.append((cand, side, top["edge_pct"]))
    found.sort(key=lambda o: (o.annualised_pct is not None, o.annualised_pct or 0),
               reverse=True)
    return found, rows, priced, unpriced
