"""Point-in-time views: what was knowable at a decision cutoff, and nothing else."""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from trader.domain import ActionType, Bar, CorporateAction, Dataset, cutoff_for


def decision_sessions(sessions: tuple[date, ...]) -> set[date]:
    """Last session of each ISO week that still has a later session to execute in."""
    last: dict[tuple[int, int], date] = {}
    for session in sessions:
        year, week, _ = session.isocalendar()
        last[(year, week)] = session
    return set(last.values()) - {sessions[-1]}


@dataclass
class MarketIndex:
    """Lookup structure over an immutable dataset."""

    data: Dataset
    bars: dict[str, dict[date, Bar]] = field(default_factory=dict)
    actions: dict[str, list[CorporateAction]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        bars: dict[str, dict[date, Bar]] = defaultdict(dict)
        for bar in self.data.bars:
            bars[bar.instrument_id][bar.session] = bar
        actions: dict[str, list[CorporateAction]] = defaultdict(list)
        for action in sorted(self.data.actions, key=lambda a: (a.ex_date, a.action_id)):
            actions[action.instrument_id].append(action)
        self.bars, self.actions = dict(bars), dict(actions)
        self.position = {s: i for i, s in enumerate(self.data.sessions)}

    def members(self, session: date) -> list[str]:
        cutoff = cutoff_for(session)
        state: dict[str, bool] = {}
        for event in sorted(self.data.membership, key=lambda e: (e.effective_date, e.available_at)):
            if event.effective_date <= session and event.available_at <= cutoff:
                state[event.instrument_id] = event.change == "add"
        delisted = {
            a.instrument_id
            for a in self.data.actions
            if a.type is ActionType.DELISTING and a.ex_date <= session and a.available_at <= cutoff
        }
        return sorted(iid for iid, member in state.items() if member and iid not in delisted)

    def visible_bar(self, instrument_id: str, session: date, decision: date) -> Bar | None:
        bar = self.bars.get(instrument_id, {}).get(session)
        if bar is None or session > decision or bar.available_at > cutoff_for(decision):
            return None
        return bar

    def reference_volume(self, instrument_id: str, session: date) -> int:
        """Median volume of the 20 sessions before `session`: what a fill at its open could know."""
        i = self.position[session]
        if not i:
            return 0
        earlier = self.data.sessions[max(0, i - 20) : i]
        bars = (self.visible_bar(instrument_id, s, earlier[-1]) for s in earlier)
        volumes = [b.volume for b in bars if b is not None]
        return int(statistics.median(volumes)) if volumes else 0

    def adjusted_closes(self, instrument_id: str, decision: date) -> list[tuple[date, float]]:
        """Total-return closes as of `decision`, back-adjusted only for actions known by then.

        Stored prices stay raw, so nothing is ever adjusted twice.
        """
        cutoff = cutoff_for(decision)
        series = self.bars.get(instrument_id, {})
        visible = [
            (s, series[s].close)
            for s in self.data.sessions
            if s <= decision and s in series and series[s].available_at <= cutoff
        ]
        known = [
            a
            for a in self.actions.get(instrument_id, [])
            if a.ex_date <= decision and a.available_at <= cutoff and a.type is not ActionType.DELISTING
        ]
        factor = 1.0
        out: list[tuple[date, float]] = []
        pending = sorted(known, key=lambda a: a.ex_date)
        for session, close in reversed(visible):
            while pending and session < pending[-1].ex_date:
                action = pending.pop()
                if action.type is ActionType.DIVIDEND:
                    factor *= max(0.0, 1 - action.cash_paise / close)
                else:
                    factor *= action.ratio_den / action.ratio_num
            out.append((session, close * factor))
        return out[::-1]
