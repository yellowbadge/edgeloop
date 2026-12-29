"""Paper-trading routes and their typed contracts. Every mutation goes through PaperService."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from trader.orchestration.paper import PaperService
from trader.orchestration.paper_views import PaperViews
from trader.orchestration.services import Services
from trader.risk.state import Command
from trader.signals.baseline import StrategyConfig

ACTOR = "human:local-ui"  # whoever holds the session token is treated as the local human


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NewRun(_Body):
    dataset_id: str


class Advance(_Body):
    sessions: int = Field(ge=1, le=500)


class Reason(_Body):
    reason: str = Field(min_length=3, max_length=500)


class SetStrategy(_Body):
    strategy: StrategyConfig
    reason: str = Field(min_length=3, max_length=500)


class Job(BaseModel):
    job_id: str
    status: str
    requested: int
    completed: int
    message: str
    at: str


class Run(BaseModel):
    id: str
    mode: str
    data_kind: str
    dataset_snapshot_id: str
    strategy_id: str
    policy_id: str
    start_session: str
    last_session: str | None
    dataset_as_of: str
    steps: int
    total_steps: int
    starting_cash_paise: int
    nav_paise: int
    cash_paise: int
    drawdown: float
    config_hash: str
    policy_hash: str
    code_hash: str
    env_hash: str
    created_at: str
    latest_job: Job | None


class RiskEventView(BaseModel):
    seq: int
    run_id: str | None
    session: str | None
    from_state: str
    to_state: str
    code: str
    actor: str
    reason: str
    rebaseline: int
    at: str


class Status(BaseModel):
    risk_state: str
    risk_events: list[RiskEventView]


class DecisionView(BaseModel):
    decision_id: str
    instrument_id: str
    session: str
    action: str
    reason_code: str
    rank: int | None
    current_shares: int
    target_shares: int
    requested: int
    approved: int
    risk_outcome: str
    risk_codes: list[str]
    order_status: str | None = None
    detail: dict[str, Any]


class Scout(BaseModel):
    session: str | None
    sessions: list[str]
    items: list[DecisionView]


class OrderView(BaseModel):
    order_id: str
    decision_id: str
    instrument_id: str
    side: str
    quantity: int
    price_paise: int
    adv_paise: int
    priority: int
    created_session: str
    expires_session: str
    status: str
    remaining: int


class PositionView(BaseModel):
    instrument_id: str
    sector: str
    shares: int
    price_paise: int
    value_paise: int
    weight: float
    unrealised_paise: int


class Point(BaseModel):
    session: str
    nav_paise: int
    drawdown: float


class Portfolio(BaseModel):
    as_of: str | None
    nav_paise: int
    cash_paise: int
    receivable_paise: int
    gross_exposure: float
    drawdown: float
    daily_return: float | None
    stale: bool
    realised_paise: int
    unrealised_paise: int
    dividends_paise: int
    fees_paise: int
    positions: list[PositionView]
    sectors: dict[str, float]
    open_orders: list[OrderView]
    limits: dict[str, float]
    policy_id: str
    history: list[Point]


class Journal(BaseModel):
    total: int
    items: list[DecisionView]


class EventView(BaseModel):
    order_id: str
    session: str
    status: str
    remaining: int
    filled: int
    price_paise: int | None
    reason: str
    actor: str
    at: str


class EntryView(BaseModel):
    sequence: int
    session: str
    event_type: str
    instrument_id: str | None
    shares_delta: int
    cash_delta_paise: int
    receivable_delta_paise: int
    idempotency_key: str
    detail: dict[str, Any]


class OutcomeView(BaseModel):
    decision_id: str
    recorded_session: str
    available_at: str
    forward_return: float


class Trace(BaseModel):
    decision: DecisionView
    run: dict[str, str]
    orders: list[OrderView]
    events: list[EventView]
    ledger: list[EntryView]
    outcome: OutcomeView | None


class Reconciliation(BaseModel):
    sessions_checked: int
    mismatched_sessions: list[str]
    filled_in_orders: int
    filled_in_ledger: int
    ok: bool


def paper_router(services: Services) -> APIRouter:
    paper = PaperService(services)
    views = PaperViews(paper)
    router = APIRouter(prefix="/api/v1/paper")

    @router.get("/status")
    def status() -> Status:
        return Status(**views.status())

    @router.get("/runs")
    def runs() -> list[Run]:
        return [Run(**r) for r in views.runs()]

    @router.get("/runs/{run_id}")
    def run(run_id: str) -> Run:
        return Run(**views.run(run_id))

    @router.get("/runs/{run_id}/scout")
    def scout(run_id: str, session: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$")) -> Scout:
        return Scout(**views.scout(run_id, session))

    @router.get("/runs/{run_id}/portfolio")
    def portfolio(run_id: str) -> Portfolio:
        return Portfolio(**views.portfolio(run_id))

    @router.get("/runs/{run_id}/journal")
    def journal(
        run_id: str,
        q: str = Query("", max_length=100),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> Journal:
        return Journal(**views.journal(run_id, q, limit, offset))

    @router.get("/runs/{run_id}/reconcile")
    def reconcile(run_id: str) -> Reconciliation:
        return Reconciliation(**views.reconcile(run_id))

    @router.get("/decisions/{decision_id}")
    def trace(decision_id: str) -> Trace:
        return Trace(**views.trace(decision_id))

    @router.post("/runs")
    def create(body: NewRun) -> Run:
        return Run(**views.run(paper.create_run(body.dataset_id, ACTOR)))

    @router.post("/runs/{run_id}/advance")
    def advance(run_id: str, body: Advance) -> Run:
        paper.advance(run_id, body.sessions, ACTOR)
        return Run(**views.run(run_id))

    @router.post("/risk/{command}")
    def risk(command: Command, body: Reason) -> Status:
        paper.command(command, ACTOR, body.reason)
        return Status(**views.status())

    @router.post("/orders/{order_id}/confirm")
    def confirm(order_id: str) -> Status:
        paper.confirm_order(order_id, ACTOR)
        return Status(**views.status())

    @router.post("/orders/{order_id}/cancel")
    def cancel(order_id: str, body: Reason) -> Status:
        paper.cancel_order(order_id, ACTOR, body.reason)
        return Status(**views.status())

    @router.post("/runs/{run_id}/strategy")
    def set_strategy(run_id: str, body: SetStrategy) -> Run:
        paper.set_strategy(run_id, body.strategy, ACTOR, body.reason)
        return Run(**views.run(run_id))

    @router.post("/runs/{run_id}/strategy/rollback")
    def rollback_strategy(run_id: str, body: Reason) -> Run:
        paper.rollback_strategy(run_id, ACTOR, body.reason)
        return Run(**views.run(run_id))

    return router
