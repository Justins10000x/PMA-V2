"""Fill-test and alert on gaps that have just cleared the hurdle, and log when
earlier ones close. Used by both the full scan and the fast watcher."""

from __future__ import annotations

from . import alerts, config, filltest


def _duration(minutes: float) -> str:
    return f"{minutes * 60:.0f} s" if minutes < 2 else f"{minutes:.0f} min"


def monitor_gaps(opportunities, log, episodes, notifier, scope=None):
    above = [o for o in opportunities if o.beats_hurdle(config.HURDLE_APR)]
    new, ended = episodes.update(above, scope=scope)
    for (slug, side), minutes in ended:
        log.info("  gap closed: %s %s after about %s", side, slug[:50], _duration(minutes))
    for opp in new:
        fill = None
        if config.FILL_TEST:
            try:
                fill = filltest.recheck(opp)
                filltest.append(config.FILL_LOG, fill)
                log.info("  fill test (%gs later): %s %s -> %s", fill["delay_s"],
                         opp.side, opp.event[:44], fill["verdict"])
            except Exception as e:  # noqa: BLE001
                log.info("  fill test failed: %r", e)
        if notifier is not None and notifier.enabled:
            notifier.send(*alerts.describe(opp, fill))
