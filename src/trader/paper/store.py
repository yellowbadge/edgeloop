"""Persistence for paper runs. Loads state from the event logs and writes one step in one transaction."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Connection, Engine, Table, func, insert, select, update

from trader.data.snapshot import canonical
from trader.db import schema as t
from trader.paper.model import (
    OPEN,
    Order,
    OrderEvent,
    RiskEvent,
    State,
    Status,
    Step,
    Valuation,
)
from trader.portfolio.ledger import Ledger
from trader.risk.state import RiskState
from trader.signals.baseline import StrategyConfig


def now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def write(engine: Engine) -> Iterator[Connection]:
    """A serialised transaction: concurrent writers queue, and an exception rolls everything back."""
    with engine.begin() as connection:
        connection.execute(update(t.write_lock).values(n=t.write_lock.c.n + 1))
        yield connection


def rows(c: Connection, table: Table, run_id: str, *order: str) -> list[dict[str, Any]]:
    query = select(table).where(table.c.run_id == run_id).order_by(*(table.c[name] for name in order))
    return [dict(r) for r in c.execute(query).mappings()]


def risk_state(c: Connection) -> tuple[RiskState, int]:
    """Account-wide: the latest event wins, so a new run cannot escape a halt."""
    last = c.execute(select(t.risk_events).order_by(t.risk_events.c.seq.desc()).limit(1)).mappings().first()
    return (RiskState(last["to_state"]), last["seq"]) if last else (RiskState.RUNNING, 0)


def load_ledger(c: Connection, run_id: str) -> Ledger:
    ledger = Ledger()
    for r in rows(c, t.paper_ledger, run_id, "sequence"):
        ledger.post(
            date.fromisoformat(r["session"]),
            r["event_type"],
            r["idempotency_key"],
            instrument_id=r["instrument_id"],
            shares=r["shares_delta"],
            cash=r["cash_delta_paise"],
            receivable=r["receivable_delta_paise"],
            detail=json.loads(r["detail_json"]),
        )
    return ledger


def load_orders(c: Connection, run_id: str) -> dict[str, Order]:
    """Every order with its current status and remaining quantity."""
    latest: dict[str, tuple[str, int]] = {
        e["order_id"]: (e["status"], e["remaining"]) for e in rows(c, t.order_events, run_id, "seq")
    }
    out = {}
    for r in rows(c, t.paper_orders, run_id, "created_session", "priority", "order_id"):
        status, remaining = latest[r["order_id"]]
        price = r["price_paise"]
        out[r["order_id"]] = Order(
            r["order_id"],
            r["decision_id"],
            r["instrument_id"],
            r["side"],
            r["quantity"],
            price,
            r["adv_paise"],
            r["priority"],
            date.fromisoformat(r["created_session"]),
            date.fromisoformat(r["expires_session"]),
            Status(status),
            remaining,
        )
    # A split restates the reference price of an open order; reapply it from the events.
    for e in rows(c, t.order_events, run_id, "seq"):
        if e["reason"] == "SPLIT_RESTATED" and e["price_paise"] is not None:
            old = out[e["order_id"]]
            out[e["order_id"]] = Order(**{**asdict(old), "price_paise": e["price_paise"]})
    return out


def to_valuation(r: dict[str, Any]) -> Valuation:
    return Valuation(
        date.fromisoformat(r["session"]),
        r["cash_paise"],
        r["receivable_paise"],
        r["market_value_paise"],
        r["nav_paise"],
        r["peak_paise"],
        r["drawdown"],
        r["daily_return"],
        bool(r["stale"]),
        json.loads(r["holdings_json"]),
        json.loads(r["marks_json"]),
        r["risk_seq"],
    )


def load_state(c: Connection, run_id: str, default_strategy: StrategyConfig) -> State:
    state, seq = risk_state(c)
    last = (
        c.execute(
            select(t.paper_valuations)
            .where(t.paper_valuations.c.run_id == run_id)
            .order_by(t.paper_valuations.c.session.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    previous = to_valuation(dict(last)) if last else None
    config = c.execute(
        select(t.config_events.c.strategy_json)
        .where(t.config_events.c.run_id == run_id)
        .order_by(t.config_events.c.seq.desc())
        .limit(1)
    ).scalar()
    strategy = StrategyConfig.model_validate_json(config) if config else default_strategy
    rebaseline = bool(
        previous
        and c.execute(
            select(func.count())
            .select_from(t.risk_events)
            .where(
                t.risk_events.c.seq > previous.risk_seq,
                t.risk_events.c.rebaseline == 1,
                t.risk_events.c.run_id == run_id,
            )
        ).scalar()
    )
    done = {r["decision_id"] for r in rows(c, t.decision_outcomes, run_id)}
    waiting = [
        (r["decision_id"], r["instrument_id"], date.fromisoformat(r["session"]))
        for r in rows(c, t.decisions, run_id, "session", "instrument_id")
        if r["decision_id"] not in done
    ]
    return State(
        load_ledger(c, run_id),
        strategy,
        state,
        seq,
        {k: o for k, o in load_orders(c, run_id).items() if o.status in OPEN},
        previous,
        rebaseline,
        waiting,
    )


def add_order_events(c: Connection, run_id: str, events: list[OrderEvent]) -> None:
    for e in events:
        c.execute(
            insert(t.order_events).values(
                run_id=run_id,
                order_id=e.order_id,
                session=str(e.session),
                status=e.status,
                remaining=e.remaining,
                filled=e.filled,
                price_paise=e.price_paise,
                reason=e.reason,
                actor=e.actor,
                at=now(),
            )
        )


def add_risk_events(c: Connection, run_id: str | None, events: list[RiskEvent]) -> None:
    for e in events:
        c.execute(
            insert(t.risk_events).values(
                run_id=run_id,
                session=str(e.session) if e.session else None,
                from_state=e.from_state,
                to_state=e.to_state,
                code=e.code,
                actor=e.actor,
                reason=e.reason,
                rebaseline=int(e.rebaseline),
                at=now(),
            )
        )


def save_step(c: Connection, run_id: str, step: Step, state: State, already: int) -> None:
    """`already` is the number of ledger entries loaded before the step."""
    session = str(step.session)
    c.execute(insert(t.paper_steps).values(run_id=run_id, session=session, at=now()))
    for e in state.ledger.entries[already:]:
        c.execute(
            insert(t.paper_ledger).values(
                run_id=run_id,
                sequence=e.sequence,
                session=str(e.session),
                event_type=e.event_type,
                instrument_id=e.instrument_id,
                shares_delta=e.shares_delta,
                cash_delta_paise=e.cash_delta_paise,
                receivable_delta_paise=e.receivable_delta_paise,
                idempotency_key=e.idempotency_key,
                detail_json=canonical(e.detail),
            )
        )
    for d in step.decisions:
        values = asdict(d)
        values["session"] = str(d.session)
        values["risk_codes_json"] = canonical(values.pop("risk_codes"))
        values["detail_json"] = canonical(values.pop("detail"))
        c.execute(insert(t.decisions).values(run_id=run_id, **values))
    for o in step.new_orders:
        values = asdict(o)
        values.pop("status")
        values.pop("remaining")
        values["created_session"], values["expires_session"] = str(o.created_session), str(o.expires_session)
        c.execute(insert(t.paper_orders).values(run_id=run_id, **values))
    add_order_events(c, run_id, step.order_events)
    add_risk_events(c, run_id, step.risk_events)
    for outcome in step.outcomes:
        values = asdict(outcome)
        values["recorded_session"] = str(outcome.recorded_session)
        c.execute(insert(t.decision_outcomes).values(run_id=run_id, **values))
    v = step.valuation
    assert v is not None
    c.execute(
        insert(t.paper_valuations).values(
            run_id=run_id,
            session=session,
            cash_paise=v.cash_paise,
            receivable_paise=v.receivable_paise,
            market_value_paise=v.market_value_paise,
            nav_paise=v.nav_paise,
            peak_paise=v.peak_paise,
            drawdown=v.drawdown,
            daily_return=v.daily_return,
            stale=int(v.stale),
            holdings_json=canonical(v.holdings),
            marks_json=canonical(v.marks),
            risk_seq=risk_state(c)[1],
        )
    )
