"""Dataset checks. `error` blocks a snapshot; `warning` is recorded and handled downstream."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

from trader.domain import MARKET_CLOSE_UTC, ActionType, Dataset, TimestampProvenance, cutoff_for

JUMP_LIMIT = 0.35


@dataclass(frozen=True, order=True)
class Issue:
    severity: str
    code: str
    instrument_id: str = ""
    session: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def validate(data: Dataset) -> list[Issue]:
    issues: list[Issue] = []

    def add(severity: str, code: str, iid: str = "", session: object = "", detail: str = "") -> None:
        issues.append(Issue(severity, code, iid, str(session), detail))

    def check_provenance(
        iid: str,
        key: object,
        *,
        available_at: datetime,
        retrieved_at: datetime | None,
        provenance: TimestampProvenance | None = None,
        announced_at: datetime | None = None,
        lag_model: str | None = None,
    ) -> None:
        """Fail closed when a historically-knowable timestamp is missing, contradictory, or guessed.
        Retrieval time is never proof of historical availability (TimestampProvenance.RETRIEVAL_ONLY is
        always an error, full stop -- there is no safe way to derive an available_at from it alone)."""
        if provenance is TimestampProvenance.RETRIEVAL_ONLY:
            add("error", "PROVENANCE_RETRIEVAL_ONLY_NOT_PERMITTED", iid, key)
        if provenance is TimestampProvenance.ANNOUNCED and announced_at is None:
            add("error", "PROVENANCE_ANNOUNCED_TIMESTAMP_MISSING", iid, key)
        if provenance is TimestampProvenance.DERIVED and lag_model is None:
            add("error", "PROVENANCE_DERIVED_WITHOUT_LAG_MODEL", iid, key)
        if announced_at is not None and available_at < announced_at:
            add("error", "PROVENANCE_AVAILABLE_AT_PRECEDES_ANNOUNCED", iid, key)
        if retrieved_at is not None and retrieved_at < available_at:
            add("error", "PROVENANCE_RETRIEVED_BEFORE_AVAILABLE", iid, key)

    sessions = list(data.sessions)
    if sessions != sorted(set(sessions)):
        add("error", "CALENDAR_NOT_STRICTLY_INCREASING")
    position = {s: i for i, s in enumerate(sessions)}
    known = {i.id: i for i in data.instruments}
    if len(known) != len(data.instruments):
        add("error", "DUPLICATE_INSTRUMENT")
    if not data.bars:
        add("error", "NO_BARS")

    seen: set[tuple[str, object]] = set()
    series: dict[str, list[tuple[int, int]]] = {}
    for bar in data.bars:
        key = (bar.instrument_id, bar.session)
        if key in seen:
            add("error", "DUPLICATE_BAR", *key)
        seen.add(key)
        if bar.instrument_id not in known:
            add("error", "UNKNOWN_INSTRUMENT", *key)
        if bar.session not in position:
            add("error", "SESSION_NOT_IN_CALENDAR", *key)
            continue
        prices = [p for p in (bar.open, bar.close) if p is not None]
        if bar.low > bar.high or any(not bar.low <= p <= bar.high for p in prices):
            add("error", "OHLC_INCONSISTENT", *key)
        if bar.available_at < datetime.combine(bar.session, MARKET_CLOSE_UTC):
            add("error", "AVAILABLE_BEFORE_CLOSE", *key)
        elif bar.available_at > cutoff_for(bar.session):
            add("warning", "LATE_AVAILABILITY", *key)
        check_provenance(*key, available_at=bar.available_at, retrieved_at=bar.retrieved_at)
        if bar.open is None:
            add("warning", "MISSING_OPEN", *key)
        if bar.halted:
            add("warning", "HALTED", *key)
        series.setdefault(bar.instrument_id, []).append((position[bar.session], bar.close))

    action_days = {(a.instrument_id, position.get(a.ex_date)) for a in data.actions}
    for iid, instrument in known.items():
        points = sorted(series.get(iid, []))
        have = {index for index, _ in points}
        for index, session in enumerate(sessions):
            active = session >= instrument.active_from and (
                instrument.active_to is None or session < instrument.active_to
            )
            if active and index not in have:
                code = "STALE_LATEST_BAR" if index == len(sessions) - 1 else "MISSING_BAR"
                add("warning", code, iid, session)
        for (_, before), (index, after) in zip(points, points[1:], strict=False):
            if abs(after / before - 1) > JUMP_LIMIT and (iid, index) not in action_days:
                add("warning", "UNEXPLAINED_JUMP", iid, sessions[index])

    delisted = {a.instrument_id: a.ex_date for a in data.actions if a.type is ActionType.DELISTING}
    for bar in data.bars:
        if bar.instrument_id in delisted and bar.session >= delisted[bar.instrument_id]:
            add("error", "BAR_AFTER_DELISTING", bar.instrument_id, bar.session)
    for event in data.membership:
        gone = delisted.get(event.instrument_id)
        if gone and event.change == "add" and event.effective_date >= gone:
            add("error", "MEMBERSHIP_AFTER_DELISTING", event.instrument_id, event.effective_date)

    ids: set[str] = set()
    for action in data.actions:
        if action.action_id in ids:
            add("error", "DUPLICATE_ACTION", action.instrument_id, action.ex_date)
        ids.add(action.action_id)
        if action.instrument_id not in known:
            add("error", "UNKNOWN_INSTRUMENT", action.instrument_id, action.ex_date)
        if action.ex_date not in position:
            add("error", "ACTION_DATE_NOT_A_SESSION", action.instrument_id, action.ex_date)
        if action.available_at > cutoff_for(action.ex_date):
            add("warning", "LATE_ACTION", action.instrument_id, action.ex_date)
        if action.type in (ActionType.SPLIT, ActionType.BONUS) and action.ratio_num == action.ratio_den:
            add("error", "SPLIT_RATIO_IS_ONE", action.instrument_id, action.ex_date)
        check_provenance(
            action.instrument_id,
            action.ex_date,
            available_at=action.available_at,
            retrieved_at=action.retrieved_at,
            provenance=action.provenance,
            announced_at=action.announced_at,
            lag_model=action.lag_model,
        )
    for event in data.membership:
        if event.instrument_id not in known:
            add("error", "UNKNOWN_INSTRUMENT", event.instrument_id, event.effective_date)
        check_provenance(
            event.instrument_id,
            event.effective_date,
            available_at=event.available_at,
            retrieved_at=event.retrieved_at,
            provenance=event.provenance,
            announced_at=event.announced_at,
            lag_model=event.lag_model,
        )
    return sorted(issues)
