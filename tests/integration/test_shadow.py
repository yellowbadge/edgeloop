"""M5 Section 2: the shadow engine, exercised end to end against the real pipeline.

M5-02 corrective pass (EL-046): the previous version of this file registered a second trial and
recorded its verdict directly via `experiments.record_verdict(..., "passed", ...)`, bypassing the
Holm multiplicity step, and shadowed *that* trial. The strengthened `check_eligibility` this
corrective pass adds (point 1: never trust a stored verdict at face value) correctly refuses that
trial -- any manually-inserted or legacy "passed" verdict now fails an independent re-derivation
against the trial's own reproduced metrics. That refusal is exactly the fix working; the old
fixture design is retired, not patched around.

`_c_mechanism_fixture` instead builds a deterministic, explicitly *planted* synthetic regime (point
2: no random-seed search) where a bounded challenger (`max_names=1`) has a strong, persistent
single-instrument advantage over its champion (`max_names=10`, all ten planted names), frozen
before the real register -> backtest -> evaluate_generation lifecycle ever runs. Documented and
pinned in docs/C_SHADOW_CALIBRATION.md: it clears the Holm-adjusted single-trial significance bar
(`raw_p_value <= alpha / MAX_TRIALS_PER_GENERATION`) but not the gates' separate materiality floor
(`min_point_estimate_pct`), so the real pipeline's own verdict is `INCONCLUSIVE`, never `PASSED` --
a *mechanism test*, never alpha evidence, exactly as instructed: "if it fails, report why."

Because no trial here (or found anywhere in the bounded search docs/C_SHADOW_CALIBRATION.md
records) ever reaches a genuine `PASSED` verdict, `_start_bypassing_eligibility` exercises the
shadow engine's own mechanics -- isolation, advance/target persistence, idempotency, concurrency,
crash recovery, verification -- by mirroring `shadow.start()`'s internal creation steps directly
(the module's own private helpers, the real `PaperService.create_run`, a real content-addressed
`shadow_run_id`), skipping only the `check_eligibility` call itself. This is explicitly test-only,
clearly named, and justified by the reported blocker above -- never a raw-SQL shortcut around the
real lifecycle. `test_an_inconclusive_trial_is_refused` and
`test_a_manually_inserted_pass_is_refused` separately prove the real public entry point
(`shadow.start`/`check_eligibility`) still refuses both the mechanism trial's own real verdict and
a manually-inserted one.
"""

from __future__ import annotations

import math
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime, time, timedelta
from datetime import date as date_cls
from pathlib import Path
from threading import Thread

import pytest
from sqlalchemy import insert, select

from trader import experiments, researcher, shadow
from trader.data.providers import Capabilities
from trader.data.rights import SYNTHETIC
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import Bar, DataKind, Dataset, Instrument, MembershipEvent
from trader.orchestration import backtest
from trader.orchestration.learning_loop import evaluate_generation
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, source_revision
from trader.paper import store
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

HUMAN = "human:test"
GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")
POLICY_PATH = Path("configs/risk/synthetic-test-v2.yaml")
REPO_ROOT = Path(__file__).resolve().parents[2]

AVAILABLE = time(10, 30, tzinfo=UTC)
N_SESSIONS = 900  # enough room for the pinned mechanism window plus a second, non-overlapping one
WARMUP = 300  # sessions before the evaluation window: builds the 252-session trend/vol history
WINDOW_SESSIONS = 254
STRONG_N, WEAK_N = 1, 9
PRE_DRIFT = 0.0006  # applied to every planted instrument for its whole history
STRONG_KICK = 0.008  # additional per-session drift for the strong instrument once the window starts
WEAK_KICK = -0.0009  # additional per-session drift for the weak cohort once the window starts
# Frozen after a bounded search (docs/C_SHADOW_CALIBRATION.md): staggering the weak cohort's own
# kick start reversed the sign of the whole effect, so every weak name kicks at the same offset.

# M5-02 corrective pass, outstanding item 3: a second, independently-designed positive-control
# fixture (docs/C_SHADOW_CALIBRATION.md), frozen before this one real register -> backtest ->
# evaluate_generation run. Unlike C-MECHANISM above (where the "weak" cohort's own negative drift
# eventually pushes its own trend_100 negative, dropping it out of the champion's held book partway
# through the window -- the exact decay C-MECHANISM's own docstring warns about), every planted
# name here keeps a non-negative drift for its entire history: the "weak" cohort simply continues
# its own pre-window baseline drift unchanged, forever, so it never fails the trend_100 filter.
# champion = StrategyConfig(target_weight=0.08, max_names=3) holds only the top-3 momentum names
# (the 3 "strong" ones, once the window's kick separates them); challenger = the same champion but
# max_names=10 (holds those same 3 strong names *and* all 7 "weak" ones too) -- a strategy that
# simply deploys more total capital into a universe where every name has a positive expected
# return, never relying on any instrument's trend turning negative.
POS_STRONG_N, POS_WEAK_N = 3, 7
POS_BASE_DRIFT = 0.0003  # applied forever, to every planted name, both before and during the window
POS_STRONG_KICK = 0.004  # ADDITIONAL drift, only for the strong cohort, only from WARMUP onward
POS_CHAMPION_MAX_NAMES = 3
POS_CHALLENGER_MAX_NAMES = 10


def _sessions(start: date_cls, count: int) -> tuple[date_cls, ...]:
    out: list[date_cls] = []
    day = start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return tuple(out)


def _build_planted_dataset() -> Dataset:
    """A deterministic, explicitly planted regime, frozen before any register/backtest/evaluate
    call: one "strong" instrument with a strong positive kick and nine "weak" instruments with a
    persistent negative kick, both starting at the same offset into the window. Every instrument
    gets its own distinct sector -- `configs/risk/synthetic-test-v2.yaml`'s `max_sector_pct=25`
    would otherwise cap the champion's ten-name book down to the challenger's one-name exposure,
    erasing the planted edge through a risk-gate artifact rather than a genuine strategy
    difference."""
    sessions = _sessions(date_cls(2024, 1, 1), N_SESSIONS)

    def at(i: int) -> datetime:
        return datetime.combine(sessions[i], AVAILABLE)

    ids = [f"PLANT{i:02d}" for i in range(STRONG_N + WEAK_N)]
    strong_ids = set(ids[:STRONG_N])
    instruments = tuple(
        Instrument(id=iid, symbol=iid, sector=f"SECTOR{n}", active_from=sessions[0], active_to=None)
        for n, iid in enumerate(ids)
    )
    membership = tuple(
        MembershipEvent(instrument_id=iid, change="add", effective_date=sessions[0], available_at=at(0))
        for iid in ids
    )
    bars: list[Bar] = []
    for iid in ids:
        price = 50_000  # paise, Rs 500
        for i, session in enumerate(sessions):
            drift = PRE_DRIFT
            if i >= WARMUP:
                drift += STRONG_KICK if iid in strong_ids else WEAK_KICK
            price = max(1_000, round(price * (1 + drift)))
            bars.append(
                Bar(
                    instrument_id=iid, session=session, available_at=at(i),
                    open=price, high=round(price * 1.001), low=round(price * 0.999),
                    close=price, volume=600_000, halted=False,
                )
            )  # fmt: skip
    return Dataset(
        kind=DataKind.SYNTHETIC, provider_id="synthetic-planted", sessions=sessions,
        instruments=instruments, bars=tuple(bars), actions=(), membership=membership,
    )  # fmt: skip


class _PlantedProvider:
    id = "synthetic-planted"
    capabilities = Capabilities(False, False, True, True)

    def load(self):
        return _build_planted_dataset(), SYNTHETIC, {"generator": "c-mechanism-planted", "seed": 0}


def _record(services: Services, paper: PaperService, *, generation_id: str, lineage_key: str,
            champion: StrategyConfig, challenger: StrategyConfig, snapshot_id: str,
            policy, gates, start_index: int, sessions: int,
            hypothesis: researcher.Hypothesis | None = None) -> tuple[str, backtest.WindowResult]:
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    challenger_hash = sha256(canonical(challenger.model_dump()).encode())
    _, data, _ = services.load(snapshot_id)
    window_start = str(data.sessions[start_index])
    window_end = str(data.sessions[start_index + sessions - 1])
    # `evaluate_generation`'s integrity check re-derives the challenger from the hypothesis
    # actually stored here (`hypothesis.candidate(champion)`) and compares its hash to
    # `challenger_hash` above -- the stored hypothesis's field/old_value/new_value must be the
    # real one that separates this trial's champion and challenger, or that re-derivation
    # mismatches and the trial is refused on `reproduction`, regardless of the real strategy
    # difference. The max_names-based default below is only correct for fixtures that actually
    # differ by max_names (C-MECHANISM, C-POSITIVE-CONTROL); callers that differ by another
    # allowed field (e.g. C-SELECTION's `max_vol`) must pass their own `hypothesis`.
    if hypothesis is None:
        hypothesis = researcher.Hypothesis(
            weakness="c-mechanism: a planted regime where only the top-momentum name persists",
            evidence=(), field="max_names", old_value=champion.max_names, new_value=challenger.max_names,
            expected_improvement="docs/C_SHADOW_CALIBRATION.md (mechanism test, not alpha evidence)",
            risks="none beyond the step itself", experiment_criteria="mechanism-fixture",
        )  # fmt: skip
    with services.engine.begin() as c:
        trial_id = experiments.register(
            c, generation_id=generation_id, hypothesis=asdict(hypothesis), finding_ids=[],
            dataset_snapshot_id=snapshot_id, champion_config_hash=champion_hash,
            challenger_config_hash=challenger_hash, policy_hash=policy.hash,
            source_revision=source_revision(), window_start=window_start, window_end=window_end,
            lineage_key=lineage_key, seed=0, gates_hash=gates_hash(gates),
        )  # fmt: skip
    result = backtest.run_window(
        paper, snapshot_id, HUMAN, champion=champion, challenger=challenger, policy=policy,
        start_index=start_index, sessions=sessions,
    )  # fmt: skip
    metrics = {
        "champion_base": asdict(result.champion_base), "challenger_base": asdict(result.challenger_base),
        "champion_stress": asdict(result.champion_stress),
        "challenger_stress": asdict(result.challenger_stress),
        "risk_violations": result.risk_violations, "matured_decisions": result.matured_decisions,
        "oos_years": sessions / 248, "seed": 0, "data_kind": str(DataKind.SYNTHETIC),
        "champion_run_id": result.champion_run_id, "challenger_run_id": result.challenger_run_id,
        "champion_stress_run_id": result.champion_stress_run_id,
        "challenger_stress_run_id": result.challenger_stress_run_id,
    }  # fmt: skip
    with services.engine.begin() as c:
        experiments.record_running(c, trial_id, generation_id, metrics)
    return trial_id, result


def _c_mechanism_fixture(tmp_path: Path):
    """Builds the frozen C-MECHANISM fixture (point 2), pins the real pipeline's own verdict as a
    documented finding, and returns everything downstream tests need. See the module docstring."""
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(_PlantedProvider())
    paper = PaperService(services)
    champion = StrategyConfig()  # max_names=10 -> holds every planted name
    policy = load_policy(POLICY_PATH)
    gates = load_gates(GATES_PATH)
    hypothesis = researcher.Hypothesis(
        weakness="c-mechanism: a planted regime where only the top-momentum name persists",
        evidence=(), field="max_names", old_value=champion.max_names, new_value=STRONG_N,
        expected_improvement="docs/C_SHADOW_CALIBRATION.md (mechanism test, not alpha evidence)",
        risks="none beyond the step itself", experiment_criteria="mechanism-fixture",
    )  # fmt: skip
    challenger = hypothesis.candidate(champion)
    generation_id = "gen-c-mechanism"
    trial_id, result = _record(
        services, paper, generation_id=generation_id, lineage_key="c-mechanism",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id,
        policy=policy, gates=gates, start_index=WARMUP, sessions=WINDOW_SESSIONS,
    )  # fmt: skip

    # Pin the real pipeline's own verdict: a bounded, deterministic planted regime, run for real,
    # clears the Holm-adjusted single-trial significance bar but not the gates' separate
    # materiality floor -- statistically real, not yet economically material. A mechanism test,
    # not alpha evidence, exactly as the founder's own instruction asked to be reported.
    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == trial_id)
    assert real["verdict"] == "INCONCLUSIVE", real
    assert real["failed_gates"] == ["min_point_estimate_pct"], real
    assert real["raw_p_value"] <= real["adjusted_alpha"], (
        "the planted regime should clear the single-trial Holm floor even though it fails "
        "materiality -- otherwise this isn't demonstrating the intended tension"
    )
    return services, trial_id, champion, policy, gates, snapshot_id, challenger


def _build_positive_control_dataset() -> Dataset:
    """M5-02 corrective pass, outstanding item 3: see the module-level comment above
    `POS_STRONG_N` for the design. Every instrument gets its own distinct sector, for the same
    reason `_build_planted_dataset` above does."""
    sessions = _sessions(date_cls(2024, 1, 1), N_SESSIONS)

    def at(i: int) -> datetime:
        return datetime.combine(sessions[i], AVAILABLE)

    ids = [f"POS{i:02d}" for i in range(POS_STRONG_N + POS_WEAK_N)]
    strong_ids = set(ids[:POS_STRONG_N])
    instruments = tuple(
        Instrument(id=iid, symbol=iid, sector=f"SECTOR{n}", active_from=sessions[0], active_to=None)
        for n, iid in enumerate(ids)
    )
    membership = tuple(
        MembershipEvent(instrument_id=iid, change="add", effective_date=sessions[0], available_at=at(0))
        for iid in ids
    )
    bars: list[Bar] = []
    for iid in ids:
        price = 50_000  # paise, Rs 500
        for i, session in enumerate(sessions):
            drift = POS_BASE_DRIFT + (POS_STRONG_KICK if (i >= WARMUP and iid in strong_ids) else 0.0)
            price = max(1_000, round(price * (1 + drift)))
            bars.append(
                Bar(
                    instrument_id=iid, session=session, available_at=at(i),
                    open=price, high=round(price * 1.001), low=round(price * 0.999),
                    close=price, volume=600_000, halted=False,
                )
            )  # fmt: skip
    return Dataset(
        kind=DataKind.SYNTHETIC, provider_id="synthetic-positive-control", sessions=sessions,
        instruments=instruments, bars=tuple(bars), actions=(), membership=membership,
    )  # fmt: skip


class _PositiveControlProvider:
    id = "synthetic-positive-control"
    capabilities = Capabilities(False, False, True, True)

    def load(self):
        return _build_positive_control_dataset(), SYNTHETIC, {"generator": "c-positive-control", "seed": 0}


def _c_positive_control_fixture(tmp_path: Path):
    """Builds the frozen, pre-specified positive-control fixture (point 3), runs the real register
    -> backtest -> evaluate_generation lifecycle exactly once, and pins the real pipeline's own
    verdict as a documented finding. Measured once via a scratch script before being ported here
    (docs/C_SHADOW_CALIBRATION.md); no parameter sweep, no threshold change. The real result:
    statistically significant and clears the single-trial Holm floor by a wide margin
    (raw_p_value ~1e-4), but REJECTED outright on the guardrails gate's `max_turnover_ratio` (the
    wider, 10-name challenger book turns over its own NAV roughly 2.3x faster per year than the
    3-name champion book does, against the configured 1.0x cap) -- a different bottleneck than
    C-MECHANISM's materiality tension, and reported as such rather than tuned away."""
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(_PositiveControlProvider())
    paper = PaperService(services)
    champion = StrategyConfig(target_weight=0.08, max_names=POS_CHAMPION_MAX_NAMES)
    policy = load_policy(POLICY_PATH)
    gates = load_gates(GATES_PATH)
    hypothesis = researcher.Hypothesis(
        weakness="c-positive-control: a persistent, bounded advantage from deploying more "
        "capital into a universe where every planted name has non-negative expected return",
        evidence=(), field="max_names", old_value=champion.max_names, new_value=POS_CHALLENGER_MAX_NAMES,
        expected_improvement="docs/C_SHADOW_CALIBRATION.md (positive control, item 3)",
        risks="none beyond the step itself", experiment_criteria="positive-control-fixture",
    )  # fmt: skip
    challenger = hypothesis.candidate(champion)
    generation_id = "gen-c-positive-control"
    trial_id, result = _record(
        services, paper, generation_id=generation_id, lineage_key="c-positive-control",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id,
        policy=policy, gates=gates, start_index=WARMUP, sessions=WINDOW_SESSIONS,
    )  # fmt: skip

    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == trial_id)
    assert real["verdict"] == "REJECTED", real
    assert real["failed_gates"] == ["max_turnover_ratio"], real
    assert real["raw_p_value"] <= real["adjusted_alpha"], (
        "the planted regime should clear the single-trial Holm floor by a wide margin here -- "
        "the point of this fixture is that the bottleneck is the turnover guardrail, not weak "
        "statistical significance"
    )
    return services, trial_id, champion, policy, gates, snapshot_id, challenger


# Founder follow-up on outstanding item 3 (2026-12-28): C-POSITIVE-CONTROL above is now documented
# as a *turnover-rejection* control (docs/C_SHADOW_CALIBRATION.md) -- its planted edge came from
# deploying MORE total capital (a wider, 10-name book vs. a 3-name book), which is exactly the
# capital-deployment effect the founder asked this third fixture to avoid repeating. C-SELECTION
# instead holds the SAME number of names, at the SAME 8% target weight, in both champion and
# challenger -- so both books deploy identical total capital, by construction, never by luck --
# and separates them by exactly one field: `max_vol`, the strategy's own volatility-eligibility
# filter, one of `researcher.ALLOWED_FIELDS` (never `max_names` or `target_weight`, which both
# change exposure directly). Ten planted names: `SEL_SAFE_N` "safe" names with zero daily
# volatility (so they pass any `max_vol`) and a flat, modest momentum; `SEL_WINNER_N` "winner"
# names with a deterministic, persistent momentum kick (never reversed) plus a deterministic,
# bounded oscillation that lands their own `vol_60` inside the narrow band (0.20, 0.25] -- above
# champion's `max_vol=0.20` (excluded) but at or under challenger's `max_vol=0.25` (included).
# champion = StrategyConfig(target_weight=0.08, max_names=SEL_SAFE_N, max_vol=0.20) holds exactly
# its 7 eligible safe names; challenger is the identical config with only `max_vol` raised to
# 0.25, so its eligible pool is all 10 names, and because the winners' momentum strictly
# dominates every safe name on every evaluated day (verified numerically before this file was
# written -- no rank flips anywhere in the window), its own top-`max_names` selection is the 3
# winners plus the 4 strongest safe names: still exactly 7 positions, the same count and the
# same per-name weight as champion. The only thing that differs between the two books is WHICH
# names they hold, never how many or how much capital -- a genuine stock-selection advantage,
# isolated from the capital-deployment effect C-POSITIVE-CONTROL exercised.
SEL_SAFE_N, SEL_WINNER_N = 7, 3
SEL_BASE_DRIFT = 0.0003  # applied forever, to every planted name
SEL_WINNER_KICK = 0.004  # ADDITIONAL drift, winners only, from SEL_KICK_START onward, never reversed
SEL_OSC_PERIOD = 11  # sessions; 121 (the mom_126_5 lag) is an exact multiple of 11, so the
# oscillation's own contribution to any 121-session price ratio cancels out -- momentum ranking
# tracks the planted drift/kick alone, never the oscillation's phase.
SEL_OSC_AMPLITUDE = 0.02005  # winners' daily-return oscillation amplitude: tuned by a scratch
# script against this exact bar-construction rounding (docs/C_SHADOW_CALIBRATION.md), not swept
# against the real pipeline, so the winners' realized vol_60 lands inside (0.20, 0.25] on every
# evaluated day.
SEL_OSC_START = WARMUP - 130  # oscillation starts well before the window: >=126 sessions so the
# mom_126_5 lookback is always fully inside the oscillating region, and >=60 so vol_60 is fully
# "warmed up" before the first evaluated day.
SEL_KICK_START = WARMUP - 10  # the persistent momentum kick starts 10 sessions before the window
# too, so the winners' momentum edge is already in place -- not still ramping up -- on the very
# first evaluated day.
SEL_CHAMPION_MAX_VOL, SEL_CHALLENGER_MAX_VOL = 0.20, 0.25


def _build_selection_dataset() -> Dataset:
    """See the module-level comment above `SEL_SAFE_N` for the design. Every instrument gets its
    own distinct sector, for the same reason `_build_planted_dataset` above does."""
    sessions = _sessions(date_cls(2024, 1, 1), N_SESSIONS)

    def at(i: int) -> datetime:
        return datetime.combine(sessions[i], AVAILABLE)

    ids = [f"SEL{i:02d}" for i in range(SEL_WINNER_N + SEL_SAFE_N)]
    winner_ids = set(ids[:SEL_WINNER_N])
    instruments = tuple(
        Instrument(id=iid, symbol=iid, sector=f"SECTOR{n}", active_from=sessions[0], active_to=None)
        for n, iid in enumerate(ids)
    )
    membership = tuple(
        MembershipEvent(instrument_id=iid, change="add", effective_date=sessions[0], available_at=at(0))
        for iid in ids
    )
    bars: list[Bar] = []
    for iid in ids:
        price = 50_000  # paise, Rs 500
        is_winner = iid in winner_ids
        for i, session in enumerate(sessions):
            drift = SEL_BASE_DRIFT
            if is_winner and i >= SEL_OSC_START:
                phase = (i - SEL_OSC_START) % SEL_OSC_PERIOD
                drift += SEL_OSC_AMPLITUDE * math.sin(2 * math.pi * phase / SEL_OSC_PERIOD)
                if i >= SEL_KICK_START:
                    drift += SEL_WINNER_KICK
            price = max(1_000, round(price * (1 + drift)))
            bars.append(
                Bar(
                    instrument_id=iid, session=session, available_at=at(i),
                    open=price, high=round(price * 1.001), low=round(price * 0.999),
                    close=price, volume=600_000, halted=False,
                )
            )  # fmt: skip
    return Dataset(
        kind=DataKind.SYNTHETIC, provider_id="synthetic-selection", sessions=sessions,
        instruments=instruments, bars=tuple(bars), actions=(), membership=membership,
    )  # fmt: skip


class _SelectionProvider:
    id = "synthetic-selection"
    capabilities = Capabilities(False, False, True, True)

    def load(self):
        return _build_selection_dataset(), SYNTHETIC, {"generator": "c-selection", "seed": 0}


def _c_selection_fixture(tmp_path: Path):
    """Builds the frozen, pre-specified C-SELECTION fixture and runs the real register -> backtest
    -> evaluate_generation lifecycle exactly once. See the module-level comment above `SEL_SAFE_N`
    for the design; its pre-specified hypothesis was that, with invested exposure and position
    count held comparable by construction, a pure stock-selection edge would clear both the
    Holm-adjusted significance floor and the gates' materiality and guardrail checks.

    The real, measured result (run once, never swept against the real pipeline -- see
    docs/C_SHADOW_CALIBRATION.md): REJECTED, on BOTH `max_drawdown_worsening_pp` and
    `max_turnover_ratio`, and the raw p-value does not even clear the single-trial Holm floor
    here (0.0033 vs an adjusted alpha of 0.0025) -- weaker, not stronger, than C-POSITIVE-
    CONTROL's own overwhelming significance. Equalizing the *number* of positions and the
    per-name weight did not equalize risk: the challenger's book still swaps in three
    persistently higher-volatility names for three of the champion's zero-volatility ones, and
    that alone -- not any added capital -- is enough to raise both realized drawdown and
    turnover above their guardrails. A different, and arguably more informative, bottleneck than
    either C-MECHANISM's materiality tension or C-POSITIVE-CONTROL's turnover-from-more-capital
    story: here the volatility *character* of the selected names, not how many of them or how
    much is spent on them, is what the real pipeline actually rejects on. Reported as such,
    per instruction, rather than tuned away."""
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(_SelectionProvider())
    paper = PaperService(services)
    champion = StrategyConfig(
        target_weight=0.08, max_names=SEL_SAFE_N, max_vol=SEL_CHAMPION_MAX_VOL
    )
    policy = load_policy(POLICY_PATH)
    gates = load_gates(GATES_PATH)
    hypothesis = researcher.Hypothesis(
        weakness="c-selection: champion's own max_vol filter excludes a persistently "
        "higher-momentum cohort that stays within a wider, still-bounded volatility filter",
        evidence=(), field="max_vol", old_value=champion.max_vol, new_value=SEL_CHALLENGER_MAX_VOL,
        expected_improvement="docs/C_SHADOW_CALIBRATION.md (C-SELECTION fixture)",
        risks="none beyond the step itself", experiment_criteria="selection-fixture",
    )  # fmt: skip
    challenger = hypothesis.candidate(champion)
    generation_id = "gen-c-selection"
    trial_id, result = _record(
        services, paper, generation_id=generation_id, lineage_key="c-selection",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id,
        policy=policy, gates=gates, start_index=WARMUP, sessions=WINDOW_SESSIONS,
        hypothesis=hypothesis,
    )  # fmt: skip

    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == trial_id)
    assert real["integrity_reasons"] == [], real  # a real, reproduced trial, not blocked on provenance
    assert real["verdict"] == "REJECTED", real
    assert real["failed_gates"] == ["max_drawdown_worsening_pp", "max_turnover_ratio"], real
    assert real["raw_p_value"] > real["adjusted_alpha"], (
        "this fixture's edge should NOT clear the single-trial Holm floor -- unlike "
        "C-POSITIVE-CONTROL, the point here is that even a genuine, equal-exposure "
        "stock-selection edge can be both weakly significant and risk-rejected at once"
    )
    return services, trial_id, champion, policy, gates, snapshot_id, challenger, real, result


def _isolated(services: Services, snapshot_id: str) -> Services:
    from trader.orchestration import integrity

    return integrity.build_isolated_services(services, snapshot_id)


def _start_bypassing_eligibility(services: Services, trial_id: str, champion: StrategyConfig,
                                  policy, gates, *, actor: str) -> str:
    """Test-only: mirrors `shadow.start()`'s own internal creation steps exactly, skipping only the
    `check_eligibility` call. Justified by the mechanism-test blocker documented in this file's own
    docstring and in docs/C_SHADOW_CALIBRATION.md -- no trial in this bounded synthetic fixture
    ever reaches a genuine PASSED verdict, so the shadow engine's own mechanics (never its
    eligibility gate, which is covered by its own dedicated tests below) need a way to be
    exercised anyway. Uses the module's real private helpers and the real `PaperService.create_run`
    -- never a raw-SQL shortcut."""
    with services.engine.connect() as c:
        registered = shadow._registered(c, trial_id)
    challenger = shadow._rebuild_challenger(registered, champion)
    dataset_snapshot_id = registered["dataset_snapshot_id"]
    _, data, _ = services.load(dataset_snapshot_id)
    window_end_index = data.sessions.index(date_cls.fromisoformat(registered["window_end"]))
    window_start_session = str(data.sessions[window_end_index + 1])
    gates_hash_value = gates_hash(gates)
    shadow_run_id = shadow.compute_shadow_run_id(
        trial_id, registered["champion_config_hash"], registered["challenger_config_hash"],
        policy.hash, gates_hash_value, dataset_snapshot_id, window_start_session,
    )  # fmt: skip
    champion_services, challenger_services = shadow._open_arm_pair(
        services, shadow_run_id, dataset_snapshot_id
    )
    champion_run_id = PaperService(champion_services).create_run(
        dataset_snapshot_id, actor, strategy=champion, policy=policy, start_index=window_end_index + 1
    )
    challenger_run_id = PaperService(challenger_services).create_run(
        dataset_snapshot_id, actor, strategy=challenger, policy=policy, start_index=window_end_index + 1
    )
    from trader.orchestration.services import code_hash

    with store.write(services.engine) as c:
        c.execute(
            insert(t.shadow_events).values(
                shadow_run_id=shadow_run_id, trial_id=trial_id, event="created",
                champion_config_hash=registered["champion_config_hash"],
                challenger_config_hash=registered["challenger_config_hash"],
                champion_run_id=champion_run_id, challenger_run_id=challenger_run_id,
                policy_hash=policy.hash, gates_hash=gates_hash_value,
                dataset_snapshot_id=dataset_snapshot_id, window_start_session=window_start_session,
                code_hash=code_hash(), validation_manifest_hash="test-only-bypassing-eligibility",
                actor=actor, at=shadow._now(),
            )
        )  # fmt: skip
    return shadow_run_id


def test_the_mechanism_fixture_is_frozen_and_pinned(tmp_path):
    """Point 2: the planted regime's own real verdict, as a documented finding -- not a search
    shortfall, a genuine tension between statistical significance and economic materiality."""
    _c_mechanism_fixture(tmp_path)  # all assertions are inside the fixture builder itself


def test_an_inconclusive_trial_is_refused(tmp_path):
    services, trial_id, champion, policy, gates, snapshot_id, _ = _c_mechanism_fixture(tmp_path)
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN)


def test_a_manually_inserted_pass_is_refused(tmp_path):
    """Point 1, the corrective pass's own core regression test: a trial whose evaluation evidence
    was bypassed (any manually-inserted or legacy "passed" event, regardless of how it got there)
    must never become shadow-eligible. Registers a second trial on the same planted dataset (real
    registration, real two-arm backtest -- never a fabricated metrics dict), but records a "passed"
    event directly instead of ever calling `evaluate_generation` -- exactly the old fixture's own
    bypass -- then asserts `check_eligibility`'s independent re-derivation (never trusting the
    stored verdict) refuses it."""
    services, _, champion, policy, gates, snapshot_id, challenger = _c_mechanism_fixture(tmp_path)
    paper = PaperService(services)
    # A different, non-overlapping window from the pinned mechanism trial's own: `register`'s
    # `window_reused` check keys off (lineage_key OR champion_config_hash) AND an overlapping date
    # range, and both trials share the same champion -- an overlapping window would otherwise get
    # downgraded to "inconclusive"/window_reused by `record_verdict`'s own atomic re-check, which
    # would mask the independent-re-derivation refusal this test means to exercise.
    trial_id, result = _record(
        services, paper, generation_id="gen-c-mechanism-bypass", lineage_key="c-mechanism-bypass",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id, policy=policy, gates=gates,
        start_index=WARMUP + WINDOW_SESSIONS + 10, sessions=WINDOW_SESSIONS,
    )  # fmt: skip
    with services.engine.connect() as c:
        metrics_json = shadow._stored_metrics(c, trial_id)
    with services.engine.begin() as c:
        experiments.record_verdict(
            c, trial_id, "gen-c-mechanism-bypass", "passed", failed_gates=[], metrics=metrics_json
        )
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    assert "stored verdict cannot be trusted as genuine" in check.reason
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN)


def test_a_rejected_trial_is_refused(tmp_path):
    services, _, champion, policy, gates, snapshot_id, _ = _c_mechanism_fixture(tmp_path)
    isolated = _isolated(services, snapshot_id)
    paper = PaperService(services)
    hypothesis = researcher.Hypothesis(
        weakness="rejected sibling", evidence=(), field="hold_rank", old_value=champion.hold_rank,
        new_value=1, expected_improvement="none", risks="turnover", experiment_criteria="shadow-fixture",
    )  # fmt: skip
    challenger = hypothesis.candidate(champion)
    rejected_trial_id, _ = _record(
        services, paper, generation_id="gen-c-shadow-rejected", lineage_key="c-shadow-rejected",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id, policy=policy, gates=gates,
        start_index=WARMUP, sessions=WINDOW_SESSIONS,
    )  # fmt: skip
    real_results = evaluate_generation(
        services, "gen-c-shadow-rejected", gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == rejected_trial_id)
    assert real["verdict"] != "PASSED"
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(
            services, isolated, rejected_trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
        )


def test_a_legacy_trial_with_a_different_gates_hash_is_refused(tmp_path):
    services, _, champion, policy, gates, snapshot_id, _ = _c_mechanism_fixture(tmp_path)
    isolated = _isolated(services, snapshot_id)
    legacy_trial_id = "legacy-trial-different-gates-hash"
    with services.engine.begin() as c:
        c.execute(
            t.experiment_events.insert().values(
                trial_id=legacy_trial_id, generation_id="gen-legacy", event="registered",
                hypothesis_json="{}", finding_ids_json="[]", dataset_snapshot_id=snapshot_id,
                champion_config_hash=sha256(canonical(champion.model_dump()).encode()),
                challenger_config_hash="legacy-challenger-hash", policy_hash=policy.hash,
                source_revision=source_revision(), window_start="2020-01-01", window_end="2020-12-31",
                lineage_key="legacy", window_fingerprint="legacy-fingerprint", seed=1,
                gates_hash="not-the-current-evaluation-gates-hash", at="2020-01-01T00:00:00+00:00",
            )
        )  # fmt: skip
        c.execute(
            t.experiment_events.insert().values(
                trial_id=legacy_trial_id, generation_id="gen-legacy", event="passed",
                failed_gates_json="[]", metrics_json="{}", at="2020-01-01T00:00:01+00:00",
            )
        )  # fmt: skip
    with pytest.raises(shadow.ShadowIneligible, match="different evaluation-gates"):
        shadow.start(
            services, isolated, legacy_trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
        )


def test_shadow_runs_never_write_to_the_live_paper_or_ledger_tables(tmp_path):
    services, trial_id, champion, policy, gates, snapshot_id, _ = _c_mechanism_fixture(tmp_path)
    with services.engine.connect() as c:
        live_run_ids_before = {r[0] for r in c.execute(select(t.paper_runs.c.id))}
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    shadow.advance(services, run_id, 10, request_id="req-1", actor=HUMAN)
    run = shadow.read(services, run_id)
    with services.engine.connect() as c:
        live_run_ids_after = {r[0] for r in c.execute(select(t.paper_runs.c.id))}
    assert live_run_ids_after == live_run_ids_before
    assert run.champion_run_id not in live_run_ids_after
    assert run.challenger_run_id not in live_run_ids_after


def test_5_plus_5_equals_exactly_10_sessions(tmp_path):
    """Point 4's own regression test: the old bug passed an *absolute* session count to each arm's
    `PaperService.advance` as if it were *relative*, so two advance calls of 5 could land anywhere
    except 10. With the target-persistence fix, 5 then 5 must land at exactly 10, never 15."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    first = shadow.advance(services, run_id, 5, request_id="first-5", actor=HUMAN)
    second = shadow.advance(services, run_id, 5, request_id="second-5", actor=HUMAN)
    run = shadow.read(services, run_id)
    assert first["sessions_completed"] == 5
    assert second["sessions_completed"] == 5
    assert len(run.steps) == 10
    sessions_seen = [s.session for s in run.steps]
    assert sessions_seen == sorted(set(sessions_seen))


def test_advance_is_idempotent_under_the_same_request_id(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    first = shadow.advance(services, run_id, 5, request_id="same-request", actor=HUMAN)
    second = shadow.advance(services, run_id, 5, request_id="same-request", actor=HUMAN)
    assert second["already_recorded"]
    assert second["sessions_completed"] == first["sessions_completed"]
    run = shadow.read(services, run_id)
    assert len(run.steps) == first["sessions_completed"]  # not doubled


def test_no_advance_after_close(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    shadow.advance(services, run_id, 3, request_id="req-1", actor=HUMAN)
    shadow.close(services, run_id, "test complete", actor=HUMAN)
    run = shadow.read(services, run_id)
    assert run.closed and run.close_reason == "test complete"
    with pytest.raises(shadow.ShadowClosed):
        shadow.advance(services, run_id, 1, request_id="req-2", actor=HUMAN)


def test_one_arm_advancing_ahead_before_a_crash_resumes_at_the_exact_persisted_target(tmp_path):
    """Point 4: simulates a crash after the champion arm alone advanced (before `advance()` ever
    persisted a target or wrote a single `shadow_steps` row), then asserts a fresh `advance()` call
    brings *both* arms to exactly the same target -- the champion only its own remaining distance,
    never the old bug's double-count from treating an absolute target as a relative one."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    with services.engine.connect() as c:
        created = shadow._created(c, run_id)
    dataset_snapshot_id = created["dataset_snapshot_id"]
    champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
    champion_services, challenger_services = shadow._open_arm_pair(services, run_id, dataset_snapshot_id)
    PaperService(champion_services).advance(champion_run_id, 3, HUMAN)  # the "crash" leaves only this done

    shadow.advance(services, run_id, 10, request_id="req-after-crash", actor=HUMAN)

    with champion_services.engine.connect() as c:
        champion_done = len(store.rows(c, t.paper_steps, champion_run_id, "session"))
    with challenger_services.engine.connect() as c:
        challenger_done = len(store.rows(c, t.paper_steps, challenger_run_id, "session"))
    assert champion_done == challenger_done == 10, (
        "both arms must land at exactly the same target session, the champion only its own "
        f"remaining distance (got champion={champion_done}, challenger={challenger_done})"
    )
    run = shadow.read(services, run_id)
    assert len(run.steps) == 10


def test_kill_and_retry_of_the_same_request_id_resumes_the_exact_target(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    first = shadow.advance(services, run_id, 7, request_id="crash-req", actor=HUMAN)
    retry = shadow.advance(services, run_id, 7, request_id="crash-req", actor=HUMAN)
    assert retry["already_recorded"]
    assert retry["sessions_completed"] == first["sessions_completed"]
    run = shadow.read(services, run_id)
    assert len(run.steps) == first["sessions_completed"]


def test_concurrent_start_calls_for_the_same_trial_produce_exactly_one_shadow_run(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    # Eligibility is deliberately bypassed the same way the mechanics tests above do (point 2's
    # blocker means no trial here is ever genuinely PASSED); what this test exercises is `start()`'s
    # own race on the `created` shadow_events insert, not eligibility.
    results: list[str] = []
    errors: list[Exception] = []

    def _call():
        try:
            run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
            results.append(run_id)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [Thread(target=_call) for _ in range(5)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(set(results)) == 1, f"expected one shadow run id, got {set(results)} (errors: {errors})"


def test_simultaneous_advance_requests_do_not_duplicate_or_skip_sessions(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    errors: list[Exception] = []

    def _advance(i: int):
        try:
            shadow.advance(services, run_id, 8, request_id=f"concurrent-{i}", actor=HUMAN)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [Thread(target=_advance, args=(i,)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    run = shadow.read(services, run_id)
    sessions = [s.session for s in run.steps]
    assert len(sessions) == len(set(sessions)), (
        f"duplicate shadow_steps sessions: {sessions} (errors: {errors})"
    )


def test_a_hard_kill_mid_advance_resumes_cleanly_with_no_duplicate_or_skipped_sessions(tmp_path):
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)

    edgeloop_bin = str(Path(sys.executable).parent / "edgeloop")
    args = [
        edgeloop_bin, "--data-dir", str(services.data_dir), "shadow", "advance", run_id, "60",
        "--request-id", "crash-req",
    ]  # fmt: skip
    proc = subprocess.Popen(args, cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import os
    import signal
    import time

    deadline = time.time() + 20
    killed = False
    while time.time() < deadline:
        time.sleep(0.05)
        if len(shadow.read(services, run_id).steps) >= 1:
            os.kill(proc.pid, signal.SIGKILL)
            killed = True
            break
    if not killed:
        os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=10)
    assert killed, (
        "the subprocess never advanced a single session in time to be meaningfully killed mid-advance"
    )

    sessions_before = [s.session for s in shadow.read(services, run_id).steps]
    assert len(sessions_before) == len(set(sessions_before))

    shadow.advance(services, run_id, 60, request_id="crash-req-retry", actor=HUMAN)
    run = shadow.read(services, run_id)
    sessions_after = [s.session for s in run.steps]
    assert sessions_after == sorted(set(sessions_after)), "duplicate or out-of-order sessions after resuming"
    assert set(sessions_before) <= set(sessions_after), (
        "the crash must not have lost already-committed sessions"
    )
    assert len(sessions_after) >= len(sessions_before)


def test_a_planted_halt_in_one_arm_leaves_the_other_unaffected(tmp_path):
    """Point 5: champion and challenger get separate databases, so a risk halt recorded in one
    arm's own database is simply invisible when reading the other's -- never the shared-ratchet
    behaviour `trader.paper.store.risk_state` documents as deliberate for a *single* database."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    shadow.advance(services, run_id, 5, request_id="warmup", actor=HUMAN)
    with services.engine.connect() as c:
        created = shadow._created(c, run_id)
    dataset_snapshot_id, champion_run_id = created["dataset_snapshot_id"], created["champion_run_id"]
    champion_services, challenger_services = shadow._open_arm_pair(services, run_id, dataset_snapshot_id)

    with store.write(champion_services.engine) as c:
        c.execute(
            insert(t.risk_events).values(
                run_id=champion_run_id, session=None, from_state="RUNNING", to_state="HALTED",
                code="PLANTED_HALT", actor=HUMAN, reason="test-planted halt", rebaseline=0, at=shadow._now(),
            )
        )

    with champion_services.engine.connect() as c:
        champion_state, _ = store.risk_state(c)
    with challenger_services.engine.connect() as c:
        challenger_state, _ = store.risk_state(c)
    assert str(champion_state) == "HALTED"
    assert str(challenger_state) != "HALTED", (
        "a halt recorded against the champion's own database must never leak into the "
        "challenger's -- they must be reading from genuinely separate databases"
    )

    shadow.advance(services, run_id, 3, request_id="after-halt", actor=HUMAN)
    run = shadow.read(services, run_id)
    assert any(s.champion_risk_state == "HALTED" for s in run.steps)
    assert all(s.challenger_risk_state != "HALTED" for s in run.steps)


def test_verify_fails_closed_on_a_planted_incorrect_nav(tmp_path):
    """Point 3: `verify()` must catch a tampered `shadow_steps` row -- a NAV that does not match
    what the champion arm's own live database actually holds -- not merely a backtest that fails to
    reproduce."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    shadow.advance(services, run_id, 5, request_id="req-1", actor=HUMAN)
    # `shadow_steps` is append-only, so the tamper is simulated by inserting a *fresh* session that
    # `advance()` never recorded (the unique index only guards against a second row for a session
    # that was already recorded), by hand, with a NAV that cannot match any real arm database.
    with services.engine.connect() as c:
        created = shadow._created(c, run_id)
    with store.write(services.engine) as c:
        c.execute(
            insert(t.shadow_steps).values(
                shadow_run_id=run_id, session="2099-01-01",
                champion_run_id=created["champion_run_id"], challenger_run_id=created["challenger_run_id"],
                champion_nav_paise=1, challenger_nav_paise=1,
                champion_risk_state="RUNNING", challenger_risk_state="RUNNING", at=shadow._now(),
            )
        )
    verification = shadow.verify(services, run_id, champion=champion, policy=policy, actor=HUMAN)
    assert not verification.reproduced
    assert any("no valuation" in r for r in verification.reasons)


def test_verify_fails_closed_on_a_missing_arm(tmp_path):
    """`paper_valuations` is append-only, so a "missing arm" session is simulated the way it can
    actually occur: the champion arm advanced further, on its own, than the challenger arm did
    (never through `shadow.advance()`, which always advances both in lockstep) -- then a
    `shadow_steps` row is inserted by hand claiming a session the challenger arm never reached."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    shadow.advance(services, run_id, 5, request_id="req-1", actor=HUMAN)
    with services.engine.connect() as c:
        created = shadow._created(c, run_id)
    dataset_snapshot_id = created["dataset_snapshot_id"]
    champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
    champion_services, _ = shadow._open_arm_pair(services, run_id, dataset_snapshot_id)
    PaperService(champion_services).advance(champion_run_id, 2, HUMAN)  # champion only, out of lockstep
    with champion_services.engine.connect() as c:
        extra_session = store.rows(c, t.paper_valuations, champion_run_id, "session")[-1]["session"]
    with store.write(services.engine) as c:
        c.execute(
            insert(t.shadow_steps).values(
                shadow_run_id=run_id, session=extra_session,
                champion_run_id=champion_run_id, challenger_run_id=challenger_run_id,
                champion_nav_paise=1, challenger_nav_paise=1,
                champion_risk_state="RUNNING", challenger_risk_state="RUNNING", at=shadow._now(),
            )
        )
    verification = shadow.verify(services, run_id, champion=champion, policy=policy, actor=HUMAN)
    assert not verification.reproduced
    assert any("challenger arm has no valuation" in r for r in verification.reasons)


def test_verify_fails_closed_on_an_empty_summary_with_nonempty_arms(tmp_path):
    """M5-02 corrective pass, outstanding item 1: simulates a crash between `advance()` finishing
    both arms' own `PaperService.advance` calls and that same call's own later, separate write of
    the `shadow_steps`/`step` summary rows -- both arms already hold advanced sessions in their own
    databases, but the outer shadow_steps summary this function reads from is still completely
    empty. `verify()` must fail closed on this shape, never trust an empty summary as "nothing
    advanced yet" without checking the arms themselves."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    with services.engine.connect() as c:
        created = shadow._created(c, run_id)
    dataset_snapshot_id = created["dataset_snapshot_id"]
    champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
    champion_services, challenger_services = shadow._open_arm_pair(services, run_id, dataset_snapshot_id)
    # Both arms advance directly, out of band -- never through `shadow.advance()`, which is exactly
    # what would write the shadow_steps summary. This is the crash being simulated.
    PaperService(champion_services).advance(champion_run_id, 3, HUMAN)
    PaperService(challenger_services).advance(challenger_run_id, 3, HUMAN)
    verification = shadow.verify(services, run_id, champion=champion, policy=policy, actor=HUMAN)
    assert not verification.reproduced
    assert any("no shadow_steps summary has been recorded" in r for r in verification.reasons)


def test_concurrent_advance_calls_with_the_same_request_id_never_overshoot(tmp_path):
    """M5-02 corrective pass, outstanding item 1: demonstrates the per-run lock directly, rather
    than only the request-id idempotency check -- several threads racing `advance()` with the
    *same* `request_id` must all land on exactly the one target this request resolves to, never an
    overshoot from more than one of them computing "current position" before any of them wrote
    anything."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    errors: list[Exception] = []

    def _call():
        try:
            shadow.advance(services, run_id, 10, request_id="same-concurrent", actor=HUMAN)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [Thread(target=_call) for _ in range(5)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors, errors
    run = shadow.read(services, run_id)
    assert len(run.steps) == 10, (
        "5 concurrent calls with the same request id must land at exactly 10 sessions, never an "
        f"overshoot from more than one computing its own 'current position' independently (got "
        f"{len(run.steps)})"
    )


def test_concurrent_advance_calls_with_different_request_ids_never_overshoot(tmp_path):
    """M5-02 corrective pass, outstanding item 1: the companion to the same-id test above --
    several threads racing `advance()` with *different* `request_id`s, each asking for 5 more
    sessions from wherever the run currently is, must together land at exactly their combined
    total, never more. Before the per-run lock, two calls could both read the same "current
    position" before either advanced, then both call `PaperService.advance` with the same
    `remaining`, overshooting past the combined total."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    errors: list[Exception] = []

    def _call(i: int):
        try:
            shadow.advance(services, run_id, 5, request_id=f"distinct-{i}", actor=HUMAN)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [Thread(target=_call, args=(i,)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors, errors
    run = shadow.read(services, run_id)
    assert len(run.steps) == 4 * 5, (
        "4 concurrent calls with different request ids, each asking for 5 more sessions from "
        "wherever the run currently is, must together land at exactly 20 sessions -- never more "
        f"(got {len(run.steps)})"
    )


def test_close_cannot_race_an_in_flight_advance(tmp_path):
    """M5-02 corrective pass, outstanding item 1: a `close()` call and a long-running `advance()`
    call for the same shadow run, started concurrently, must never interleave -- whichever one the
    per-run lock lets through first must run to completion before the other even reads
    `created`/`closed`. The outcome is therefore always one of exactly two all-or-nothing shapes,
    never a partial/torn one: either `advance()` ran to completion first (every requested session
    recorded, then the run closes), or `close()` ran first (the run closes with whatever it had
    before, and the concurrent `advance()` is refused outright with `ShadowClosed`)."""
    services, trial_id, champion, policy, gates, _, _ = _c_mechanism_fixture(tmp_path)
    run_id = _start_bypassing_eligibility(services, trial_id, champion, policy, gates, actor=HUMAN)
    errors: list[Exception] = []

    def _advance():
        try:
            shadow.advance(services, run_id, 60, request_id="race-advance", actor=HUMAN)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    th = Thread(target=_advance)
    th.start()
    shadow.close(services, run_id, "race test", actor=HUMAN)
    th.join(timeout=60)
    run = shadow.read(services, run_id)
    assert run.closed
    if len(run.steps) == 0:
        assert len(errors) == 1 and isinstance(errors[0], shadow.ShadowClosed), errors
    else:
        assert len(run.steps) == 60, (
            f"a torn state: {len(run.steps)} of 60 requested sessions were recorded -- advance() "
            "must either complete in full before close() takes effect, or not run at all"
        )
        assert not errors, errors


def test_a_statistically_significant_but_unsealed_verdict_is_refused(tmp_path):
    """M5-02 corrective pass, outstanding item 2's own core regression test: this trial's
    independently re-derived p-value (~1e-4) clears even the *first* corrective pass's fixed
    single-trial Holm floor by a wide margin -- proving that check alone was not sufficient proof
    of genuine sealed-family provenance. It must still be refused, because its generation was never
    sealed: the verdict was recorded by calling `experiments.record_verdict` directly, never through
    `evaluate_generation` (the only thing that ever calls `experiments.seal`)."""
    services, _, champion, policy, gates, snapshot_id, challenger = _c_positive_control_fixture(tmp_path)
    paper = PaperService(services)
    trial_id2, _ = _record(
        services, paper, generation_id="gen-c-positive-unsealed", lineage_key="c-positive-unsealed",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id, policy=policy, gates=gates,
        start_index=WARMUP + WINDOW_SESSIONS + 10, sessions=WINDOW_SESSIONS,
    )  # fmt: skip
    with services.engine.connect() as c:
        metrics_json = shadow._stored_metrics(c, trial_id2)
    with services.engine.begin() as c:
        experiments.record_verdict(
            c, trial_id2, "gen-c-positive-unsealed", "passed", failed_gates=[], metrics=metrics_json
        )
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id2, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    assert "is not sealed" in check.reason, check.reason
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(
            services, isolated, trial_id2, champion=champion, policy=policy, gates=gates, actor=HUMAN
        )


def test_a_sealed_generation_without_a_holdout_claim_is_refused(tmp_path):
    """M5-02 corrective pass, outstanding item 2: a generation can be sealed directly
    (`experiments.seal`) without ever calling `record_verdict` -- the only place that inserts a
    `holdout_windows` row, atomically with the verdict itself. A "passed" event recorded by any
    other path therefore owns no holdout claim, even though its generation genuinely is sealed."""
    services, _, champion, policy, gates, snapshot_id, challenger = _c_mechanism_fixture(tmp_path)
    paper = PaperService(services)
    generation_id = "gen-c-sealed-no-holdout"
    trial_id2, _ = _record(
        services, paper, generation_id=generation_id, lineage_key="c-sealed-no-holdout",
        champion=champion, challenger=challenger, snapshot_id=snapshot_id, policy=policy, gates=gates,
        start_index=WARMUP + WINDOW_SESSIONS + 10, sessions=WINDOW_SESSIONS,
    )  # fmt: skip
    with services.engine.begin() as c:
        experiments.seal(c, generation_id)
        c.execute(
            t.experiment_events.insert().values(
                trial_id=trial_id2, generation_id=generation_id, event="passed",
                failed_gates_json="[]", metrics_json="{}", at=shadow._now(),
            )
        )  # fmt: skip
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id2, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    assert "owns no holdout_windows row" in check.reason, check.reason


def test_the_positive_control_fixture_is_frozen_and_pinned(tmp_path):
    """Point 3: the positive-control fixture's own real verdict, as a documented finding -- the
    bounded strategy advantage is statistically significant and clears the single-trial Holm floor
    by a wide margin, but is REJECTED outright on the turnover guardrail, a genuinely different
    bottleneck than C-MECHANISM's materiality tension."""
    _c_positive_control_fixture(tmp_path)  # all assertions are inside the fixture builder itself


def test_the_positive_control_trial_is_refused_for_shadowing_without_any_bypass(tmp_path):
    """Point 3's own closing regression: the real public entry point (`shadow.start`), exercised
    against the real pipeline's own real verdict for this trial -- no manually inserted PASS, no
    `_start_bypassing_eligibility` shortcut. Because the real verdict is REJECTED (the turnover
    guardrail), `check_eligibility`'s very first check (a PASSED verdict must exist) refuses it."""
    services, trial_id, champion, policy, gates, snapshot_id, _ = _c_positive_control_fixture(tmp_path)
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    assert "no PASSED verdict" in check.reason, check.reason
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN)


def test_the_selection_fixture_is_frozen_and_pinned(tmp_path):
    """Founder follow-up on outstanding item 3 (2026-12-28): a third fixture's own real verdict,
    as a documented finding. Champion and challenger hold the same number of positions at the
    same target weight (equal invested exposure, by construction), differing only in `max_vol`
    -- a genuine stock-selection change, never a capital-deployment one. The real result is
    REJECTED on both `max_drawdown_worsening_pp` and `max_turnover_ratio`, and does not even
    clear the single-trial Holm floor -- a different, and weaker, bottleneck than either
    C-MECHANISM's materiality tension or C-POSITIVE-CONTROL's turnover-from-more-capital
    story. See docs/C_SHADOW_CALIBRATION.md."""
    _c_selection_fixture(tmp_path)  # all assertions are inside the fixture builder itself


def test_the_selection_trial_is_refused_for_shadowing_without_any_bypass(tmp_path):
    """C-SELECTION's own closing regression: the real public entry point (`shadow.start`),
    exercised against the real pipeline's own real verdict for this trial -- no manually
    inserted PASS, no `_start_bypassing_eligibility` shortcut. Because the real verdict is
    REJECTED, `check_eligibility`'s very first check (a PASSED verdict must exist) refuses it."""
    services, trial_id, champion, policy, gates, snapshot_id, _, _, _ = _c_selection_fixture(tmp_path)
    isolated = _isolated(services, snapshot_id)
    check = shadow.check_eligibility(
        services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN
    )
    assert not check.eligible
    assert "no PASSED verdict" in check.reason, check.reason
    with pytest.raises(shadow.ShadowIneligible):
        shadow.start(services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=HUMAN)
