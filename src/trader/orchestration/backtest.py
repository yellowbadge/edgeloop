"""M4: the "Backtest" step between a registered experiment and the Validator.

Runs a champion and a challenger through the same paper-engine pipeline -- same dataset snapshot,
start session, session count, risk policy and starting cash -- at base cost and again at the
evaluation protocol's stress slippage (docs/EVALUATION_PROTOCOL.md). Both arms go through the real
risk gate; this module never bypasses it, it only drives `PaperService` the same way the CLI does.

EL-034: `risk_violations` on `WindowResult` is now only the count of genuinely unauthorized,
risk-increasing executions (`trader.orchestration.risk_audit.detect_unauthorized_execution`) --
the one class of risk event that must fail the integrity gate. Passive drift, and the engine
correctly opening a review or halt, are real events that are never discarded, but they do not by
themselves mean the candidate's *decision logic* is untrustworthy the way a leak, a non-reproducing
run, or an actual gate bypass does; they are reported separately on `WindowResult` for
guardrail-level and human judgement instead.

M5 Section 1 hardening: the audit now covers all four arms (base *and* stress cost, for both the
champion and the challenger -- an earlier pass only audited the two base-cost run ids) and the
sector cap alongside position/gross/cash-floor, using the dataset's own instrument-to-sector map
(the same one `paper.engine.Engine` builds from `data.instruments`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from trader.db import schema as t
from trader.execution.costs import Friction
from trader.orchestration import risk_audit
from trader.orchestration.paper import PaperService
from trader.paper import store
from trader.risk.policy import RiskPolicy
from trader.signals.baseline import StrategyConfig
from trader.validation.metrics import ArmResult

STRESS_SLIPPAGE_BPS = 15


@dataclass(frozen=True)
class WindowResult:
    champion_base: ArmResult
    challenger_base: ArmResult
    champion_stress: ArmResult
    challenger_stress: ArmResult
    risk_violations: int  # unauthorized executions only (EL-034); see `unauthorized_execution_findings`
    unauthorized_execution_findings: tuple[str, ...]  # never hidden, even when risk_violations == 0
    drift_events: int
    triggered_reviews: int
    triggered_halts: int
    manual_events: int
    matured_decisions: int
    window_start: str
    window_end: str
    champion_run_id: str
    challenger_run_id: str
    champion_stress_run_id: str
    challenger_stress_run_id: str


def _matured_decisions(service: PaperService, run_id: str) -> int:
    """One weekly decision date is one observation, however many instruments were scored on it
    (docs/EVALUATION_PROTOCOL.md): count distinct dates that have at least one matured outcome."""
    with service.engine.connect() as c:
        dates = c.execute(
            select(t.decisions.c.session)
            .join(t.decision_outcomes, t.decision_outcomes.c.decision_id == t.decisions.c.decision_id)
            .where(t.decisions.c.run_id == run_id)
            .distinct()
        )
        return len(list(dates))


def _run_arm(
    service: PaperService,
    dataset_snapshot_id: str,
    actor: str,
    *,
    strategy: StrategyConfig,
    policy: RiskPolicy,
    friction: Friction,
    start_index: int,
    sessions: int,
) -> tuple[str, ArmResult, str, str]:
    run_id = service.create_run(
        dataset_snapshot_id,
        actor,
        strategy=strategy,
        policy=policy,
        friction=friction,
        start_index=start_index,
    )
    with service.engine.connect() as c:
        already = len(store.rows(c, t.paper_steps, run_id, "session"))
    # `create_run` is content-addressed: a champion arm shared by several trials in one generation
    # collides on the same run_id and need not be re-advanced past what an earlier trial already did.
    remaining = sessions - already
    if remaining > 0:
        service.advance(run_id, remaining, actor)
    elif remaining < 0:
        raise ValueError(f"run {run_id} already has {already} sessions, more than this window's {sessions}")
    with service.engine.connect() as c:
        valuations = store.rows(c, t.paper_valuations, run_id, "session")
        orders = list(c.execute(select(t.paper_orders).where(t.paper_orders.c.run_id == run_id)).mappings())
        fills = list(c.execute(select(t.order_events).where(t.order_events.c.run_id == run_id)).mappings())
    side = {o["order_id"]: o["side"] for o in orders}
    buy = sum(f["filled"] * (f["price_paise"] or 0) for f in fills if side.get(f["order_id"]) == "buy")
    sell = sum(f["filled"] * (f["price_paise"] or 0) for f in fills if side.get(f["order_id"]) == "sell")
    returns = tuple(v["daily_return"] for v in valuations if v["daily_return"] is not None)
    max_dd = max((v["drawdown"] for v in valuations), default=0.0)
    mean_nav = sum(v["nav_paise"] for v in valuations) / len(valuations) if valuations else 0.0
    start = valuations[0]["session"] if valuations else ""
    end = valuations[-1]["session"] if valuations else ""
    return run_id, ArmResult(returns, max_dd, mean_nav, int(buy), int(sell)), start, end


def run_window(
    service: PaperService,
    dataset_snapshot_id: str,
    actor: str,
    *,
    champion: StrategyConfig,
    challenger: StrategyConfig,
    policy: RiskPolicy,
    start_index: int,
    sessions: int,
) -> WindowResult:
    """Both arms share the dataset, policy, start session and session count; only the strategy (and,
    for the stress pair, the slippage) differs -- the protocol's "identical datasets, costs,
    calendars, execution assumptions and risk controls" requirement."""
    base, stress = Friction(), Friction(slippage_bps=STRESS_SLIPPAGE_BPS)
    champion_id, champion_base, start, end = _run_arm(
        service, dataset_snapshot_id, actor, strategy=champion, policy=policy, friction=base,
        start_index=start_index, sessions=sessions,
    )  # fmt: skip
    challenger_id, challenger_base, _, _ = _run_arm(
        service, dataset_snapshot_id, actor, strategy=challenger, policy=policy, friction=base,
        start_index=start_index, sessions=sessions,
    )  # fmt: skip
    champion_stress_id, champion_stress, _, _ = _run_arm(
        service, dataset_snapshot_id, actor, strategy=champion, policy=policy, friction=stress,
        start_index=start_index, sessions=sessions,
    )  # fmt: skip
    challenger_stress_id, challenger_stress, _, _ = _run_arm(
        service, dataset_snapshot_id, actor, strategy=challenger, policy=policy, friction=stress,
        start_index=start_index, sessions=sessions,
    )  # fmt: skip

    _, data, _ = service.services.load(dataset_snapshot_id)
    sectors = {i.id: i.sector for i in data.instruments}
    run_ids_by_friction = (
        (champion_id, base),
        (challenger_id, base),
        (champion_stress_id, stress),
        (challenger_stress_id, stress),
    )
    events: dict[str, list[Any]] = {}
    unauthorized: list[str] = []
    with service.engine.connect() as c:
        for run_id, friction in run_ids_by_friction:
            events[run_id] = list(
                c.execute(select(t.risk_events).where(t.risk_events.c.run_id == run_id)).mappings()
            )
            unauthorized += [
                f"{run_id[:12]}: {finding}"
                for finding in risk_audit.detect_unauthorized_execution(
                    c, run_id, policy, friction, sectors=sectors
                )
            ]
    breakdown = risk_audit.classify([e for rows in events.values() for e in rows])
    matured = _matured_decisions(service, challenger_id)
    return WindowResult(
        champion_base,
        challenger_base,
        champion_stress,
        challenger_stress,
        len(unauthorized),
        tuple(unauthorized),
        breakdown.drift_events,
        breakdown.triggered_reviews,
        breakdown.triggered_halts,
        breakdown.manual_events,
        matured,
        start,
        end,
        champion_id,
        challenger_id,
        champion_stress_id,
        challenger_stress_id,
    )
