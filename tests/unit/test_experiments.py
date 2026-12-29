"""M4-04: the experiment (trial) log and the holdout registry. Pure storage, exercised directly
against a real (temporary) database -- no paper run needed."""

import json
from threading import Thread

import pytest

from trader import experiments
from trader.errors import Conflict
from trader.orchestration.services import Services

GEN = "gen-1"


def _register(
    connection,
    generation=GEN,
    challenger_hash="c1",
    lineage="momentum",
    window=("2026-01-01", "2026-06-01"),
    champion_hash="champ1",
    dataset_snapshot_id="snap1",
):
    return experiments.register(
        connection,
        generation_id=generation,
        hypothesis={"field": "target_weight", "new_value": 0.08},
        finding_ids=["f1"],
        dataset_snapshot_id=dataset_snapshot_id,
        champion_config_hash=champion_hash,
        challenger_config_hash=challenger_hash,
        policy_hash="pol1",
        source_revision="rev1",
        window_start=window[0],
        window_end=window[1],
        lineage_key=lineage,
        seed=0,
        gates_hash="gates1",
    )


@pytest.fixture
def services(tmp_path):
    return Services(tmp_path)


def test_a_trial_starts_registered_and_is_visible_in_its_generation(services):
    with services.engine.begin() as c:
        trial_id = _register(c)
    with services.engine.connect() as c:
        row = experiments.status(c, trial_id)
        trials = experiments.list_trials(c, GEN)
    assert row["status"] == "registered"
    assert [t["trial_id"] for t in trials] == [trial_id]


def test_the_generation_budget_is_enforced(services):
    with services.engine.begin() as c:
        for i in range(experiments.MAX_TRIALS_PER_GENERATION):
            _register(c, challenger_hash=f"c{i}")
    with pytest.raises(experiments.GenerationBudgetExceeded), services.engine.begin() as c:
        _register(c, challenger_hash="one-too-many")


def test_the_same_challenger_cannot_be_registered_twice_in_one_generation(services):
    with services.engine.begin() as c:
        _register(c, challenger_hash="dup")
    with pytest.raises(experiments.DuplicateHypothesis), services.engine.begin() as c:
        _register(c, challenger_hash="dup")


def test_the_same_challenger_hash_is_fine_in_a_different_generation(services):
    with services.engine.begin() as c:
        _register(c, generation="gen-1", challenger_hash="shared")
        _register(c, generation="gen-2", challenger_hash="shared")  # must not raise


def test_a_trial_moves_from_running_to_a_terminal_verdict(services):
    with services.engine.begin() as c:
        trial_id = _register(c)
        experiments.record_running(c, trial_id, GEN, {"diffs": [0.1, 0.2]})
    with services.engine.connect() as c:
        assert experiments.status(c, trial_id)["status"] == "running"
    with services.engine.begin() as c:
        experiments.record_verdict(
            c, trial_id, GEN, "inconclusive", failed_gates=["min_oos_years"], metrics={}
        )
    with services.engine.connect() as c:
        row = experiments.status(c, trial_id)
    assert row["status"] == "inconclusive"
    assert row["decided_at"] is not None


def test_a_human_review_note_is_recorded_and_requires_a_human_actor(services):
    with services.engine.begin() as c:
        trial_id = _register(c)
        experiments.record_verdict(c, trial_id, GEN, "passed", failed_gates=[], metrics={})
    with pytest.raises(Conflict), services.engine.begin() as c:
        experiments.record_review(c, trial_id, GEN, "system:scheduler", "note")
    with services.engine.begin() as c:
        experiments.record_review(c, trial_id, GEN, "human:founder", "looks promising")
    with services.engine.connect() as c:
        row = experiments.status(c, trial_id)
    assert row["reviewed_by"] == "human:founder"


def test_a_window_is_not_reused_within_its_own_generation(services):
    """Several trials judged together in one generation legitimately share one window -- that is
    what the Holm correction across the family is for."""
    with services.engine.begin() as c:
        t1 = _register(c, challenger_hash="c1")
        experiments.record_verdict(c, t1, GEN, "inconclusive", failed_gates=[], metrics={})
    with services.engine.connect() as c:
        reused = experiments.window_reused(
            c, "momentum", "champ1", "2026-01-01", "2026-06-01", exclude_generation=GEN
        )
    assert reused is False


def test_a_later_generation_cannot_re_score_an_already_evaluated_window(services):
    with services.engine.begin() as c:
        t1 = _register(c, generation="gen-1", challenger_hash="c1")
        experiments.record_verdict(c, t1, "gen-1", "inconclusive", failed_gates=[], metrics={})
    with services.engine.begin() as c:
        t2 = _register(c, generation="gen-2", challenger_hash="c2")  # same lineage, same window
    with services.engine.connect() as c:
        reused = experiments.window_reused(
            c, "momentum", "champ1", "2026-01-01", "2026-06-01", exclude_generation="gen-2"
        )
    assert reused is True
    # M5 Section 1 hardening, finding 3: `record_verdict` re-checks `window_reused` itself,
    # atomically with its own verdict/holdout insert, and downgrades a "passed" result on the
    # spot -- a caller's own earlier, separate check (as above) is advisory only; this is the
    # authoritative one that actually gets persisted.
    with services.engine.begin() as c:
        outcome, failed = experiments.record_verdict(c, t2, "gen-2", "passed", failed_gates=[], metrics={})
    assert (outcome, failed) == ("inconclusive", ["window_reused"])
    with services.engine.connect() as c:
        row = experiments.status(c, t2)
    assert row["status"] == "inconclusive" and json.loads(row["failed_gates"]) == ["window_reused"]


def test_reuse_is_caught_under_a_different_lineage_alias_sharing_the_same_champion(services):
    """M5 Section 1 hardening, finding 3: a later generation cannot escape reuse detection simply
    by registering a fresh, unrelated-looking `lineage_key` while re-testing the same champion
    against the same (or an overlapping) window -- `window_reused` already checks
    `champion_config_hash` independently of `lineage_key` (see its own docstring); this test
    exercises that path directly, since it was not covered before this pass."""
    with services.engine.begin() as c:
        t1 = _register(c, generation="gen-1", challenger_hash="c1", lineage="momentum")
        experiments.record_verdict(c, t1, "gen-1", "inconclusive", failed_gates=[], metrics={})
    with services.engine.connect() as c:
        reused = experiments.window_reused(
            c, "a-completely-different-alias", "champ1", "2026-01-01", "2026-06-01",
            exclude_generation="gen-2",
        )  # fmt: skip
    assert reused is True


def test_reuse_is_caught_across_a_revised_dataset_snapshot_of_the_same_dates(services):
    """Neither `window_reused` nor the holdout registry it reads key on `dataset_snapshot_id` --
    only on the champion's config hash, the lineage key, and the window's own date range. A
    revised snapshot (a new `dataset_snapshot_id`, same underlying session dates -- e.g. a
    corrected bar) re-testing the same champion against the same dates is caught exactly like an
    unrevised repeat would be."""
    with services.engine.begin() as c:
        t1 = _register(c, generation="gen-1", challenger_hash="c1", dataset_snapshot_id="snap-v1")
        experiments.record_verdict(c, t1, "gen-1", "inconclusive", failed_gates=[], metrics={})
    with services.engine.connect() as c:
        reused = experiments.window_reused(
            c, "momentum", "champ1", "2026-01-01", "2026-06-01", exclude_generation="gen-2"
        )
    assert reused is True
    with services.engine.begin() as c:
        # A later generation can still register against the revised snapshot -- `register` itself
        # does not consult `window_reused` -- but `record_verdict` would see `reused is True`
        # above and downgrade the verdict itself, atomically, regardless of the snapshot id (see
        # `test_a_later_generation_cannot_re_score_an_already_evaluated_window`).
        _register(c, generation="gen-2", challenger_hash="c2", dataset_snapshot_id="snap-v2")


def test_experiment_events_and_holdout_windows_are_append_only(services):
    with services.engine.begin() as c:
        trial_id = _register(c)
        experiments.record_verdict(c, trial_id, GEN, "passed", failed_gates=[], metrics={})
    from sqlalchemy import text

    with pytest.raises(Exception, match="append-only"), services.engine.begin() as c:
        c.execute(text("UPDATE experiment_events SET event='rejected' WHERE trial_id=:t"), {"t": trial_id})
    with pytest.raises(Exception, match="append-only"), services.engine.begin() as c:
        c.execute(text("DELETE FROM holdout_windows"))


def test_two_different_generations_racing_record_verdict_over_the_same_window_split_cleanly(services):
    """EL-039: `record_verdict` itself must be the atomic boundary for the window-reuse check,
    not a caller that checks `window_reused` first and then calls `record_verdict` in a separate
    transaction. This test races `record_verdict` directly -- bypassing `run_generation` and
    `evaluate_generation` and the slow real backtest pipeline underneath them entirely -- because
    an earlier integration-level test that raced the *full pipeline*
    (`test_two_different_generations_racing_over_the_same_window_at_most_one_claims_it`,
    tests/integration/test_learning_loop_crash_recovery.py) was found NOT to reliably reproduce
    the race: the two threads' own CPU-heavy backtest work serializes enough under the GIL that
    the actual check-then-insert race rarely interleaves badly in that setting, even though the
    underlying bug is real. Racing `record_verdict` directly removes that confound: there is
    nothing between "read window_reused" and "insert the holdout row" except the database call
    itself, so a correct, atomic implementation must split {True, False} on every single pair, and
    a pre-fix implementation (which never even looks at `window_reused` from inside
    `record_verdict`) can never produce a single `True` here, 100% of the time, not just on
    average. Ten independent pairs run concurrently (20 threads at once) so that even a narrow
    window is almost certain to be exercised at least once, while still keeping the assertion
    exact per pair rather than merely "on average more than half downgrade"."""
    pairs = []
    for i in range(10):
        # Each pair gets its own lineage AND its own champion hash: `window_reused` matches on
        # *either* field, so sharing a champion hash across pairs (e.g. the `_register` default)
        # would let one pair's holdout row satisfy another, unrelated pair's check too.
        lineage = f"race-{i}"
        champion_hash = f"champ-{i}"
        with services.engine.begin() as c:
            t_a = _register(
                c,
                generation=f"gen-a-{i}",
                challenger_hash=f"a-{i}",
                lineage=lineage,
                champion_hash=champion_hash,
            )
            t_b = _register(
                c,
                generation=f"gen-b-{i}",
                challenger_hash=f"b-{i}",
                lineage=lineage,
                champion_hash=champion_hash,
            )
        pairs.append((f"gen-a-{i}", t_a, f"gen-b-{i}", t_b))

    results: dict[tuple[str, str], tuple[str, list[str]]] = {}
    errors: list[BaseException] = []

    def _record(generation_id: str, trial_id: str) -> None:
        try:
            with services.engine.begin() as c:
                outcome, failed = experiments.record_verdict(
                    c, trial_id, generation_id, "passed", failed_gates=[], metrics={}
                )
            results[(generation_id, trial_id)] = (outcome, failed)
        except BaseException as exc:  # noqa: BLE001 -- surfaced via `errors`, not swallowed
            errors.append(exc)

    threads = []
    for gen_a, t_a, gen_b, t_b in pairs:
        threads.append(Thread(target=_record, args=(gen_a, t_a)))
        threads.append(Thread(target=_record, args=(gen_b, t_b)))
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)

    assert errors == [], errors
    for gen_a, t_a, gen_b, t_b in pairs:
        a_reused = "window_reused" in results[(gen_a, t_a)][1]
        b_reused = "window_reused" in results[(gen_b, t_b)][1]
        assert {a_reused, b_reused} == {True, False}, (
            gen_a,
            gen_b,
            results[(gen_a, t_a)],
            results[(gen_b, t_b)],
        )
