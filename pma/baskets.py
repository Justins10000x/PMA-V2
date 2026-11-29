"""
A ladder pair as something the scanner can price like any other set.

For a pair where HARD implies EASY ("by March" implies "by June"; "above $110k"
implies "above $100k"), the set is YES on EASY plus NO on HARD. It pays $1 if
HARD happens, $1 if neither happens, and $2 if EASY happens without HARD, so it
is worth at least $1. Priced, fee-checked and depth-walked exactly like a
negRisk set; the scanner treats it as side "LADDER".
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import orderbook
from .arbitrage import AskLevel, Leg
from .ladders import Ladder, Rung

SIDE = "LADDER"


class LadderPair:
    side = SIDE
    catch_all = True        # the $1 minimum holds whatever happens
    payout = 1.0

    def __init__(self, ladder: Ladder, hard: Rung, easy: Rung,
                 quoted_edge: Optional[float] = None, now: Optional[datetime] = None):
        now = now or datetime.now(timezone.utc)
        self.event_slug = ladder.slug
        self.slug = f"{ladder.slug}|{hard.label} > {easy.label}"[:220]
        self.title = ladder.title
        self.kind = ladder.kind
        self.hard, self.easy = hard, easy
        self.markets = [easy.market, hard.market]
        ends = [e for e in (hard.end, easy.end) if e]
        self.days = max(1.0, (max(ends) - now).total_seconds() / 86400) if ends else None
        self.quoted_edge = quoted_edge

    def tokens(self) -> List[str]:
        return [self.easy.yes_token, self.hard.no_token]

    def build(self, books: Dict[str, List[AskLevel]]) -> List[Leg]:
        legs = []
        for token, rung, label in ((self.easy.yes_token, self.easy, f"YES {self.easy.label}"),
                                   (self.hard.no_token, self.hard, f"NO {self.hard.label}")):
            asks = books.get(token, [])
            if not asks:
                return []
            rate, exp = orderbook.fee_params(rung.market)
            legs.append(Leg(token, label[:60], asks, rate, exp))
        return legs


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def ladder_pairs(events, now: datetime, slack: float, limit: int):
    """Ladder pairs whose quoted prices are within `slack` of a gap, closest first.

    Quoted edge = best YES bid on HARD minus best YES ask on EASY. A HARD rung
    with no YES bid has no NO offers either, so it cannot form a set.
    """
    from .ladders import find_ladders
    found = []
    for ev in events:
        for lad in find_ladders(ev, now):
            for hard, easy in lad.pairs():
                hb, ea = _f(hard.market.get("bestBid")), _f(easy.market.get("bestAsk"))
                if hb is None or ea is None or hb <= 0 or ea <= 0:
                    continue
                edge = hb - ea
                if edge >= -slack:
                    found.append(LadderPair(lad, hard, easy, edge, now))
    found.sort(key=lambda p: p.quoted_edge, reverse=True)
    return found[:limit]
