"""
PMA v2 configuration.

Secrets are read from the environment, never written to disk. This fixes the
V1 issue where the wallet private key was saved into credentials.json in
plaintext (and where the README falsely claimed it was not stored).

Set before running live:
    export POLYMARKET_PRIVATE_KEY=0x....
    export PMA_MODE=scan        # scan | paper | live
"""

import os

# ----------------------------------------------------------------------------
# RUN MODE  — the "autonomy ladder"
#   scan : read-only. Find & rank opportunities, never trade. (safest)
#   paper: simulate execution against the REAL book snapshot (honest fills).
#   live : place real orders. Always gated by human approval (see control.py).
# ----------------------------------------------------------------------------
MODE = os.environ.get("PMA_MODE", "scan").lower()

# Human-in-the-loop. When True, every trade (paper or live) must be approved
# at the terminal before it executes. Leave True — this is Track C, the
# control surface. Set False only if you truly want full autonomy.
REQUIRE_APPROVAL = os.environ.get("PMA_REQUIRE_APPROVAL", "true").lower() == "true"

# ----------------------------------------------------------------------------
# PORTFOLIO & RISK
# ----------------------------------------------------------------------------
PORTFOLIO_SIZE = float(os.environ.get("PMA_PORTFOLIO", "1000"))

MAX_EXPOSURE_PCT = 0.20          # hard cap on total committed capital
PER_POSITION_PCT = 0.05          # hard cap on any single arbitrage position

MAX_EXPOSURE = round(PORTFOLIO_SIZE * MAX_EXPOSURE_PCT, 2)
PER_POSITION_MAX = round(PORTFOLIO_SIZE * PER_POSITION_PCT, 2)

# Minimum guaranteed profit (in $) for a position to be worth doing. Kept in
# dollars, not %, because tiny-margin fills lose to gas/slippage in practice.
MIN_NET_PROFIT = float(os.environ.get("PMA_MIN_PROFIT", "0.50"))

MAX_LEGS = 12                    # skip very wide groups (fill/latency risk)

# Circuit breaker: halt the whole bot if realised loss in a session exceeds
# this. A correctly-built arb bot should rarely lose, so any breach means
# something is wrong (stale books, bad unwinds) — stop and look.
MAX_SESSION_LOSS = float(os.environ.get("PMA_MAX_LOSS", "25"))

# Staleness guard: re-fetch each leg's book immediately before sending and
# abort if the edge has decayed below this fraction of what we detected.
STALENESS_REFRESH = True
MIN_EDGE_RETENTION = 0.5         # require >=50% of detected profit to remain

# ----------------------------------------------------------------------------
# TIMING
# ----------------------------------------------------------------------------
SCAN_INTERVAL = 60               # seconds between scans
MAX_EVENTS = int(os.environ.get("PMA_MAX_EVENTS", "6000"))  # events per refresh

# The event list is the heavy download, so it is refreshed only this often.
# Scans in between re-price the order books of the cached watchlist.
DISCOVERY_INTERVAL = 60 * float(os.environ.get("PMA_DISCOVERY_MINS", "30"))
PAGE_PAUSE = 1.0                 # seconds between event-list pages
# Events per page, largest first. The API began refusing 100 (HTTP 406) in
# November 2026; if a size is refused the scanner drops to the next one.
EVENT_PAGE_SIZES = (50, 20)

# When the API refuses requests, wait this long before trying again, doubling
# after each further failure up to the maximum.
BACKOFF_BASE = 300
BACKOFF_MAX = 3600

# Time value. Capital stays locked until the market resolves, so a gap is only
# worth taking if its annualised return beats what the cash could earn
# elsewhere. Set this to your own risk-free rate plus the premium you want.
# 0 disables the filter.
HURDLE_APR = float(os.environ.get("PMA_HURDLE_APR", "8"))

# Taker fee rate assumed when a market does not report its own schedule.
# Polymarket's published rates run from 0 to 0.07 by category.
DEFAULT_FEE_RATE = float(os.environ.get("PMA_DEFAULT_FEE_RATE", "0.05"))

# Every priced group is appended here each scan, gap or not.
SCAN_LOG = "logs/scans.csv"

# Fill test: when a gap clears the hurdle, re-check the order books this many
# seconds later and record whether the full set could still be bought.
FILL_TEST = os.environ.get("PMA_FILL_TEST", "true").lower() == "true"
FILL_DELAY = float(os.environ.get("PMA_FILL_DELAY", "5"))
FILL_LOG = "logs/fills.csv"

# Alerts when a gap clears the hurdle. Phone alerts need the ntfy app and a
# topic name (treat it like a password). Mac notifications are on by default.
NTFY_TOPIC = os.environ.get("PMA_NTFY_TOPIC", "")
MAC_NOTIFY = os.environ.get("PMA_MAC_NOTIFY", "true").lower() == "true"
ALERT_COOLDOWN = 30 * 60          # seconds before the same group can alert again

# Fast watcher (read-only): between full scans, re-price the pairs closest to
# a gap every FAST_INTERVAL seconds. Pairs qualify when their edge in the last
# full scan was at least FAST_HOT_EDGE percent (negative = not yet a gap).
FAST_WATCH = os.environ.get("PMA_FAST_WATCH", "true").lower() == "true"
FAST_INTERVAL = float(os.environ.get("PMA_FAST_INTERVAL", "5"))
FAST_MAX_PAIRS = int(os.environ.get("PMA_FAST_MAX_PAIRS", "25"))
FAST_HOT_EDGE = float(os.environ.get("PMA_FAST_HOT_EDGE", "-1.5"))
FAST_LOG = "logs/fast.csv"

# Ladder pairs (V3, read-only): "by March" vs "by June", "above $110k" vs
# "above $100k". Watched when their quoted prices are within LADDER_SLACK of a
# gap; at most LADDER_MAX_PAIRS, closest first.
LADDERS = os.environ.get("PMA_LADDERS", "true").lower() == "true"
LADDER_SLACK = float(os.environ.get("PMA_LADDER_SLACK", "0.02"))
LADDER_MAX_PAIRS = int(os.environ.get("PMA_LADDER_MAX_PAIRS", "600"))

# Groups whose quoted prices are further than this from parity are left off
# the watchlist. The quotes are only refreshed with the event list, so the
# margin is wide.
PREFILTER_SLACK = 0.10

# ----------------------------------------------------------------------------
# ENDPOINTS & PATHS
# ----------------------------------------------------------------------------
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"
STATE_FILE = "state.json"
LOG_FILE = "logs/pma.log"

PRIVATE_KEY = os.environ.get("POLYMARKET_PRIVATE_KEY")  # live mode only


def validate():
    """Fail fast on an incoherent configuration."""
    if MODE not in ("scan", "paper", "live"):
        raise SystemExit(f"PMA_MODE must be scan|paper|live, got '{MODE}'")
    if MODE == "live" and not PRIVATE_KEY:
        raise SystemExit(
            "Live mode needs POLYMARKET_PRIVATE_KEY in the environment. "
            "It is read at runtime and never written to disk."
        )
    if PER_POSITION_MAX > MAX_EXPOSURE:
        raise SystemExit("PER_POSITION_MAX cannot exceed MAX_EXPOSURE")
