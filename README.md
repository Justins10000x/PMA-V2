# PMA v3.0 — Polymarket negRisk scanner

A research tool that scans [Polymarket](https://polymarket.com) for events
where buying a full set of outcomes costs less than the set pays out, and
reports whether that gap survives taker fees and the capital lock-up. It
logs every priced group so the behaviour of these gaps can be measured.

It is read-only by default. It is not investment advice and it is not a way
to make reliable money: see "What to expect" below.

---

## What to expect

On liquid markets a real gap of this kind is rare and closes quickly. Most
scans report nothing, and that is the correct result. The gaps that do
persist usually persist for a reason:

- **Fees.** Most categories charge a taker fee of
  `shares x rate x p x (1 - p)`. On legs priced near 50c that is about 1% of
  the share price, enough to erase a typical gap. All figures are after fees.
- **Time value.** Capital is locked until the market resolves. A 2% gap that
  resolves in five months is about 5% a year, which can be worse than holding
  cash. The scanner annualises every gap and compares it with a hurdle rate.
- **Unlisted outcomes.** If a market lists "Democrat" and "Republican" and
  someone else wins, every leg pays $0. The scanner warns when it cannot find
  a catch-all outcome. The warning is a heuristic; read the market rules.
- **Resolution risk.** Markets can resolve late, be disputed, or be voided.
  None of that is modelled.

Treat the output as a list of things to investigate, not a list of trades.

---

## How it works

```
discover events with all their markets (Gamma API)
  -> keep negRisk groups that are provably complete
    -> skip groups whose quoted asks are clearly above $1
      -> fetch real ask books in batches (CLOB API)
        -> price both sides after taker fees, walking book depth:
             buy every YES (set pays $1) or buy every NO (set pays n-1)
          -> log every priced group to logs/scans.csv
            -> annualise against days to resolution, compare with hurdle
              -> human approval gate (paper / live, YES side only)
```

Design rules, and the mistake each one prevents:

| Rule | Why |
|---|---|
| Sum **asks**, never bids | Bids summing below $1 is just the spread; it cannot be bought |
| Equal **shares** per leg | Equal dollars per leg is a directional bet, not a hedge |
| Walk real book **depth** | A top-of-book quote says nothing about fillable size |
| Group must be **complete** | A partial set below $1 looks like a gap and guarantees nothing |
| Price **after fees** | A gap smaller than the taker fee is not a gap |
| **Annualise** the gap | Raw percentage ignores how long the capital is locked |
| Human approves every trade | The scanner proposes; a person decides |

### The two sides

In a negRisk event exactly one outcome wins. Two full sets can be bought:

- **Every YES** pays $1 at resolution. Capital is locked until then.
- **Every NO** pays n-1 dollars at resolution, because all legs but one win.
  Polymarket's negRisk conversion can in principle turn a full NO set back
  into cash before resolution, which is why this side is the one professional
  traders compete for; published on-chain analysis puts the typical life of
  such a gap at seconds. This tool reports NO-side gaps but does not trade or
  convert them.

### Ladder pairs (v3.0)

Many Polymarket events ask one question at several dates or thresholds:
"by March 31 / by June 30", "above $100k / above $110k", "Over 8.5 / Over 9.5".
These must stay in order: "by March" can never be more likely than "by June".
For any pair where the HARD rung implies the EASY one, buying YES on EASY and
NO on HARD pays at least $1 whatever happens (and $2 if only EASY happens).
If that pair costs less than $1 after fees, it is an arbitrage.

`pma/ladders.py` finds these ladders (date, "above"/"+"/Over, and "below"
types, grouped by subject within each event) and `pma/baskets.py` turns each
(hard, easy) pair into a two-leg set the scanner prices like any other. They
appear in the logs and alerts as side `LADDER`. Read-only, like everything else.

A survey of 10,000 open events (26 Nov 2026) found 2,662 ladders with about
60,000 ordered pairs. On quoted prices, only 16 pairs were out of order, by at
most 1.4 cents before fees. Many more look out of order at the midpoint, but
in thin markets the bid-ask spread is wider than the mispricing.

Settings: `PMA_LADDERS`, `PMA_LADDER_SLACK` (default 0.02),
`PMA_LADDER_MAX_PAIRS` (default 600). Survey tools: `tools/snapshot_events.py`,
`tools/survey_ladders.py`.

### Changes in v2.5

- **Fast watcher (read-only).** Between full scans, the up-to-25 pairs closest
  to a gap are re-priced every 5 seconds instead of once a minute, so short
  gaps are seen as they open and their closing is timed to the second. It
  never places orders, whatever `PMA_MODE` says. Rows with a positive edge go
  to `logs/fast.csv`; summarise them with `python analyze.py --file logs/fast.csv`.
  At about one order-book request a second it stays far below Polymarket's
  published limits. Settings: `PMA_FAST_WATCH`, `PMA_FAST_INTERVAL`,
  `PMA_FAST_MAX_PAIRS`, `PMA_FAST_HOT_EDGE`.

### Changes in v2.4

- **Fill test.** When a gap clears the hurdle, the scanner re-checks the order
  books a few seconds later (`PMA_FILL_DELAY`, default 5) and records whether
  the full set could still be bought: held, shrank, gone or unfillable.
  Results go to `logs/fills.csv`; `python analyze.py --fills` summarises them.
- **Alerts.** One notification per gap that clears the hurdle, with the fill
  test result. Mac notifications are on by default. For phone alerts, install
  the [ntfy](https://ntfy.sh) app, subscribe to a hard-to-guess topic name,
  and run with `PMA_NTFY_TOPIC=<that name>`. Anyone who knows the topic can
  read the alerts, so treat it like a password.
- The log notes when each gap closes and roughly how long it lasted.

### Changes in v2.3

- The event list is downloaded every 30 minutes (`PMA_DISCOVERY_MINS`) and
  cached as a watchlist; scans in between only re-price order books. Scans
  are several times faster and put far less load on the API.
- Event pages are requested 50 at a time, dropping to 20 if refused; the
  API began rejecting pages of 100 in November 2026.
- The event list downloads in the background while scans keep pricing the
  current watchlist. A download that comes back much smaller than the last
  good one (for example, cut short by the Mac sleeping) is discarded.
- When the API refuses requests the scanner keeps its last watchlist and
  waits, doubling the delay each time, instead of retrying every minute.

### Changes in v2.2

- Taker fees modelled per market from its fee schedule, with a conservative
  default (`PMA_DEFAULT_FEE_RATE`) when a market reports none.
- NO-side sets priced alongside YES-side sets (scan only).
- Every priced group is appended to `logs/scans.csv`; `analyze.py` summarises
  how close each group got to parity, how often it crossed and for how long.

v2.1 added per-event completeness checks, the annualised hurdle, the
catch-all warning and batched order books.

---

## Layout

```
run.py                 main loop / entrypoint
analyze.py             summary of the scan log
pma/arbitrage.py       pure pricing math: depth walk, equal-share sizing
pma/orderbook.py       discovery, completeness checks, order books
pma/control.py         approval prompt and opportunity display
pma/execution.py       FOK orders, unwind on partial fill, staleness check
pma/scanlog.py         CSV log of every priced group
pma/fast.py            fast watcher: closest pairs every few seconds (read-only)
pma/ladders.py         finds ladder markets and orders their rungs
pma/baskets.py         ladder pairs as two-leg sets
pma/pricing.py         shared pricing of watched pairs
pma/monitor.py         gap tracking, fill test and alerts
pma/filltest.py        re-check of each gap a few seconds later
pma/alerts.py          phone (ntfy) and Mac notifications
pma/state.py           session accounting and persistence
pma/config.py          settings, read from environment variables
tests/                 offline tests for the pricing and scanner logic
```

## Running

Scan mode needs only the Python standard library (3.10+).

```bash
python run.py --once               # one read-only scan
PMA_MODE=scan python run.py        # read-only loop
PMA_MODE=paper python run.py       # simulated fills against the live book
python analyze.py                  # summarise logs/scans.csv
python -m pytest -q                # tests (pip install pytest)
```

Live mode (`PMA_MODE=live`) places real orders, needs `py-clob-client` and a
`POLYMARKET_PRIVATE_KEY` environment variable, and asks for a typed `yes`
before every trade. The key is read at runtime and never written to disk.
The live order path has not been exercised against the real exchange; do not
rely on it without testing with trivial size first.

Settings: `PMA_PORTFOLIO`, `PMA_MIN_PROFIT`, `PMA_HURDLE_APR`, `PMA_MAX_LOSS`,
`PMA_DEFAULT_FEE_RATE`, `PMA_MAX_EVENTS`, `PMA_DISCOVERY_MINS`,
`PMA_FILL_TEST`, `PMA_FILL_DELAY`, `PMA_NTFY_TOPIC`, `PMA_MAC_NOTIFY`, `PMA_REQUIRE_APPROVAL`.

---

## Disclaimer

For education and research. Prediction-market trading carries real risk of
loss, including total loss of a position. Whether you may use Polymarket
depends on where you live; check before trading. Use at your own risk.

## Roadmap

- [ ] Cross-market consistency checks (linked markets priced inconsistently)
- [ ] Wire `state.reconcile()` to live balances and positions
- [ ] Record book snapshots for offline backtesting
