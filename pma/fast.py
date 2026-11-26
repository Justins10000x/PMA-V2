"""
Fast watcher: re-price the pairs closest to a gap every few seconds.

Most gaps close within about two minutes, so a scan once a minute sees many of
them late or not at all. Between full scans, the fast watcher takes the pairs
whose edge in the last full scan was closest to a gap (at most FAST_MAX_PAIRS)
and re-prices just those every FAST_INTERVAL seconds: a few order-book requests
each time, far below Polymarket's published limits.

READ-ONLY. The fast watcher never places an order, whatever PMA_MODE says. It
feeds the same gap tracking, fill test and alerts as the full scan, and logs
rows with a positive edge to logs/fast.csv.
"""

from __future__ import annotations

from . import config, orderbook, scanlog
from .monitor import monitor_gaps
from .pricing import position_cap, price_pairs, tokens_for


class FastWatcher:
    def __init__(self, interval: float = config.FAST_INTERVAL,
                 max_pairs: int = config.FAST_MAX_PAIRS,
                 hot_edge: float = config.FAST_HOT_EDGE, fetch=None):
        self.interval = interval
        self.max_pairs = max_pairs
        self.hot_edge = hot_edge
        self.fetch = fetch
        self.hot = []                       # [(candidate, side)]

    def set_hot(self, priced, keep=()) -> None:
        """priced = [(cand, side, edge_pct)] from the last full scan; keep =
        keys of gaps still open, which always stay on the list."""
        keep = set(keep)
        ranked = sorted(priced, key=lambda t: t[2], reverse=True)
        self.hot = [(c, s) for c, s, e in ranked
                    if e >= self.hot_edge or (c.slug, s) in keep][: self.max_pairs]

    def keys(self):
        return {(c.slug, s) for c, s in self.hot}

    def pass_once(self, session, log, episodes, notifier) -> list:
        if not self.hot:
            return []
        fetch = self.fetch or orderbook.fetch_ask_books
        books = fetch(tokens_for(self.hot))
        found, rows, _, _ = price_pairs(self.hot, books, position_cap(session))
        scanlog.append(config.FAST_LOG, [r for r in rows if r["edge_pct"] > 0])
        monitor_gaps(found, log, episodes, notifier, scope=self.keys())
        return found
