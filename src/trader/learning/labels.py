"""Point-in-time, 5-session, market-relative forward return labels (M3-01).

A label is only as point-in-time as its inputs: the universe membership, the entry and exit prices,
and the corporate-action adjustment all use the same `available_at <= cutoff` rule as every other
decision in this codebase (CLAUDE.md invariant 3). Nothing here peeks past what was knowable at the
exit session's cutoff.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date

from trader.data.universe import MarketIndex
from trader.domain import ActionType

HOLD_SESSIONS = 5  # entry at decision + 1, exit at decision + 1 + HOLD_SESSIONS


@dataclass(frozen=True)
class LabelRow:
    instrument_id: str
    decision: date
    entry_session: date
    exit_session: date
    entry_price: float
    exit_price: float
    raw_return: float
    market_return: float
    label: float  # raw_return - market_return
    status: str  # "normal" | "delisted" | "suspended_carried"


def _resolve_exit(market: MarketIndex, instrument_id: str, exit_session: date) -> tuple[float, str] | None:
    """The exit price as of `exit_session`, resolving a suspension or delisting rather than
    dropping the row. `None` only when there is truly nothing to resolve from (the name never
    traded up to this point), which is a data-coverage limit, not an outcome to invent."""
    series = dict(market.adjusted_closes(instrument_id, exit_session))
    if exit_session in series:
        return series[exit_session], "normal"
    delistings = [
        a
        for a in market.actions.get(instrument_id, [])
        if a.type is ActionType.DELISTING and a.ex_date <= exit_session
    ]
    if delistings:
        # Delisting ends the instrument, so there is no later split to back-adjust this recovery
        # value for; it is already the actual per-share payout, in the same paise unit as a close.
        return float(delistings[0].cash_paise), "delisted"
    last_known = max((d for d in series if d <= exit_session), default=None)
    if last_known is None:
        return None
    return series[last_known], "suspended_carried"  # a gap with no delisting: carry the last print


def build_labels(market: MarketIndex, decision: date) -> list[LabelRow]:
    """One label per member of the point-in-time universe at `decision`. Suspensions and delistings
    are resolved (see `_resolve_exit`), not dropped; only a name with no observable entry price at
    all (never listed yet, or listed with no bar) is left out, since there is nothing to label."""
    sessions = market.data.sessions
    i = sessions.index(decision)
    if i + 1 + HOLD_SESSIONS >= len(sessions):
        return []  # too close to the end of this dataset for a label to mature yet
    entry_session = sessions[i + 1]
    exit_session = sessions[i + 1 + HOLD_SESSIONS]

    raw: dict[str, tuple[float, float, str]] = {}
    for instrument_id in market.members(decision):
        entry_series = dict(market.adjusted_closes(instrument_id, entry_session))
        entry_price = entry_series.get(entry_session)
        if entry_price is None:
            continue  # nothing was observable to enter at; not a resolvable outcome
        resolved = _resolve_exit(market, instrument_id, exit_session)
        if resolved is None:
            continue
        exit_price, status = resolved
        raw[instrument_id] = (entry_price, exit_price, status)

    if not raw:
        return []
    raw_returns = {iid: exit_price / entry_price - 1 for iid, (entry_price, exit_price, _) in raw.items()}
    market_return = statistics.fmean(raw_returns.values())
    return [
        LabelRow(
            instrument_id=iid,
            decision=decision,
            entry_session=entry_session,
            exit_session=exit_session,
            entry_price=entry_price,
            exit_price=exit_price,
            raw_return=raw_returns[iid],
            market_return=market_return,
            label=raw_returns[iid] - market_return,
            status=status,
        )
        for iid, (entry_price, exit_price, status) in raw.items()
    ]
