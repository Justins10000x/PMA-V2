"""
Tests for the fast watcher (v2.5). No network needed.

Run with:  python -m pytest -q   (or: python tests/test_fast.py)
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pma import alerts, config, orderbook  # noqa: E402
from pma.fast import FastWatcher  # noqa: E402
from pma.state import Session  # noqa: E402


def market(title, ask):
    return {"groupItemTitle": title, "negRisk": True, "closed": False, "active": True,
            "bestAsk": ask, "feesEnabled": False,
            "clobTokenIds": f'["{title}-YES", "{title}-NO"]', "outcomes": '["Yes", "No"]'}


def cand(slug, titles, days=30.0):
    ev = {"slug": slug, "negRisk": True, "markets": [market(t, 0.3) for t in titles]}
    c, reason = orderbook.select_complete_group(ev)
    assert reason == "ok"
    c.days = days
    return c


class Log:
    def __init__(self):
        self.lines = []

    def info(self, msg, *args):
        self.lines.append(msg % args)

    warning = info


def test_set_hot_ranks_filters_and_caps():
    a, b, c, d = (cand(s, ["X", "Y"]) for s in "abcd")
    fw = FastWatcher(max_pairs=2, hot_edge=-1.5)
    fw.set_hot([(a, "YES", -3.0), (b, "YES", 0.5), (c, "NO", -1.0), (d, "YES", -0.2)])
    assert [(x.slug, s) for x, s in fw.hot] == [("b", "YES"), ("d", "YES")]
    # An open gap is always kept, even when its edge would not qualify.
    fw = FastWatcher(max_pairs=5, hot_edge=-1.5)
    fw.set_hot([(a, "YES", -3.0), (b, "YES", 0.5)], keep={("a", "YES")})
    assert {x.slug for x, _ in fw.hot} == {"a", "b"}


def test_pass_prices_hot_pairs_alerts_once_and_closes_with_scope():
    c1 = cand("bracket", ["Low", "Mid", "High"], days=30)
    c2 = cand("other", ["P", "Q"], days=30)
    books = {"Low-YES": [(0.30, 500)], "Mid-YES": [(0.30, 500)], "High-YES": [(0.30, 500)],
             "P-YES": [(0.6, 500)], "Q-YES": [(0.6, 500)]}
    fetched = []

    def fetch(tokens):
        fetched.append(sorted(tokens))
        return {t: books.get(t, []) for t in tokens}

    sent = []

    class FakeNotifier(alerts.Notifier):
        def send(self, title, msg, click=""):
            sent.append(msg)

    old_fill, old_log = config.FILL_TEST, config.FAST_LOG
    config.FILL_TEST = False
    config.FAST_LOG = os.path.join(tempfile.mkdtemp(), "fast.csv")
    try:
        clock = {"t": 0.0}
        ep = alerts.Episodes(clock=lambda: clock["t"])
        # A gap on a pair the fast watcher does not cover stays open.
        ep.active[("elsewhere", "YES")] = 0.0
        fw = FastWatcher(fetch=fetch)
        fw.set_hot([(c1, "YES", 5.0)])
        log, nt = Log(), FakeNotifier(topic="x", mac=False)
        found = fw.pass_once(Session(), log, ep, nt)
        assert fetched == [["High-YES", "Low-YES", "Mid-YES"]]   # only the hot pair
        assert [o.event for o in found] == ["bracket"] and len(sent) == 1
        clock["t"] = 5
        fw.pass_once(Session(), log, ep, nt)                     # still open: no repeat
        assert len(sent) == 1
        books["High-YES"] = [(0.45, 500)]                        # gap closes
        clock["t"] = 45
        fw.pass_once(Session(), log, ep, nt)
        assert any("gap closed: YES bracket after about 45 s" in l for l in log.lines)
        assert ("elsewhere", "YES") in ep.active                 # out of scope, untouched
        with open(config.FAST_LOG) as f:
            rows = f.read().strip().splitlines()
        assert len(rows) == 3                                    # header + 2 positive-edge rows
    finally:
        config.FILL_TEST, config.FAST_LOG = old_fill, old_log


def test_empty_hot_list_does_nothing():
    fw = FastWatcher(fetch=lambda t: (_ for _ in ()).throw(AssertionError("no fetch")))
    assert fw.pass_once(Session(), Log(), alerts.Episodes(), None) == []


def test_watch_fast_runs_until_the_next_scan_and_stops_on_errors():
    import run
    calls = {"n": 0}

    class FW:
        interval = 0.01
        hot = [1]

        def pass_once(self, *a):
            calls["n"] += 1
            if calls["n"] == 3:
                raise ValueError("boom")

    log = Log()
    run.watch_fast(FW(), Session(), log, alerts.Episodes(), None, wait=0.2)
    assert calls["n"] == 3 and any("fast watch paused" in l for l in log.lines)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  PASS  {fn.__name__}")
    print(f"\n{len(fns)}/{len(fns)} tests passed.")
