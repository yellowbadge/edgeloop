"""Localhost API. Only paper simulation can be changed; no broker or live-order endpoint exists.

Protection: loopback bind (CLI), Host allow-list, a per-process session token sent in a header (so there
is no ambient cookie for another site to ride), and an Origin check on every change.
"""

from __future__ import annotations

import hmac
import secrets
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from trader import promotion, shadow
from trader.api.paper import paper_router
from trader.errors import EdgeLoopError, NotFound
from trader.orchestration import integrity
from trader.orchestration.learning_loop import list_experiments, list_findings, list_generations
from trader.orchestration.research import list_model_versions
from trader.orchestration.services import Services, load_strategy
from trader.risk.policy import load_policy
from trader.validation.gates import load_gates

_DEFAULT_GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")

DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


class Health(BaseModel):
    status: str
    mode: str
    live_trading: bool


class DatasetView(BaseModel):
    id: str
    provider_id: str
    rights_policy_id: str
    kind: str
    as_of: str
    schema_version: str
    created_at: str
    row_counts: dict[str, int]
    allowed_purposes: list[str]
    warning_counts: dict[str, int]


class Summary(BaseModel):
    sessions: int
    start_nav_paise: int
    end_nav_paise: int
    max_drawdown: float
    decisions: int
    no_trade_decisions: int
    fills: int
    unfilled: int
    partial: int
    charges_paise: int


class RunView(BaseModel):
    id: str
    type: str
    strategy_id: str
    dataset_snapshot_id: str
    data_kind: str
    status: str
    code_hash: str
    env_hash: str
    config_hash: str
    result_hash: str
    created_at: str
    summary: Summary
    config: dict[str, Any]


class PortfolioRow(BaseModel):
    session: str
    cash_paise: int
    receivable_paise: int
    market_value_paise: int
    nav_paise: int
    stale: bool
    holdings: dict[str, int]


class PortfolioPage(BaseModel):
    items: list[PortfolioRow]
    next_cursor: str | None


class SignalView(BaseModel):
    instrument_id: str
    decision_session: str
    action: str
    reason_code: str
    target_shares: int
    detail: dict[str, Any]


class ModelVersionView(BaseModel):
    id: str
    kind: str
    dataset_snapshot_id: str
    feature_manifest_hash: str
    split_hash: str
    config_json: dict[str, Any]
    config_hash: str
    source_revision: str
    artifact_format: str
    artifact_hash: str
    metrics_json: dict[str, Any]
    metrics_hash: str
    created_at: str


class FindingView(BaseModel):
    id: str
    paper_run_id: str
    as_of: str
    category: str
    decision_ids: list[str]
    sample_count: int
    observation: str
    pattern: str | None
    uncertainty: str
    created_at: str


class TrialView(BaseModel):
    trial_id: str
    generation_id: str
    status: str
    hypothesis: dict[str, Any] | None
    finding_ids: list[str] | None
    champion_config_hash: str | None
    challenger_config_hash: str | None
    window_start: str | None
    window_end: str | None
    metrics: dict[str, Any] | None
    failed_gates: list[str] | None
    registered_at: str
    decided_at: str | None
    reviewed_by: str | None
    review_note: str | None


class ShadowSummaryView(BaseModel):
    shadow_run_id: str
    trial_id: str
    label: str
    challenger_config_hash: str
    dataset_snapshot_id: str
    window_start_session: str
    closed: bool
    created_at: str


class ShadowStepView(BaseModel):
    session: str
    champion_nav_paise: int
    challenger_nav_paise: int
    champion_risk_state: str
    challenger_risk_state: str


class ShadowRunView(BaseModel):
    shadow_run_id: str
    trial_id: str
    label: str
    champion_config_hash: str
    challenger_config_hash: str
    gates_hash: str
    dataset_snapshot_id: str
    window_start_session: str
    code_hash: str
    validation_manifest_hash: str
    closed: bool
    close_reason: str | None
    steps: list[ShadowStepView]
    champion_weekly_reviews: int
    challenger_weekly_reviews: int
    champion_matured_decisions: int
    challenger_matured_decisions: int
    champion_max_drawdown_pct: float
    challenger_max_drawdown_pct: float
    champion_turnover_ratio: float
    challenger_turnover_ratio: float


class PromotionEventView(BaseModel):
    promotion_id: str
    event: str
    shadow_run_id: str
    trial_id: str
    prior_champion_config_hash: str | None
    new_champion_config_hash: str | None
    policy_hash: str | None
    gates_hash: str | None
    dataset_snapshot_id: str | None
    validation_manifest_hash: str | None
    reviewed_by: str
    note: str | None
    at: str


class ChampionView(BaseModel):
    config_hash: str | None
    resolvable: bool
    detail: str | None


class EligibilityView(BaseModel):
    eligible: bool
    reason: str | None
    reproduced: bool | None
    reproducibility_reasons: list[str]


TOKEN_HEADER = "x-edgeloop-token"


def _refusal(request: Request, token: str) -> JSONResponse | None:
    path = request.url.path
    if not path.startswith("/api/") or path == "/api/v1/health":
        return None
    if not hmac.compare_digest(request.headers.get(TOKEN_HEADER, "").encode(), token.encode()):
        return JSONResponse({"code": "UNAUTHORISED", "message": "missing or wrong session token"}, 401)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        same_origin = origin is None or origin == f"http://{request.headers.get('host')}"
        if not same_origin or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"code": "FORBIDDEN_ORIGIN", "message": "cross-origin change refused"}, 403)
    return None


def create_app(services: Services, token: str | None = None) -> FastAPI:
    token = token or secrets.token_urlsafe(32)
    app = FastAPI(title="EdgeLoop", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    # Rejects DNS-rebinding requests that arrive with a foreign Host header. No CORS is configured.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = _refusal(request, token) or await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(EdgeLoopError)
    async def typed(_request: Request, error: EdgeLoopError) -> JSONResponse:
        status = 404 if isinstance(error, NotFound) else 403 if error.code == "RIGHTS_DENIED" else 409
        return JSONResponse({"code": error.code, "message": str(error)}, status_code=status)

    @app.get("/api/v1/health")
    def health() -> Health:
        return Health(status="ok", mode="PAPER_AND_RESEARCH", live_trading=False)

    @app.get("/api/v1/datasets")
    def datasets() -> list[DatasetView]:
        return [DatasetView(**d) for d in services.datasets()]

    @app.get("/api/v1/datasets/{dataset_id}")
    def dataset(dataset_id: str) -> DatasetView:
        return DatasetView(**services.dataset(dataset_id))

    @app.get("/api/v1/runs")
    def runs() -> list[RunView]:
        return [RunView(**r) for r in services.runs()]

    @app.get("/api/v1/runs/{run_id}")
    def run(run_id: str) -> RunView:
        return RunView(**services.run(run_id))

    @app.get("/api/v1/runs/{run_id}/portfolio")
    def portfolio(
        run_id: str,
        cursor: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        limit: int = Query(20, ge=1, le=200),
    ) -> PortfolioPage:
        items = [PortfolioRow(**r) for r in services.portfolio(run_id, cursor, limit)]
        return PortfolioPage(items=items, next_cursor=items[-1].session if len(items) == limit else None)

    @app.get("/api/v1/runs/{run_id}/signals")
    def signals(run_id: str, session: str | None = None) -> list[SignalView]:
        return [SignalView(**s) for s in services.signals(run_id, session)]

    @app.get("/api/v1/research/models")
    def model_versions(dataset_snapshot_id: str | None = None) -> list[ModelVersionView]:
        return [ModelVersionView(**m) for m in list_model_versions(services, dataset_snapshot_id)]

    @app.get("/api/v1/research/findings")
    def findings(paper_run_id: str | None = None) -> list[FindingView]:
        return [FindingView(**f) for f in list_findings(services, paper_run_id)]

    @app.get("/api/v1/research/generations")
    def generations() -> list[str]:
        return list_generations(services)

    @app.get("/api/v1/research/experiments")
    def experiments(generation_id: str | None = None) -> list[TrialView]:
        return [TrialView(**e) for e in list_experiments(services, generation_id)]

    # M5 Section 2: read-only. Only the CLI (`edgeloop shadow start/advance/close`) may start,
    # advance or close a shadow run -- no POST route exists here for any of the three, by the
    # founder's own amendment to docs/M5_SECTION_2_PLAN.md.
    @app.get("/api/v1/research/shadow")
    def shadow_list() -> list[ShadowSummaryView]:
        return [ShadowSummaryView(**r) for r in shadow.list_runs(services)]

    @app.get("/api/v1/research/shadow/{shadow_run_id}")
    def shadow_detail(shadow_run_id: str) -> ShadowRunView:
        run = shadow.read(services, shadow_run_id)
        return ShadowRunView(
            shadow_run_id=run.shadow_run_id,
            trial_id=run.trial_id,
            label=run.label,
            champion_config_hash=run.champion_config_hash,
            challenger_config_hash=run.challenger_config_hash,
            gates_hash=run.gates_hash,
            dataset_snapshot_id=run.dataset_snapshot_id,
            window_start_session=run.window_start_session,
            code_hash=run.code_hash,
            validation_manifest_hash=run.validation_manifest_hash,
            closed=run.closed,
            close_reason=run.close_reason,
            steps=[ShadowStepView(**s.__dict__) for s in run.steps],
            champion_weekly_reviews=run.champion_weekly_reviews,
            challenger_weekly_reviews=run.challenger_weekly_reviews,
            champion_matured_decisions=run.champion_matured_decisions,
            challenger_matured_decisions=run.challenger_matured_decisions,
            champion_max_drawdown_pct=run.champion_max_drawdown_pct,
            challenger_max_drawdown_pct=run.challenger_max_drawdown_pct,
            champion_turnover_ratio=run.champion_turnover_ratio,
            challenger_turnover_ratio=run.challenger_turnover_ratio,
        )

    # Approval Centre (UI-06): read-only. Never a mutating route -- approve/rollback/activate
    # stay CLI-only (CLAUDE.md invariant 5: only a human, in an explicit act outside this API,
    # approves a promotion). `/eligibility` below re-derives a verdict on demand rather than
    # trusting a stored one, the same discipline `promotion.approve` itself relies on, and always
    # tears down its own throwaway isolated-rerun database before returning -- the earlier RP-1
    # pass's temp-directory leak was traced to exactly this kind of call never cleaning up.
    @app.get("/api/v1/promotion/history")
    def promotion_history() -> list[PromotionEventView]:
        return [PromotionEventView(**row) for row in promotion.list_events(services)]

    @app.get("/api/v1/promotion/current")
    def promotion_current() -> ChampionView:
        config_hash = promotion.current_champion(services)
        if config_hash is None:
            return ChampionView(
                config_hash=None, resolvable=False, detail="no promotion has ever been approved"
            )
        try:
            _, actual_hash = promotion.resolve_champion_strategy(services)
            return ChampionView(config_hash=actual_hash, resolvable=True, detail=None)
        except EdgeLoopError as error:
            return ChampionView(config_hash=config_hash, resolvable=False, detail=str(error))

    @app.get("/api/v1/promotion/shadow/{shadow_run_id}/eligibility")
    def promotion_eligibility(shadow_run_id: str) -> EligibilityView:
        run = shadow.read(services, shadow_run_id)
        champion = load_strategy(None)
        policy = load_policy()
        gates = load_gates(_DEFAULT_GATES_PATH)
        isolated = integrity.build_isolated_services(services, run.dataset_snapshot_id)
        try:
            eligibility = shadow.check_eligibility(
                services, isolated, run.trial_id, champion=champion, policy=policy, gates=gates,
                actor="api:readonly",
            )  # fmt: skip
        finally:
            isolated.engine.dispose()
            shutil.rmtree(isolated.data_dir, ignore_errors=True)
        reproduced: bool | None = None
        reasons: list[str] = []
        if eligibility.eligible:
            verify_check = shadow.verify(
                services, shadow_run_id, champion=champion, policy=policy, actor="api:readonly"
            )
            reproduced = verify_check.reproduced
            reasons = list(verify_check.reasons)
        return EligibilityView(
            eligible=eligibility.eligible, reason=eligibility.reason, reproduced=reproduced,
            reproducibility_reasons=reasons,
        )

    app.include_router(paper_router(services))

    if DIST.is_dir():
        app.mount("/", StaticFiles(directory=DIST, html=True), name="ui")
    return app
