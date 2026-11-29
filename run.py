#!/usr/bin/env python3
"""
PMA v3.0 - main loop.

Every 30 minutes (PMA_DISCOVERY_MINS):
    download the event list (Gamma) and rebuild the watchlist: negRisk
    groups that are provably complete and quoted near parity

Each scan:
          fetch real ask books for the watchlist in batches (CLOB)
            -> price both sides after taker fees: buy every YES (pays $1)
               or buy every NO (pays n-1); equal shares, depth-aware
              -> log every priced group to logs/scans.csv
              -> annualise against the lock-up, compare with the hurdle
                -> human approval gate
                  -> FOK execution with unwind on partial fills

Modes (set PMA_MODE): scan (default) | paper | live.

    python run.py --once                # one scan, then exit
    PMA_MODE=scan  python run.py        # read-only loop, never trades
    PMA_MODE=paper python run.py        # simulated fills vs the real book
    PMA_MODE=live  POLYMARKET_PRIVATE_KEY=0x... python run.py
"""

import argparse
import logging
import time
from pathlib import Path

from pma import alerts, config, control, execution, orderbook, scanlog
from pma.fast import FastWatcher
from pma.monitor import monitor_gaps
from pma.pricing import position_cap, price_pairs, tokens_for
from pma.state import Session, reconcile
from pma.watchlist import DiscoveryUnavailable, Watchlist


def setup_logging():
    Path("logs").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=[logging.FileHandler(config.LOG_FILE), logging.StreamHandler()],
    )
    return logging.getLogger("pma")


def find_opportunities(session, log, watch, fast=None, episodes=None):
    """Re-price every watched pair. Returns gaps, best first."""
    watch.refresh(log)          # only refetches the event list when it is due
    todo = watch.pairs
    books = orderbook.fetch_ask_books(tokens_for(todo))
    found, rows, priced, unpriced = price_pairs(todo, books, position_cap(session))

    scanlog.append(config.SCAN_LOG, rows)
    if unpriced:
        log.info("  could not price %s: a leg had no offers, so the set "
                 "cannot be completed.", dict(unpriced))
    if rows:
        best = max(rows, key=lambda r: r["edge_pct"])
        log.info("  priced %d of %d pairs; closest to a gap: %+.2f%% (%s, %s)",
                 len(rows), len(todo), best["edge_pct"], best["side"],
                 best["slug"][:40])
    if fast is not None:
        fast.set_hot(priced, keep=episodes.active if episodes is not None else ())
    return found


def scan_once(session, client, log, watch, verbose=False, episodes=None,
              notifier=None, fast=None):
    opportunities = find_opportunities(session, log, watch, fast, episodes)
    if not watch.pairs:
        log.info("  Watchlist is empty; nothing to price until the event list loads.")
        return
    if episodes is not None:
        monitor_gaps(opportunities, log, episodes, notifier or alerts.Notifier(topic="", mac=False))
    if not opportunities:
        log.info("  No gap after fees on either side this scan.")
        return

    for opp in opportunities:
        if not verbose and not opp.beats_hurdle(config.HURDLE_APR):
            ann = ("unknown date" if opp.annualised_pct is None else
                   f"{opp.annualised_pct:.1f}%/yr over {opp.days_to_resolution:.0f}d")
            log.info("  below hurdle: %s %s  gap %.2f%% ($%.2f)  %s",
                     opp.side, opp.event[:44], opp.margin_pct, opp.net_profit, ann)
            continue
        print(control.render(opp, config.MODE, config.HURDLE_APR))
        if (config.MODE == "scan" or opp.side != "YES"
                or not opp.beats_hurdle(config.HURDLE_APR)):
            continue
        if opp.total_cost > config.MAX_EXPOSURE - session.committed:
            log.info("  skipping: not enough exposure headroom left.")
            continue
        if control.request_approval(opp, config.MODE, config.REQUIRE_APPROVAL):
            result = execution.execute(opp, client, paper=(config.MODE == "paper"))
            session.record(result)
            log.info("  result: %s  session P&L: $%.4f  committed: $%.2f",
                     result["status"], session.net, session.committed)
            if session.breached_circuit_breaker():
                log.error("  CIRCUIT BREAKER: session loss limit hit - halting.")
                raise SystemExit(1)
        else:
            log.info("  declined by operator - skipping.")


def watch_fast(fast, session, log, episodes, notifier, wait):
    """Run fast passes until `wait` seconds have passed. Read-only."""
    end = time.time() + wait
    while time.time() + fast.interval <= end:
        t0 = time.time()
        try:
            fast.pass_once(session, log, episodes, notifier)
        except Exception as e:  # noqa: BLE001
            if not orderbook.is_network_error(e):
                log.info("  fast watch paused until the next scan: %r", e)
            break
        time.sleep(max(0.0, fast.interval - (time.time() - t0)))
    time.sleep(max(0.0, end - time.time()))


def main():
    parser = argparse.ArgumentParser(description="PMA v3.0 scanner")
    parser.add_argument("--once", action="store_true",
                        help="run a single scan and exit")
    parser.add_argument("--verbose", action="store_true",
                        help="print the full fill plan for below-hurdle gaps too")
    args = parser.parse_args()

    config.validate()
    log = setup_logging()
    log.info("=" * 60)
    log.info("PMA v3.0 - MODE=%s  approval=%s", config.MODE.upper(),
             config.REQUIRE_APPROVAL)
    log.info("Portfolio $%.0f | max exposure $%.0f | per-position $%.0f | "
             "min gap $%.2f | hurdle %g%% a year", config.PORTFOLIO_SIZE,
             config.MAX_EXPOSURE, config.PER_POSITION_MAX,
             config.MIN_NET_PROFIT, config.HURDLE_APR)
    if config.MODE == "scan":
        log.info("SCAN MODE: read-only, no orders will ever be placed.")
    log.info("=" * 60)

    session = Session.load()
    client = execution.load_client() if config.MODE == "live" else None
    reconcile(client)

    watch = Watchlist()
    episodes = alerts.Episodes()
    notifier = alerts.Notifier(log=log)
    fast = FastWatcher() if config.FAST_WATCH and not args.once else None
    log.info("Fill test: %s | alerts: %s | fast watch: %s",
             f"on, {config.FILL_DELAY:g}s after a gap" if config.FILL_TEST else "off",
             notifier.channels(),
             f"up to {config.FAST_MAX_PAIRS} pairs every {config.FAST_INTERVAL:g}s (read-only)"
             if fast else "off")
    if notifier.enabled:
        notifier.send("PMA scanner started",
                      "Alerts are working. You will get one when a gap clears the hurdle.")
    errors = 0
    try:
        while True:
            log.info("scanning... (session P&L $%.4f)", session.net)
            started = time.time()
            wait = config.SCAN_INTERVAL
            scanned = False
            try:
                scan_once(session, client, log, watch, args.verbose,
                          episodes, notifier, fast)
                errors = 0
                scanned = True
            except SystemExit:
                raise
            except DiscoveryUnavailable as e:
                log.error("  %s", e)
                # +1s so the next scan is not a hair early and skips the retry.
                wait = max(wait, watch.seconds_until_due() + 1)
            except Exception as e:  # noqa: BLE001
                if orderbook.is_network_error(e):
                    # No connection (e.g. the Mac slept): retry at the normal
                    # interval; this puts no load on the API.
                    log.error("  no network connection (%r); retrying in %.0f s",
                              e, wait)
                else:
                    # Back off when something keeps failing instead of
                    # retrying every minute.
                    errors += 1
                    wait = min(config.SCAN_INTERVAL * 2 ** errors, config.BACKOFF_MAX)
                    log.error("  scan error: %r; next scan in %.0f min", e, wait / 60)
            log.info("  scan took %.1fs", time.time() - started)
            if args.once:
                break
            if fast is not None and scanned and fast.hot:
                log.info("  fast watch: %d pair(s) every %gs until the next scan",
                         len(fast.hot), fast.interval)
                watch_fast(fast, session, log, episodes, notifier, wait)
            else:
                time.sleep(wait)
    except KeyboardInterrupt:
        log.info("Stopped by user. Session P&L: $%.4f over %d trade(s).",
                 session.net, session.trades)
        session.save()


if __name__ == "__main__":
    main()
