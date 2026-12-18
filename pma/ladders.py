"""
Ladder markets (Track B / V3): one event asking the same question at several
dates or thresholds, where the answers must stay in order.

  date ladder       "X by March 31?"  implies  "X by June 30?"
  threshold, up     "above $110k?"    implies  "above $100k?"   (also "9.5+", "Over 8.5")
  threshold, down   "66 or lower?"    implies  "68 or lower?"   (also ranks: "Top 3" implies "Top 10")

For any pair where HARD implies EASY, buying YES on EASY and NO on HARD pays at
least $1 whatever happens (and $2 if EASY happens without HARD). If the pair
costs less than $1 after fees, it is an arbitrage. Pure functions, no network.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

_NUM = re.compile(r"(?<![\w.])([-+]?)\$?(\d[\d,]*(?:\.\d+)?)\s*([KkMmBbTt%])?(?![A-Za-z\d])")
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12}
_PLUS = re.compile(r"\d[%KkMmBbTt]?\+")      # "9.5+", "60%+": counts only in the rung's own label (a question may say "model 5.6+")
_UP = re.compile(r"\babove\b|\bover\b|or more|at least|greater than|more than|higher than|\bexceed", re.I)
_RANK = re.compile(r"\btop[\s-]*\d", re.I)   # "Top 10": a smaller number is harder
_DOWN = re.compile(r"or lower|or less|\bbelow\b|\bunder\b|less than|fewer than|lower than", re.I)
_DATE_Q = re.compile(r"\b(by|before)\b", re.I)
_MONTH = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)


def _as_list(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return v if isinstance(v, list) else []


def _date(v) -> Optional[datetime]:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def last_number(text: str) -> Optional[Tuple[float, str]]:
    """(value, stem) for the last number in text; the stem has it replaced by '#'."""
    hits = list(_NUM.finditer(text or ""))
    if not hits:
        return None
    h = hits[-1]
    sign, digits, suffix = h.group(1), h.group(2).replace(",", ""), (h.group(3) or "")
    try:
        value = float(digits)
    except ValueError:
        return None
    if suffix.lower() in _SCALE:
        value *= _SCALE[suffix.lower()]
    if sign == "-":
        value = -value
    stem = (text[: h.start()] + "#" + text[h.end():]).strip()
    return value, stem


@dataclass
class Rung:
    market: dict
    key: float              # date timestamp or threshold value
    yes_token: str          # the token that pays when this rung's condition holds
    no_token: str
    label: str
    end: Optional[datetime]


@dataclass
class Ladder:
    slug: str
    title: str
    kind: str               # "date" | "up" | "down"
    stem: str
    rungs: List[Rung]       # ordered HARDEST first

    def pairs(self):
        """Every (hard, easy) pair: the hard rung implies the easy one."""
        for i, hard in enumerate(self.rungs):
            for easy in self.rungs[i + 1:]:
                yield hard, easy


def tradable(m: dict, now: datetime) -> bool:
    end = _date(m.get("endDate"))
    return (not m.get("closed") and m.get("active") is not False
            and m.get("acceptingOrders") is not False
            and m.get("enableOrderBook") is not False
            and end is not None and end > now
            and len(_as_list(m.get("clobTokenIds"))) == 2)


def _tokens(m: dict) -> Optional[Tuple[str, str, str]]:
    """(token that pays if the condition holds, the other token, kind hint)."""
    ids, outs = _as_list(m.get("clobTokenIds")), [str(o).strip().lower() for o in _as_list(m.get("outcomes"))]
    if len(ids) != 2 or len(outs) != 2:
        return None
    if outs == ["yes", "no"]:
        return str(ids[0]), str(ids[1]), "yesno"
    if outs == ["no", "yes"]:
        return str(ids[1]), str(ids[0]), "yesno"
    if outs == ["over", "under"]:
        return str(ids[0]), str(ids[1]), "over"
    return None


def _direction(label: str, words: str) -> Optional[str]:
    """'up' if a bigger number is harder, 'down' if smaller is, None if unclear.

    A rank rung ("Top 3") is down. "9.5+" counts as up only in the rung's own
    label, so a "+" elsewhere in the question (a model version, say) can't flip it.
    """
    up = bool(_PLUS.search(label) or _UP.search(words))
    down = bool(_DOWN.search(words))
    if _RANK.search(label):
        return None if up or down else "down"
    if up == down:
        return None
    return "up" if up else "down"


def find_ladders(event: dict, now: datetime) -> List[Ladder]:
    if event.get("negRisk"):
        return []
    markets = [m for m in _as_list(event.get("markets")) if isinstance(m, dict) and tradable(m, now)]
    if len(markets) < 2:
        return []
    slug, title = str(event.get("slug") or event.get("id")), str(event.get("title") or "")

    # Date ladder: every question is "... by <date>?" with a month in its label.
    labels = [str(m.get("groupItemTitle") or "") for m in markets]
    toks = [_tokens(m) for m in markets]
    if all(t and t[2] == "yesno" for t in toks) and all(
            _DATE_Q.search(str(m.get("question") or "")) and _MONTH.search(lab)
            for m, lab in zip(markets, labels)):
        rungs = [Rung(m, _date(m.get("endDate")).timestamp(), t[0], t[1], lab, _date(m.get("endDate")))
                 for m, t, lab in zip(markets, toks, labels)]
        if len({r.key for r in rungs}) == len(rungs):
            rungs.sort(key=lambda r: r.key)          # earliest deadline is hardest
            return [Ladder(slug, title, "date", "by <date>", rungs)]
        return []

    # Threshold ladders: group by the label with its number removed.
    groups: Dict[Tuple[str, str], List[Rung]] = {}
    for m, t, lab in zip(markets, toks, labels):
        if not t:
            continue
        text = lab or str(m.get("question") or "")
        parsed = last_number(text)
        if not parsed:
            continue
        value, stem = parsed
        words = f"{lab} {m.get('question') or ''}"
        if t[2] == "over":
            direction = "up"
        else:
            direction = _direction(lab or text, words)
            if direction is None:
                continue
        groups.setdefault((stem, direction), []).append(
            Rung(m, value, t[0], t[1], lab or text, _date(m.get("endDate"))))
    ladders = []
    for (stem, direction), rungs in groups.items():
        if len(rungs) < 2 or len({r.key for r in rungs}) != len(rungs):
            continue
        rungs.sort(key=lambda r: r.key, reverse=(direction == "up"))   # hardest first
        ladders.append(Ladder(slug, title, direction, stem, rungs))
    return ladders
