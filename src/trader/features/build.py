"""Features from point-in-time adjusted closes (docs/ALGORITHMS.md §2). Missing stays missing."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date

from trader.data.universe import MarketIndex


@dataclass(frozen=True)
class Features:
    history: int
    missing_recent: int
    last_close_paise: int
    adv20_paise: int
    mom_126_5: float
    ret_5: float
    ret_20: float
    trend_100: float
    vol_60: float
    dd_126: float
    adv_ratio: float
    max_abs_move_5: float
    path_100: tuple[float, ...]  # last 100 closes relative to today's, for the regime index


def compute(market: MarketIndex, instrument_id: str, decision: date) -> Features | None:
    """None when there is no visible observation for the decision session.

    EL-016: every lookback below is aligned to the real session calendar, not to the count of
    observations that happen to be visible. `price` and `bars60` are indexed by calendar session, so a
    session with no visible bar makes any window that spans it come out missing (NaN) — it is never
    silently skipped and replaced by an earlier session's price, which would compare different
    instruments (or the same instrument at different points) over different effective date ranges.
    """
    series = market.adjusted_closes(instrument_id, decision)
    if not series or series[-1][0] != decision:
        return None
    price = dict(series)
    sessions = [s for s in market.data.sessions if s <= decision]
    recent = sessions[-5:]
    bars60 = [market.visible_bar(instrument_id, s, decision) for s in sessions[-60:]]  # None where missing
    last = market.visible_bar(instrument_id, decision, decision)
    assert last is not None

    def at(n: int) -> float:
        """The close exactly `n` sessions before `decision`, by the calendar, or missing."""
        return price.get(sessions[-1 - n], math.nan) if len(sessions) > n else math.nan

    def closes_window(n: int) -> list[float] | None:
        """The closes of the last `n` calendar sessions, or None if any of them is missing."""
        if len(sessions) < n:
            return None
        window = [price.get(s) for s in sessions[-n:]]
        return None if any(c is None for c in window) else window  # type: ignore[return-value]

    def daily_returns(n: int) -> list[float] | None:
        """`n` consecutive one-session returns ending at `decision`, or None on any gap."""
        closes = closes_window(n + 1)
        return None if closes is None else [b / a - 1 for a, b in zip(closes, closes[1:], strict=False)]

    def traded_window(n: int) -> list[int] | None:
        """Traded value (close × volume) of the last `n` calendar sessions, or None on any gap."""
        window = bars60[-n:]
        return None if any(b is None for b in window) else [b.close * b.volume for b in window]  # type: ignore[union-attr]

    returns60 = daily_returns(60)
    moves5 = daily_returns(5)
    window100 = closes_window(100)
    window126 = closes_window(126)
    traded20, traded5 = traded_window(20), traded_window(5)
    adv20 = statistics.median(traded20) if traded20 else 0
    return Features(
        history=len(series),
        missing_recent=sum(s not in price for s in recent),
        last_close_paise=last.close,
        adv20_paise=int(adv20),
        mom_126_5=at(5) / at(126) - 1,
        ret_5=price[decision] / at(5) - 1,
        ret_20=price[decision] / at(20) - 1,
        trend_100=price[decision] / statistics.fmean(window100) - 1 if window100 else math.nan,
        vol_60=statistics.stdev(returns60) * math.sqrt(252) if returns60 else math.nan,
        dd_126=price[decision] / max(window126) - 1 if window126 else math.nan,
        adv_ratio=statistics.median(traded5) / adv20 if traded5 and adv20 else math.nan,
        max_abs_move_5=max(abs(m) for m in moves5) if moves5 else math.nan,
        path_100=tuple(c / price[decision] for c in window100) if window100 else (),
    )
