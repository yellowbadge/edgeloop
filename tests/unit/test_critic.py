"""M4-01: the Critic's read-only analysis of a real (synthetic) paper run."""

from datetime import date

import pytest

from trader import critic
from trader.data.providers import SyntheticProvider
from trader.db import schema as t
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services
from trader.paper import store

HUMAN = "human:test"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    services = Services(tmp_path_factory.mktemp("critic"))
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=5, n_sessions=600))
    paper = PaperService(services)
    run_id = paper.create_run(snapshot_id, HUMAN, start_index=252)
    paper.advance(run_id, 200, HUMAN)
    with services.engine.connect() as c:
        last_session = store.rows(c, t.paper_steps, run_id, "session")[-1]["session"]
    return services, run_id, date.fromisoformat(last_session)


def test_review_produces_findings_with_real_sample_counts(run):
    services, run_id, as_of = run
    with services.engine.connect() as c:
        findings = critic.review(c, run_id, as_of)
    assert findings
    for finding in findings:
        assert finding.sample_count > 0
        assert finding.category in (
            "forecast_error",
            "entry_exit_quality",
            "drawdown_concentration",
            "regime_sensitivity",
            "missed_opportunity",
            "unjustified_no_trade",
        )
        if finding.pattern is not None:
            assert finding.uncertainty  # every causal-sounding pattern carries a caveat


def test_review_never_uses_a_session_after_as_of(run):
    services, run_id, as_of = run
    midpoint = date.fromordinal(as_of.toordinal() - 60)
    with services.engine.connect() as c:
        early = critic.review(c, run_id, midpoint)
        late = critic.review(c, run_id, as_of)
    early_decisions = {d for f in early for d in f.decision_ids}
    late_decisions = {d for f in late for d in f.decision_ids}
    # whatever the early review saw, it cannot be decisions from sessions after its own cutoff --
    # checked indirectly: the early review's total matured sample count is never larger than the
    # later review's, since later reviews only ever see a superset of sessions.
    early_matured = next((f.sample_count for f in early if f.category == "entry_exit_quality"), 0)
    late_matured = next((f.sample_count for f in late if f.category == "entry_exit_quality"), 0)
    assert early_matured <= late_matured
    assert early_decisions <= late_decisions or not early_decisions


def test_persist_is_idempotent(run):
    services, run_id, as_of = run
    with services.engine.connect() as c:
        findings = critic.review(c, run_id, as_of)
    with services.engine.begin() as c:
        first = critic.persist(c, run_id, as_of, findings)
    with services.engine.begin() as c:
        second = critic.persist(c, run_id, as_of, findings)
    assert first == second
    with services.engine.connect() as c:
        from sqlalchemy import select

        rows = list(c.execute(select(t.critic_findings.c.id)))
    assert len(rows) == len(set(first))  # no duplicate row was written the second time


def test_findings_table_is_append_only(run):
    services, run_id, as_of = run
    with services.engine.connect() as c:
        findings = critic.review(c, run_id, as_of)
    with services.engine.begin() as c:
        critic.persist(c, run_id, as_of, findings)
    from sqlalchemy import text

    with pytest.raises(Exception, match="append-only"), services.engine.begin() as c:
        c.execute(text("DELETE FROM critic_findings"))
