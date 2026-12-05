# PMA — Polymarket complete-set scanner

A read-only research tool that watches [Polymarket](https://polymarket.com)
for sets of contracts priced below what they are guaranteed to pay, and checks
whether such a gap would survive taker fees, order-book depth and the time
capital stays locked until the market resolves.

It never trades on its own. It is not investment advice and not a way to make
reliable money.

---

## The idea

In a market with several mutually exclusive outcomes, exactly one wins. Buying
one share of every outcome therefore pays exactly $1. If the whole set can be
bought for less than $1 after fees, the difference is locked in whoever wins.

The scanner also prices two related sets:

- **Every NO** in a multi-outcome market pays n−1 dollars, because all legs
  but one win.
- **Ladder pairs.** Questions asked at several dates or thresholds
  ("by March / by June", "above $100k / above $110k") must stay in order. YES
  on the easier rung plus NO on the harder one pays at least $1 whatever
  happens.

## Design rules

| Rule | Why |
|---|---|
| Sum **asks**, never bids | Bids summing below $1 is just the spread; it cannot be bought |
| Equal **shares** per leg | Equal dollars per leg is a directional bet, not a hedge |
| Walk real book **depth** | A top-of-book quote says nothing about fillable size |
| Group must be **complete** | A partial set below $1 looks like a gap and guarantees nothing |
| Price **after fees** | A gap smaller than the taker fee is not a gap |
| **Annualise** the gap | Raw percentage ignores how long the capital is locked |
| Human approves every trade | The scanner proposes; a person decides |

## How it works

```
discover open events and their markets (Gamma API)
  -> keep complete, tradable groups; find ladder pairs
    -> fetch live ask books in batches (CLOB API)
      -> price each set after taker fees, walking book depth
        -> annualise against days to resolution, compare with a hurdle
          -> log, alert, and re-check the books a few seconds later
```

Other features: a cached watchlist so the API is called gently, back-off when
the API refuses requests, a fast re-check of the sets closest to a gap,
optional Mac and phone notifications, and offline tests for the pricing logic.

## Risks it reports but cannot remove

- **Time value.** A small gap that pays out in months can be worth less than
  holding cash.
- **Unlisted outcomes.** If none of the listed outcomes wins, every leg pays
  $0. The scanner warns when it cannot find a catch-all outcome.
- **Resolution risk.** Markets can resolve late, be disputed or be voided.

## Layout

```
run.py              main loop / entrypoint
analyze.py          summary of the scan log
pma/arbitrage.py    pricing math: depth walk, equal-share sizing, fees
pma/orderbook.py    discovery, completeness checks, order books
pma/ladders.py      ladder markets and their ordering
pma/baskets.py      ladder pairs as two-leg sets
pma/watchlist.py    cached watchlist and back-off
pma/fast.py         fast re-check of the closest sets (read-only)
pma/filltest.py     re-check of each gap a few seconds later
pma/alerts.py       notifications
pma/config.py       settings, read from environment variables
tests/              offline tests
```

## Running

Scan mode needs only the Python standard library (3.10+).

```bash
python run.py --once        # one read-only scan
python run.py               # read-only loop
python -m pytest -q         # tests (pip install pytest)
```

Settings are environment variables listed in `pma/config.py`.

The order code (`PMA_MODE=live`) has never been run against the exchange and
is not maintained. Whether you may use Polymarket at all depends on where you
live; it is restricted in many countries.

## Disclaimer

For education and research. Prediction-market trading carries real risk of
loss, including total loss of a position. Use at your own risk.
