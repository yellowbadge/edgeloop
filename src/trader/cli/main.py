"""edgeloop command line. Thin adapter over Services."""

from __future__ import annotations

import functools
import json
import webbrowser
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import typer

from trader import promotion, shadow
from trader.cli import backup as backup_module
from trader.cli import launcher
from trader.config import data_dir
from trader.data.providers import FileProvider, SyntheticProvider
from trader.errors import EdgeLoopError
from trader.execution.costs import Friction
from trader.journal import audit
from trader.orchestration import integrity
from trader.orchestration.learning_loop import evaluate_generation, run_generation
from trader.orchestration.paper import PaperService
from trader.orchestration.paper_views import PaperViews
from trader.orchestration.research import run_diagnostics
from trader.orchestration.services import Services, load_strategy
from trader.risk.policy import load_policy
from trader.risk.state import Command
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import load_gates

app = typer.Typer(no_args_is_help=True, help="Local research only. No live or broker orders.")
data_app = typer.Typer(no_args_is_help=True)
replay_app = typer.Typer(no_args_is_help=True)
research_app = typer.Typer(no_args_is_help=True)
shadow_app = typer.Typer(no_args_is_help=True)
promotion_app = typer.Typer(no_args_is_help=True)
app.add_typer(data_app, name="data", help="Generate, import, validate and list datasets.")
app.add_typer(replay_app, name="replay", help="Run and inspect research replays.")
app.add_typer(research_app, name="research", help="Read-only forecasting diagnostics (M3). No promotion.")
app.add_typer(
    shadow_app,
    name="shadow",
    help=(
        "M5 Section 2: simulated shadow runs for a PASSED trial, synthetic data only. "
        "Historical replay, never forward evidence; no promotion or activation here."
    ),
)
app.add_typer(
    promotion_app,
    name="promotion",
    help=(
        "M5-03/M5-04: human approval and rollback of a shadow run's challenger, bound to its own "
        "exact, re-verified hashes. CLI-only -- never exposed as a mutating API route."
    ),
)
_state: dict[str, str | None] = {"data_dir": None}


@app.callback()
def _root(
    data_dir_option: str = typer.Option(None, "--data-dir", help="Storage outside synced folders."),
) -> None:
    _state["data_dir"] = data_dir_option


def _guard(function: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except EdgeLoopError as error:
            typer.echo(f"{error.code}: {error}", err=True)
            raise typer.Exit(2) from error

    return wrapper


def _services() -> Services:
    return Services(data_dir(_state["data_dir"]))


def _rupees(paise: int) -> str:
    return f"₹{paise / 100:,.2f}"


def _report_ingest(snapshot_id: str, issues: list[Any]) -> None:
    typer.echo(f"snapshot {snapshot_id[:12]}  warnings: {len(issues)}")


@data_app.command("generate")
@_guard
def generate(seed: int = 7) -> None:
    """Create a seeded SYNTHETIC dataset."""
    _report_ingest(*_services().ingest(SyntheticProvider(seed=seed)))


@data_app.command("import")
@_guard
def import_(directory: Path) -> None:
    """Import authorised local CSV or Parquet files (needs rights.json)."""
    _report_ingest(*_services().ingest(FileProvider(directory)))


@data_app.command("list")
@_guard
def list_datasets() -> None:
    for item in _services().datasets():
        typer.echo(
            f"{item['id'][:12]}  {item['kind']:<9}  as of {item['as_of']}  bars {item['row_counts']['bars']}"
        )


@data_app.command("validate")
@_guard
def validate_dataset(snapshot: str) -> None:
    """Re-verify hashes and re-run data checks."""
    issues = _services().revalidate(snapshot)
    for code in sorted({i.code for i in issues}):
        matching = [i for i in issues if i.code == code]
        typer.echo(f"{matching[0].severity:<8}{code:<24}{len(matching)}")
    typer.echo(
        "hashes verified; no blocking errors" if all(i.severity != "error" for i in issues) else "BLOCKED"
    )


@replay_app.command("run")
@_guard
def replay_run(
    snapshot: str, strategy: Path = typer.Option(None), cash_rupees: int = 1_000_000, slippage_bps: int = 5
) -> None:
    run_id = _services().replay(
        snapshot, load_strategy(strategy), cash_rupees * 100, Friction(slippage_bps=slippage_bps)
    )
    typer.echo(f"run {run_id[:8]}")


@research_app.command("report")
@_guard
def research_report(snapshot: str, seed: int = 0) -> None:
    """Fit the M3 reference and ML forecasters on this snapshot's train split, score them on the
    locked test split, and register each as a model version. Read-only: nothing is promoted."""
    report = run_diagnostics(_services(), snapshot, seed)
    typer.echo(f"snapshot {report.dataset_snapshot_id[:12]} ({report.data_kind}) as of {report.as_of}")
    typer.echo(f"split: {report.split}")
    for model in report.models:
        d = model.diagnostics
        typer.echo(
            f"{model.kind:<18} version={model.version_id[:8]} n_test={model.n_test} "
            f"rank_ic={d.rank_ic} pinball={d.pinball_loss} coverage={d.coverage} bias={d.bias}"
        )


@research_app.command("generation-run")
@_guard
def research_generation_run(
    paper_run: str,
    generation_id: str,
    as_of: str,
    start_index: int,
    window_sessions: int,
    lineage_key: str,
    seed: int = 0,
    max_candidates: int = 5,
    gates: Path = Path("configs/experiments/evaluation_gates.synthetic.yaml"),
) -> None:
    """M4-06: review `paper_run` as of `as_of`, propose bounded candidates, and register and
    backtest each as a trial in `generation_id`. Read-only toward risk, execution and promotion:
    nothing here can change the risk policy or activate a strategy. No verdict is decided yet --
    run `research generation-evaluate` once every trial for this generation has been registered.

    `gates` is bound into each trial's registration (M5 Section 1 hardening, finding 2) -- the
    same gates file must be passed to `generation-evaluate` for this generation, or that command's
    reproducibility check fails closed with a `gates_hash mismatch`."""
    services = _services()
    paper = PaperService(services)
    record = PaperViews(paper).run(paper_run)
    config = json.loads(paper._row(paper_run)["config_json"])
    policy = load_policy()
    champion = StrategyConfig.model_validate(config["strategy"])
    report = run_generation(
        services,
        paper_run_id=record["id"],
        as_of=date.fromisoformat(as_of),
        generation_id=generation_id,
        champion=champion,
        policy=policy,
        gates=load_gates(gates),
        dataset_snapshot_id=record["dataset_snapshot_id"],
        start_index=start_index,
        window_sessions=window_sessions,
        lineage_key=lineage_key,
        actor="human:cli",
        seed=seed,
        max_candidates=max_candidates,
    )
    typer.echo(f"findings: {len(report.findings)}")
    for trial in report.registered:
        typer.echo(
            f"registered {trial.trial_id[:8]}  {trial.hypothesis.field} -> {trial.hypothesis.new_value}"
        )
    for reason in report.skipped:
        typer.echo(f"skipped: {reason}")


@research_app.command("generation-evaluate")
@_guard
def research_generation_evaluate(
    paper_run: str,
    generation_id: str,
    gates: Path = Path("configs/experiments/evaluation_gates.synthetic.yaml"),
) -> None:
    """M4-06: Holm-adjust and judge every trial registered in `generation_id`. `paper_run` must be
    the same champion run passed to `generation-run` for this generation -- EL-030's
    reproducibility check re-derives each trial's challenger from this exact champion and refuses
    to call a trial reproduced if it does not match. Synthetic-only gates by default;
    `approved_by` is never set here, and no candidate is ever promoted."""
    services = _services()
    paper = PaperService(services)
    config = json.loads(paper._row(paper_run)["config_json"])
    champion = StrategyConfig.model_validate(config["strategy"])
    policy = load_policy()
    results = evaluate_generation(
        services, generation_id, load_gates(gates), champion=champion, policy=policy, actor="human:cli"
    )
    for r in results:
        typer.echo(
            f"{r['trial_id'][:8]}  {r['verdict']:<13} confidence={r['confidence']:.4f} {r['failed_gates']}"
        )


@shadow_app.command("start")
@_guard
def shadow_start(
    trial_id: str,
    champion_strategy: Path = typer.Option(None, "--champion-strategy"),
    policy: Path = typer.Option(None, "--policy"),
    gates: Path = Path("configs/experiments/evaluation_gates.synthetic.yaml"),
) -> None:
    """Re-verifies this trial's PASSED verdict right now (not merely trusting the stored row),
    then pins its champion/challenger and starts a simulated shadow run over the sessions
    strictly after its own evaluation window. Refuses with a specific reason if the trial is not
    eligible. No promotion, activation, or real market data here."""
    services = _services()
    champion = load_strategy(champion_strategy)
    risk_policy = load_policy(policy) if policy else load_policy()
    gates_obj = load_gates(gates)
    with services.engine.connect() as c:
        registered = shadow._registered(c, trial_id)
    isolated = integrity.build_isolated_services(services, registered["dataset_snapshot_id"])
    run_id = shadow.start(
        services, isolated, trial_id, champion=champion, policy=risk_policy, gates=gates_obj, actor=_ACTOR
    )
    typer.echo(f"shadow run {run_id[:16]}  ({shadow.SIMULATED_SHADOW_LABEL})")


@shadow_app.command("advance")
@_guard
def shadow_advance(shadow_run_id: str, sessions: int, request_id: str = typer.Option(...)) -> None:
    """Advances both arms by up to `sessions` held-back sessions. Idempotent on `--request-id`:
    retrying the same id never double-advances."""
    result = shadow.advance(_services(), shadow_run_id, sessions, request_id=request_id, actor=_ACTOR)
    typer.echo(
        f"completed {result['sessions_completed']}/{result['sessions_requested']} "
        f"(already_recorded={result['already_recorded']})"
    )


@shadow_app.command("close")
@_guard
def shadow_close(shadow_run_id: str, reason: str = typer.Option(...)) -> None:
    shadow.close(_services(), shadow_run_id, reason, actor=_ACTOR)
    typer.echo(f"closed shadow run {shadow_run_id[:16]}: {reason}")


@shadow_app.command("status")
@_guard
def shadow_status(shadow_run_id: str) -> None:
    run = shadow.read(_services(), shadow_run_id)
    typer.echo(run.label)
    typer.echo(f"trial {run.trial_id[:8]}  closed={run.closed}  steps={len(run.steps)}")
    typer.echo(
        f"champion    weekly_reviews={run.champion_weekly_reviews}  "
        f"matured_decisions={run.champion_matured_decisions}  "
        f"max_drawdown={run.champion_max_drawdown_pct:.2f}%  turnover={run.champion_turnover_ratio:.3f}"
    )
    typer.echo(
        f"challenger  weekly_reviews={run.challenger_weekly_reviews}  "
        f"matured_decisions={run.challenger_matured_decisions}  "
        f"max_drawdown={run.challenger_max_drawdown_pct:.2f}%  turnover={run.challenger_turnover_ratio:.3f}"
    )
    for step in run.steps:
        typer.echo(
            f"{step.session}  champion {_rupees(step.champion_nav_paise)} ({step.champion_risk_state})  "
            f"challenger {_rupees(step.challenger_nav_paise)} ({step.challenger_risk_state})"
        )


@shadow_app.command("verify")
@_guard
def shadow_verify(
    shadow_run_id: str,
    champion_strategy: Path = typer.Option(None, "--champion-strategy"),
    policy: Path = typer.Option(None, "--policy"),
) -> None:
    """Independently re-derives this shadow run's own champion/challenger arms in a throwaway
    database and compares them row for row -- the same isolated-rerun discipline
    `trader.orchestration.integrity.verify_reproducibility` already applies to a trial's backtest."""
    champion = load_strategy(champion_strategy)
    risk_policy = load_policy(policy) if policy else load_policy()
    check = shadow.verify(_services(), shadow_run_id, champion=champion, policy=risk_policy, actor=_ACTOR)
    typer.echo(f"reproduced={check.reproduced}")
    for reason in check.reasons:
        typer.echo(f"  - {reason}")


@promotion_app.command("approve")
@_guard
def promotion_approve(
    shadow_run_id: str,
    note: str = typer.Option(..., help="Why this promotion is being approved."),
    champion_strategy: Path = typer.Option(None, "--champion-strategy"),
    policy: Path = typer.Option(None, "--policy"),
    gates: Path = Path("configs/experiments/evaluation_gates.synthetic.yaml"),
) -> None:
    """Requires the shadow run to be closed and non-empty, re-derives its trial's eligibility from
    scratch (never trusting a stored PASSED string), re-verifies the shadow run's own recorded
    history still reproduces, and refuses a stale champion baseline -- only then records one human
    approval bound to its exact hashes. No risk policy, validator or gate is touched; no live order
    path exists to act on this; nothing here activates the new champion in a paper run."""
    services = _services()
    champion = load_strategy(champion_strategy)
    risk_policy = load_policy(policy) if policy else load_policy()
    gates_obj = load_gates(gates)
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=risk_policy, gates=gates_obj,
        reviewed_by=_ACTOR, note=note,
    )  # fmt: skip
    typer.echo(f"promoted  promotion_id={promotion_id[:16]}  shadow_run={shadow_run_id[:16]}")


@promotion_app.command("rollback")
@_guard
def promotion_rollback(promotion_id: str, reason: str = typer.Option(...)) -> None:
    """Reverts the most recent promotion back to whatever champion config hash was active
    immediately before it, as a new append-only event -- it never edits the promotion it reverses."""
    promotion.rollback(_services(), promotion_id, reviewed_by=_ACTOR, reason=reason)
    typer.echo(f"rolled back  promotion_id={promotion_id[:16]}: {reason}")


@promotion_app.command("history")
@_guard
def promotion_history() -> None:
    for row in promotion.list_events(_services()):
        prior = (row["prior_champion_config_hash"] or "—")[:10]
        new = (row["new_champion_config_hash"] or "—")[:10]
        typer.echo(
            f"{row['at'][:19]}  {row['event']:<11}  promotion={row['promotion_id'][:12]}  "
            f"shadow_run={row['shadow_run_id'][:12]}  {prior} -> {new}  by {row['reviewed_by']}"
        )


@promotion_app.command("current")
@_guard
def promotion_current() -> None:
    champion_hash = promotion.current_champion(_services())
    typer.echo(champion_hash if champion_hash else "no promotion has ever been approved")


@promotion_app.command("activate")
@_guard
def promotion_activate(
    promotion_id: str = typer.Option(None, help="Defaults to the currently active promotion."),
    policy: Path = typer.Option(None, "--policy"),
    starting_cash: int = typer.Option(100_000_000, help="Paise."),
) -> None:
    """A separate, explicit human action from `promotion approve`: resolves and hash-verifies the
    currently active (or named) promoted champion's exact strategy, then starts one new, ordinary
    paper run with it. Never runs automatically from `approve`; never touches any existing run,
    ledger or risk state."""
    risk_policy = load_policy(policy) if policy else load_policy()
    run_id = promotion.activate_in_new_paper_run(
        _services(), reviewed_by=_ACTOR, policy=risk_policy, promotion_id=promotion_id,
        starting_cash_paise=starting_cash,
    )  # fmt: skip
    typer.echo(f"activated  paper_run={run_id[:16]}")


@replay_app.command("list")
@_guard
def replay_list() -> None:
    for run in _services().runs():
        typer.echo(f"{run['id'][:8]}  {run['data_kind']:<9}  {run['strategy_id']}  {run['created_at'][:19]}")


@replay_app.command("show")
@_guard
def replay_show(run: str, session: str = typer.Option(None, help="Decision date, default latest.")) -> None:
    services = _services()
    record = services.run(run)
    summary = record["summary"]
    typer.echo(f"{record['data_kind']} RESEARCH REPLAY — mechanics only, no risk gate, not performance")
    typer.echo(f"run {record['id']}\nresult {record['result_hash']}")
    typer.echo(
        f"sessions {summary['sessions']}  fills {summary['fills']}  unfilled {summary['unfilled']}  "
        f"partial {summary['partial']}"
    )
    typer.echo(
        f"NAV {_rupees(summary['start_nav_paise'])} -> {_rupees(summary['end_nav_paise'])}  "
        f"charges {_rupees(summary['charges_paise'])}  max drawdown {summary['max_drawdown']:.2%}"
    )
    for item in services.signals(record["id"], session):
        typer.echo(
            f"  {item['decision_session']}  {item['instrument_id']}  {item['action']:<8}"
            f"{item['reason_code']:<22}target {item['target_shares']}"
        )


@replay_app.command("export")
@_guard
def replay_export(run: str, out: Path) -> None:
    typer.echo(_services().export_run(run, out))


@app.command("demo")
@_guard
def demo(seed: int = 7) -> None:
    """Generate synthetic data and run the baseline on it."""
    services = _services()
    snapshot_id, issues = services.ingest(SyntheticProvider(seed=seed))
    _report_ingest(snapshot_id, issues)
    run_id = services.replay(snapshot_id, load_strategy(None))
    typer.echo(f"run {run_id[:8]}\nInspect: edgeloop replay show {run_id[:8]}\nBrowse:  edgeloop start")


@app.command("audit")
@_guard
def audit_check() -> None:
    """Verify the audit hash chain."""
    with _services().engine.connect() as connection:
        typer.echo(f"{audit.verify_chain(connection)} audit events, chain intact")


@app.command("backup")
@_guard
def backup_cmd(dest: Path = typer.Argument(..., help="Folder to create the timestamped backup in.")) -> None:
    """Back up the database and dataset snapshots. Safe to run while a server is up."""
    out = backup_module.backup(data_dir(_state["data_dir"]), dest)
    typer.echo(f"backup written to {out}")


@app.command("restore")
@_guard
def restore_cmd(
    backup_dir: Path,
    force: bool = typer.Option(False, help="Overwrite a non-empty data directory."),
) -> None:
    """Restore a backup made with `edgeloop backup` and verify the audit chain afterwards."""
    dir_ = data_dir(_state["data_dir"])
    running = launcher.read_lock(dir_)
    if running is not None:
        typer.echo("ALREADY_RUNNING: stop the server first (`edgeloop stop`)", err=True)
        raise typer.Exit(2)
    backup_module.restore(backup_dir, dir_, force=force)
    with _services().engine.connect() as connection:
        count = audit.verify_chain(connection)
    typer.echo(f"restored to {dir_}; {count} audit events, chain intact")


@app.command("start")
@_guard
def start(port: int = 8765, open_browser: bool = True) -> None:
    """Serve the terminal on 127.0.0.1 only (Ctrl-C, or `edgeloop stop` from another
    terminal, to stop)."""
    import os
    import secrets
    import socket

    import uvicorn

    from trader.api.app import create_app

    dir_ = data_dir(_state["data_dir"])
    running = launcher.read_lock(dir_)
    if running is not None:
        typer.echo(
            f"ALREADY_RUNNING: pid {running.pid} on port {running.port}; "
            "see `edgeloop status` or `edgeloop stop`",
            err=True,
        )
        raise typer.Exit(2)
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            typer.echo(f"PORT_IN_USE: {port} is taken by another process; pass --port", err=True)
            raise typer.Exit(2) from None
    supplied = os.environ.get("EDGELOOP_SESSION_TOKEN", "")
    if supplied and len(supplied) < 32:
        typer.echo("EDGELOOP_SESSION_TOKEN must be at least 32 characters", err=True)
        raise typer.Exit(2)
    token = supplied or secrets.token_urlsafe(32)
    application = create_app(_services(), token)
    # The token travels in the URL fragment, which browsers never send to a server.
    address = f"http://127.0.0.1:{port}/#token={token}"
    typer.echo(f"Open {address}" if not supplied else f"Serving on port {port} with your session token")
    if open_browser:
        webbrowser.open(address)
    launcher.write_lock(dir_, os.getpid(), port)
    try:
        uvicorn.run(application, host="127.0.0.1", port=port, log_level="warning")
    finally:
        launcher.clear_lock(dir_)


@app.command("status")
@_guard
def status() -> None:
    """Show whether a server (started with `edgeloop start`) is running for this data
    directory."""
    lock = launcher.read_lock(data_dir(_state["data_dir"]))
    if lock is None:
        typer.echo("not running")
        return
    typer.echo(f"running  pid {lock.pid}  port {lock.port}  since {lock.started_at}")


@app.command("stop")
@_guard
def stop(timeout: float = 10.0) -> None:
    """Ask a running server (started with `edgeloop start`) to shut down. Not an error if
    nothing was running."""
    typer.echo("stopped" if launcher.stop(data_dir(_state["data_dir"]), timeout=timeout) else "not running")


paper_app = typer.Typer(no_args_is_help=True, help="Risk-gated simulated paper trading. Never a broker.")
app.add_typer(paper_app, name="paper")
_ACTOR = "human:local-cli"


def _paper() -> tuple[PaperService, PaperViews]:
    service = PaperService(_services())
    return service, PaperViews(service)


def _show_run(views: PaperViews, run: str) -> None:
    record = views.run(run)
    state = views.status()["risk_state"]
    typer.echo(f"PAPER · {record['data_kind']} · simulated feed, not forward evidence")
    typer.echo(f"run {record['id']}  risk {state}  policy {record['policy_id']}")
    typer.echo(
        f"sessions {record['steps']}/{record['total_steps']}  data to {record['last_session']}  "
        f"NAV {_rupees(record['nav_paise'])}  cash {_rupees(record['cash_paise'])}  "
        f"drawdown {record['drawdown']:.2%}"
    )


@paper_app.command("create")
@_guard
def paper_create(
    dataset: str,
    strategy: Path = typer.Option(None, help="Strategy config, default momentum-trend-v1."),
    policy: Path = typer.Option(None, help="Risk policy config, default synthetic-test-v1."),
) -> None:
    service, views = _paper()
    run_id = service.create_run(
        dataset,
        _ACTOR,
        strategy=load_strategy(strategy),
        policy=load_policy(policy) if policy else None,
    )
    _show_run(views, run_id)


@paper_app.command("advance")
@_guard
def paper_advance(run: str, sessions: int = 5) -> None:
    service, views = _paper()
    result = service.advance(run, sessions, _ACTOR)
    typer.echo(f"processed {result['completed']} of {result['requested']} sessions")
    _show_run(views, run)


@paper_app.command("demo")
@_guard
def paper_demo(sessions: int = 120, seed: int = 7) -> None:
    """Generate synthetic data, start a paper run and advance it."""
    services = _services()
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=seed))
    service = PaperService(services)
    run = service.create_run(snapshot_id, _ACTOR)
    service.advance(run, sessions, _ACTOR)
    _show_run(PaperViews(service), run)
    typer.echo(f"Browse:  edgeloop start\nCheck:   edgeloop paper reconcile {run[:8]}")


@paper_app.command("show")
@_guard
def paper_show(run: str) -> None:
    _, views = _paper()
    _show_run(views, run)
    book = views.portfolio(run)
    for p in book["positions"]:
        typer.echo(
            f"  {p['instrument_id']}  {p['shares']:>7}  {_rupees(p['value_paise'])}  {p['weight']:.1%}"
        )
    for o in book["open_orders"]:
        typer.echo(
            f"  order {o['order_id']}  {o['side']} {o['remaining']} {o['instrument_id']}  {o['status']}"
        )


@paper_app.command("journal")
@_guard
def paper_journal(run: str, query: str = "", limit: int = 20) -> None:
    _, views = _paper()
    for d in views.journal(run, query, limit)["items"]:
        typer.echo(
            f"{d['session']}  {d['instrument_id']}  {d['action']:<8}{d['risk_outcome']:<15}"
            f"{d['order_status'] or '-':<18}{d['reason_code']} {','.join(d['risk_codes'])}"
        )


@paper_app.command("reconcile")
@_guard
def paper_reconcile(run: str) -> None:
    _, views = _paper()
    result = views.reconcile(run)
    typer.echo(
        f"sessions checked {result['sessions_checked']}  mismatches {len(result['mismatched_sessions'])}  "
        f"filled: orders {result['filled_in_orders']} / ledger {result['filled_in_ledger']}  "
        f"{'OK' if result['ok'] else 'FAILED'}"
    )
    if not result["ok"]:
        raise typer.Exit(1)


@paper_app.command("risk")
@_guard
def paper_risk(
    command: Command = typer.Argument(None), reason: str = typer.Option("", help="Required to change.")
) -> None:
    """Show the risk state, or pause / resume / halt / reset it."""
    service, views = _paper()
    if command is not None:
        service.command(command, _ACTOR, reason)
    status = views.status()
    typer.echo(f"risk state {status['risk_state']}")
    for e in status["risk_events"][:5]:
        typer.echo(f"  {e['at'][:19]}  {e['code']:<15}{e['from_state']} -> {e['to_state']}  {e['reason']}")


@paper_app.command("confirm")
@_guard
def paper_confirm(order_id: str) -> None:
    _paper()[0].confirm_order(order_id, _ACTOR)
    typer.echo("confirmed")


@paper_app.command("cancel")
@_guard
def paper_cancel(order_id: str, reason: str = typer.Option(...)) -> None:
    _paper()[0].cancel_order(order_id, _ACTOR, reason)
    typer.echo("cancelled")


@paper_app.command("strategy-set")
@_guard
def paper_strategy_set(run: str, strategy: Path, reason: str = typer.Option(...)) -> None:
    """Change a run's strategy from its next step. Executed history is never rewritten."""
    service, views = _paper()
    config = load_strategy(strategy)
    service.set_strategy(run, config, _ACTOR, reason)
    typer.echo(f"strategy changed to {config.id}: {reason}")
    _show_run(views, run)


@paper_app.command("strategy-rollback")
@_guard
def paper_strategy_rollback(run: str, reason: str = typer.Option(...)) -> None:
    service, views = _paper()
    previous = service.rollback_strategy(run, _ACTOR, reason)
    typer.echo(f"rolled back to {previous.id}")
    _show_run(views, run)
