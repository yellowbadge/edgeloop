"""M5-06: crash recovery for the learning loop, synthetic data only.

EL-023 drilled the paper engine's own job system against a hard process kill. The learning loop
sits a layer above it and has its own, separate failure surfaces: a generation's trial registration
loop, and the verdict/holdout-consumption step `evaluate_generation` performs once per trial. This
module drills those directly:

- a real `kill -9` against the actual `edgeloop research generation-run` CLI subprocess, mid-loop,
  followed by a resumption of the identical command from the parent process, checked against the
  live sqlite file both processes share (WAL mode, cross-process, per `trader.db.engine.open_engine`);
- two worker threads racing to register the same hypothesis against one shared engine;
- two independent generations advanced concurrently in separate subprocesses, one of them killed,
  to confirm a dead worker on one generation can never touch another's active one;
- `evaluate_generation` called twice over the same generation, in-process, to confirm the fix this
  session made to `trader.experiments.recorded_verdicts` actually holds: a retried or duplicated
  call must not double a trial's verdict event or its holdout-window consumption;
- two worker *threads* racing to call `evaluate_generation` on the same generation *at the same
  time* (M5 Section 1 hardening, finding 3) -- distinct from the sequential duplicate-call tests
  above, which never actually race: this drives a genuine `uq_experiment_terminal_verdict` conflict
  and checks `evaluate_generation`'s `Conflict` fallback resolves it to the one persisted verdict
  rather than letting the exception escape the losing thread.

All of this is synthetic-only, local, and never touches a broker or live order path.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from threading import Thread

import pytest
from sqlalchemy import select

from trader.data.providers import SyntheticProvider
from trader.db import schema as t
from trader.experiments import DuplicateHypothesis, register
from trader.orchestration.learning_loop import evaluate_generation, run_generation
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

HUMAN = "human:test"
GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")
GATES = load_gates(GATES_PATH)


def _fixture(tmp_path: Path) -> tuple[Services, str, str, date]:
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=31, n_sessions=500))
    paper = PaperService(services)
    run_id = paper.create_run(
        snapshot_id, HUMAN, strategy=StrategyConfig(), policy=load_policy(), start_index=100
    )
    paper.advance(run_id, 150, HUMAN)
    with services.engine.connect() as c:
        from trader.paper import store

        last_session = store.rows(c, t.paper_steps, run_id, "session")[-1]["session"]
    return services, run_id, snapshot_id, date.fromisoformat(last_session)


_EDGELOOP_BIN = str(Path(sys.executable).parent / "edgeloop")


def _cli_args(tmp_path: Path, run_id: str, generation_id: str, as_of: date, *, seed: int) -> list[str]:
    return [
        _EDGELOOP_BIN,
        "--data-dir",
        str(tmp_path),
        "research",
        "generation-run",
        run_id,
        generation_id,
        str(as_of),
        "260",
        "60",
        f"lineage-{generation_id}",
        "--seed",
        str(seed),
    ]


def _registered_rows(tmp_path: Path, generation_id: str) -> list[dict]:
    services = Services(tmp_path)
    with services.engine.connect() as c:
        return [
            dict(r)
            for r in c.execute(
                select(t.experiment_events)
                .where(t.experiment_events.c.generation_id == generation_id)
                .where(t.experiment_events.c.event == "registered")
            ).mappings()
        ]


def test_a_hard_kill_mid_generation_leaves_no_duplicate_trials_and_resumes_cleanly(tmp_path):
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    generation_id = "gen-crash"
    args = _cli_args(tmp_path, run_id, generation_id, as_of, seed=9)

    proc = subprocess.Popen(
        args, cwd=Path(__file__).resolve().parents[2], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        deadline = time.monotonic() + 20
        registered_before_kill = 0
        while time.monotonic() < deadline:
            rows = _registered_rows(tmp_path, generation_id)
            if rows:
                registered_before_kill = len(rows)
                break
            time.sleep(0.05)
        assert registered_before_kill >= 1, "the subprocess never registered a single trial in time"
    finally:
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)

    # Resume: the identical command, from the parent process, against the same on-disk database.
    result = subprocess.run(
        args, cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr

    rows = _registered_rows(tmp_path, generation_id)
    hashes = [r["challenger_config_hash"] for r in rows]
    assert len(hashes) == len(set(hashes)), (
        f"duplicate trials registered after resuming a killed generation: {rows}"
    )


def test_one_workers_hard_kill_never_touches_another_active_generation(tmp_path):
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    victim_args = _cli_args(tmp_path, run_id, "gen-victim", as_of, seed=10)
    survivor_args = _cli_args(tmp_path, run_id, "gen-survivor", as_of, seed=11)

    victim = subprocess.Popen(
        victim_args,
        cwd=Path(__file__).resolve().parents[2],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    survivor = subprocess.Popen(
        survivor_args,
        cwd=Path(__file__).resolve().parents[2],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not _registered_rows(tmp_path, "gen-victim"):
            time.sleep(0.05)
        os.kill(victim.pid, signal.SIGKILL)
    finally:
        victim.wait(timeout=10)
    survivor.wait(timeout=60)
    assert survivor.returncode == 0

    survivor_rows = _registered_rows(tmp_path, "gen-survivor")
    assert survivor_rows, "the untouched generation never made any registration progress"
    assert all(r["generation_id"] == "gen-survivor" for r in survivor_rows)
    victim_rows = _registered_rows(tmp_path, "gen-victim")
    assert all(r["generation_id"] == "gen-victim" for r in victim_rows)


def test_two_workers_racing_to_register_the_identical_hypothesis_produce_exactly_one_trial(tmp_path):
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    policy = load_policy()
    outcomes: list[str] = []

    def _try_register() -> None:
        try:
            with services.engine.begin() as c:
                register(
                    c,
                    generation_id="gen-race",
                    hypothesis={"variant": "race"},
                    finding_ids=[],
                    dataset_snapshot_id=snapshot_id,
                    champion_config_hash="champion-race",
                    challenger_config_hash="challenger-race",
                    policy_hash=policy.hash,
                    source_revision="",
                    window_start=str(as_of),
                    window_end=str(as_of),
                    lineage_key="race",
                    seed=0,
                    gates_hash=gates_hash(GATES),
                )
            outcomes.append("registered")
        except DuplicateHypothesis:
            outcomes.append("duplicate")

    threads = [Thread(target=_try_register) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)

    assert outcomes.count("registered") == 1, outcomes
    assert outcomes.count("duplicate") == 5, outcomes
    with services.engine.connect() as c:
        rows = list(
            c.execute(
                select(t.experiment_events)
                .where(t.experiment_events.c.generation_id == "gen-race")
                .where(t.experiment_events.c.event == "registered")
            ).mappings()
        )
    assert len(rows) == 1


def test_duplicate_evaluate_generation_calls_do_not_double_a_verdict_or_its_holdout_row(tmp_path):
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    champion = StrategyConfig()
    policy = load_policy()
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-dup-eval",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=260,
        window_sessions=60,
        lineage_key="dup-eval",
        actor=HUMAN,
        seed=12,
        gates=GATES,
    )
    assert report.registered

    first = evaluate_generation(
        services, "gen-dup-eval", GATES, champion=champion, policy=policy, actor=HUMAN
    )
    # A retried worker, or a second caller that didn't know the first had already finished.
    second = evaluate_generation(
        services, "gen-dup-eval", GATES, champion=champion, policy=policy, actor=HUMAN
    )
    assert first == second

    with services.engine.connect() as c:
        verdict_events = list(
            c.execute(
                select(t.experiment_events.c.trial_id, t.experiment_events.c.event)
                .where(t.experiment_events.c.generation_id == "gen-dup-eval")
                .where(t.experiment_events.c.event.in_(("passed", "rejected", "inconclusive")))
            )
        )
        holdout_rows = list(
            c.execute(select(t.holdout_windows).where(t.holdout_windows.c.generation_id == "gen-dup-eval"))
        )
    trial_ids = [trial_id for trial_id, _ in verdict_events]
    assert len(trial_ids) == len(set(trial_ids)) == len(report.registered)
    assert len(holdout_rows) == len(report.registered)


def test_two_threads_racing_to_evaluate_the_same_generation_return_the_one_persisted_result(tmp_path):
    """M5 Section 1 hardening, finding 3 ("parallel evaluators return the one persisted result"):
    unlike the sequential duplicate-call tests above (which never actually race -- the first call
    always finishes before the second starts), this drives two real threads into
    `evaluate_generation` for the *same* generation at the *same* time. `uq_experiment_terminal_verdict`
    (migration 0006) means at most one of them can win the `record_verdict` write for a given trial;
    the loser must hit `Conflict`, which `evaluate_generation` now catches and resolves by reading
    back the winner's own persisted verdict -- never letting the exception escape and never writing
    a second verdict event for the same trial."""
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    champion = StrategyConfig()
    policy = load_policy()
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-race-eval",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=260,
        window_sessions=60,
        lineage_key="race-eval",
        actor=HUMAN,
        seed=14,
        gates=GATES,
    )
    assert report.registered

    outcomes: list[list[dict] | None] = [None, None]
    errors: list[BaseException] = []

    def _evaluate(slot: int) -> None:
        try:
            outcomes[slot] = evaluate_generation(
                services, "gen-race-eval", GATES, champion=champion, policy=policy, actor=HUMAN
            )
        except BaseException as exc:  # noqa: BLE001 - captured for the assertion below, not swallowed
            errors.append(exc)

    threads = [Thread(target=_evaluate, args=(0,)), Thread(target=_evaluate, args=(1,))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=60)

    assert errors == [], errors
    assert outcomes[0] is not None and outcomes[1] is not None
    assert outcomes[0] == outcomes[1]

    with services.engine.connect() as c:
        verdict_events = list(
            c.execute(
                select(t.experiment_events.c.trial_id, t.experiment_events.c.event)
                .where(t.experiment_events.c.generation_id == "gen-race-eval")
                .where(t.experiment_events.c.event.in_(("passed", "rejected", "inconclusive")))
            )
        )
        holdout_rows = list(
            c.execute(select(t.holdout_windows).where(t.holdout_windows.c.generation_id == "gen-race-eval"))
        )
    trial_ids = [trial_id for trial_id, _ in verdict_events]
    assert len(trial_ids) == len(set(trial_ids)) == len(report.registered)
    assert len(holdout_rows) == len(report.registered)


def test_two_different_generations_racing_over_the_same_window_at_most_one_claims_it(tmp_path):
    """M5 Section 1 hardening, finding 3 ("atomic evaluation"): distinct from both races above,
    which stay inside *one* generation -- here two genuinely *different* generations ("gen-left"
    and "gen-right"), registered against the identical champion, lineage and evaluation window,
    have their own `evaluate_generation` calls launched in real, concurrent threads. Before this
    fix, `window_reused` was checked in its own, separate transaction, ahead of the verdict/holdout
    insert; two generations racing like this could each see "not yet reused" and each commit a
    verdict/holdout claim for the same overlapping window. `record_verdict`'s write-lock bump now
    serialises every such call globally, so whichever generation's first trial actually commits
    first becomes the sole owner of this (lineage, window) pair for every trial it has -- a
    generation never conflicts with its *own* trials (`window_reused` excludes `exclude_generation`)
    -- while every trial of the *other* generation, whatever order they run in among themselves,
    finds the window already claimed and is downgraded to "inconclusive" with "window_reused". The
    two generations' outcomes must therefore split cleanly: one has no trial carrying
    "window_reused", the other has nothing but.

    This exercises the real, full `run_generation`/`evaluate_generation` pipeline end to end, which
    is valuable as a realistic integration check, but the two threads' own CPU-heavy backtest work
    serialises enough under the GIL that it does not reliably *discriminate* pre-fix from post-fix
    behaviour on every run (confirmed empirically: it can still pass against a deliberately-reverted
    pre-fix `record_verdict`). The authoritative, deterministic proof of this finding is
    `test_two_different_generations_racing_record_verdict_over_the_same_window_split_cleanly` in
    tests/unit/test_experiments.py, which races `record_verdict` directly with no backtest pipeline
    in between and fails 100% of the time pre-fix. Keep this test anyway: it is still the only one
    that races the real production call path end to end."""
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    champion = StrategyConfig()
    policy = load_policy()
    reports = {
        label: run_generation(
            services,
            paper_run_id=run_id,
            as_of=as_of,
            generation_id=f"gen-{label}",
            champion=champion,
            policy=policy,
            dataset_snapshot_id=snapshot_id,
            start_index=260,
            window_sessions=60,
            lineage_key="shared-window",  # identical lineage AND window for both generations
            actor=HUMAN,
            seed=15,
            gates=GATES,
        )
        for label in ("left", "right")
    }
    assert reports["left"].registered and reports["right"].registered

    outcomes: dict[str, list[dict] | None] = {"left": None, "right": None}
    errors: list[BaseException] = []

    def _evaluate(label: str) -> None:
        try:
            outcomes[label] = evaluate_generation(
                services, f"gen-{label}", GATES, champion=champion, policy=policy, actor=HUMAN
            )
        except BaseException as exc:  # noqa: BLE001 - captured for the assertion below, not swallowed
            errors.append(exc)

    threads = [Thread(target=_evaluate, args=(label,)) for label in ("left", "right")]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=60)

    assert errors == [], errors
    assert outcomes["left"] is not None and outcomes["right"] is not None
    reused = {
        label: ["window_reused" in r["failed_gates"] for r in outcomes[label]]
        for label in ("left", "right")
    }
    # Every trial within a generation agrees -- the split is between generations, not within one.
    assert len(set(reused["left"])) == 1 and len(set(reused["right"])) == 1
    # Exactly one of the two generations is the window's owner; the other is entirely locked out.
    assert {reused["left"][0], reused["right"][0]} == {True, False}

    # Every trial still gets its own holdout row (even the loser's, recording that it was
    # downgraded) -- what the race must prevent is the loser's trials reading as genuinely
    # evaluated against this window, not the row from existing at all.
    loser = "right" if not reused["left"][0] else "left"
    with services.engine.connect() as c:
        loser_rows = list(
            c.execute(
                select(t.holdout_windows.c.outcome).where(
                    t.holdout_windows.c.generation_id == f"gen-{loser}"
                )
            )
        )
    assert loser_rows and all(outcome == "inconclusive" for (outcome,) in loser_rows)


@pytest.mark.parametrize("n_calls", [3])
def test_evaluate_generation_is_idempotent_under_repeated_calls(tmp_path, n_calls):
    """Same as the pair above but exercised across more than two repeats, to rule out an
    off-by-one in the "already judged" check rather than just the no-duplication case."""
    services, run_id, snapshot_id, as_of = _fixture(tmp_path)
    champion = StrategyConfig()
    policy = load_policy()
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-dup-eval-n",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=260,
        window_sessions=60,
        lineage_key="dup-eval-n",
        actor=HUMAN,
        seed=13,
        gates=GATES,
    )
    runs = [
        evaluate_generation(services, "gen-dup-eval-n", GATES, champion=champion, policy=policy, actor=HUMAN)
        for _ in range(n_calls)
    ]
    assert all(r == runs[0] for r in runs[1:])
    with services.engine.connect() as c:
        holdout_rows = list(
            c.execute(select(t.holdout_windows).where(t.holdout_windows.c.generation_id == "gen-dup-eval-n"))
        )
    assert len(holdout_rows) == len(report.registered)
