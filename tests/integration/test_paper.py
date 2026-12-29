"""The paper engine end to end on synthetic data, plus its failure and control paths."""

import threading
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from tests.conftest import flat_dataset
from trader.data.providers import SyntheticProvider
from trader.data.rights import SYNTHETIC
from trader.db import schema as t
from trader.domain import ActionType, CorporateAction
from trader.errors import Conflict, RiskPolicyError
from trader.orchestration.paper import PaperService
from trader.orchestration.paper_views import PaperViews
from trader.orchestration.services import Services
from trader.paper import store
from trader.risk.state import Command
from trader.signals.baseline import Signal, StrategyConfig

HUMAN = "human:test"


class Fixed:
    """A provider for a hand-made dataset."""

    def __init__(self, data):
        self.data, self.id = data, "synthetic"

    def load(self):
        return self.data, SYNTHETIC, {"test": True}


def setup(directory, data=None, **create):
    services = Services(directory)
    snapshot_id, _ = services.ingest(Fixed(data) if data else SyntheticProvider())
    paper = PaperService(services)
    return paper, PaperViews(paper), paper.create_run(snapshot_id, HUMAN, **create)


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    paper, views, run = setup(tmp_path_factory.mktemp("full"))
    paper.advance(run, 500, HUMAN)
    return paper, views, run


def test_full_run_reconciles_and_records_rejections(full):
    _, views, run = full
    assert views.reconcile(run)["ok"]
    assert views.run(run)["steps"] == views.run(run)["total_steps"] == 248
    items = views.journal(run, limit=10_000)["items"]
    assert {"approved", "clipped", "rejected", "not_applicable"} <= {i["risk_outcome"] for i in items}
    assert any("SECTOR_CAP" in i["risk_codes"] for i in items)
    assert any(i["action"] == "BLOCKED" for i in items)


def test_every_fill_follows_an_accepted_order_on_a_later_session(full):
    paper, _, run = full
    with paper.engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT e.session AS filled_on, o.created_session, e.order_id, e.seq FROM order_events e "
                "JOIN paper_orders o ON o.order_id = e.order_id WHERE e.filled > 0"
            )
        ).all()
        accepted = dict(
            c.execute(
                text("SELECT order_id, MIN(seq) FROM order_events WHERE status='ACCEPTED' GROUP BY 1")
            ).all()
        )
    assert rows
    assert all(r.filled_on > r.created_session and accepted[r.order_id] < r.seq for r in rows)


def test_trace_links_decision_to_fill_fee_and_outcome(full):
    _, views, run = full
    bought = next(i for i in reversed(views.journal(run, "buy filled", 1_000)["items"]))
    trace = views.trace(bought["decision_id"])
    assert [e["status"] for e in trace["events"]][:2] == ["SUBMITTED", "ACCEPTED"]
    assert {e["event_type"] for e in trace["ledger"]} == {"fill", "fee"}
    assert trace["outcome"]["available_at"] > trace["decision"]["session"]
    assert trace["run"]["policy_hash"] and trace["decision"]["detail"]["data_available_at"]


@pytest.mark.parametrize(
    "table", ["paper_ledger", "order_events", "decisions", "paper_runs", "paper_valuations", "paper_orders"]
)
def test_paper_history_is_append_only(full, table):
    paper = full[0]
    for statement in (f"DELETE FROM {table}", f"UPDATE {table} SET rowid = rowid"):
        with pytest.raises(Exception, match="append-only"), paper.engine.begin() as c:
            c.execute(text(statement))


def test_crash_mid_step_leaves_no_trace_and_resume_matches_uninterrupted(tmp_path, monkeypatch, full):
    _, full_views, full_run = full
    paper, views, run = setup(tmp_path)
    paper.advance(run, 40, HUMAN)
    real = store.add_order_events
    calls = {"n": 0}

    def explode(c, run_id, events):
        calls["n"] += bool(events)
        if events and calls["n"] == 3:
            raise RuntimeError("power cut")  # after ledger rows of the step were inserted
        real(c, run_id, events)

    monkeypatch.setattr(store, "add_order_events", explode)
    with pytest.raises(RuntimeError):
        paper.advance(run, 500, HUMAN)
    assert views.reconcile(run)["ok"] and views.run(run)["latest_job"]["status"] == "failed"
    monkeypatch.undo()
    restarted = PaperService(Services(tmp_path))  # a new process
    restarted.advance(run, 500, HUMAN)
    assert run == full_run and PaperViews(restarted).fingerprint(run) == full_views.fingerprint(full_run)


def test_a_hard_kill_leaves_running_but_the_next_advance_closes_it_out(tmp_path):
    """EL-023: `kill -9` skips Python's exception handling entirely, so no `failed` row is ever written
    (unlike the soft crash above). The step data stays consistent either way; only the status is stale."""
    paper, views, run = setup(tmp_path)
    paper.advance(run, 5, HUMAN)
    with paper.engine.connect() as c:
        before = store.rows(c, t.job_events, run, "seq")
    paper._progress("orphan", run, "running", 3, 1)  # the process died here, no "failed" row follows
    paper.advance(run, 5, HUMAN)
    with paper.engine.connect() as c:
        after = store.rows(c, t.job_events, run, "seq")
    new = after[len(before) :]
    assert [e["status"] for e in new[:2]] == ["running", "interrupted"]
    assert (new[0]["job_id"], new[0]["requested"], new[0]["completed"]) == ("orphan", 3, 1)
    assert (new[1]["job_id"], new[1]["requested"], new[1]["completed"]) == ("orphan", 3, 1)
    assert new[-1]["status"] == "completed" and views.run(run)["steps"] == 10


def test_a_hard_kill_on_one_run_never_touches_another_active_runs_job(tmp_path):
    """EL-023 isolation: `_reconcile_orphaned_job` reads/writes `job_events` filtered by its own
    `run_id` (see `store.rows(c, t.job_events, run_id, "seq")`), so a stale "running" row left by a
    killed process on one run must never be reconciled, or even looked at, while advancing a
    different run."""
    paper, views, run_a = setup(tmp_path)
    run_b = paper.create_run(views.run(run_a)["dataset_snapshot_id"], HUMAN, start_index=5)
    paper.advance(run_a, 3, HUMAN)
    paper.advance(run_b, 3, HUMAN)
    with paper.engine.connect() as c:
        before_b = store.rows(c, t.job_events, run_b, "seq")

    paper._progress("orphan", run_a, "running", 3, 1)  # run_a's process died mid-job

    paper.advance(run_b, 3, HUMAN)  # the other active worker: must be unaffected
    with paper.engine.connect() as c:
        after_b = store.rows(c, t.job_events, run_b, "seq")
    new_b = after_b[len(before_b) :]
    assert all(e["job_id"] != "orphan" for e in new_b)
    assert all(e["status"] != "interrupted" for e in new_b)

    paper.advance(run_a, 3, HUMAN)  # only now does run_a's own orphan get reconciled
    with paper.engine.connect() as c:
        after_a = store.rows(c, t.job_events, run_a, "seq")
    assert any(e["job_id"] == "orphan" and e["status"] == "interrupted" for e in after_a)


def test_concurrent_advances_never_duplicate(tmp_path, full):
    _, full_views, full_run = full
    paper, views, run = setup(tmp_path)
    errors = []

    def work():
        try:
            PaperService(Services(tmp_path)).advance(run, 248, HUMAN)
        except Exception as error:  # surfaced below
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert views.run(run)["steps"] == 248 and views.fingerprint(run) == full_views.fingerprint(full_run)


def test_create_is_idempotent_and_finished_runs_do_nothing(full):
    paper, views, run = full
    again = paper.create_run(views.run(run)["dataset_snapshot_id"], HUMAN)
    assert again == run and paper.advance(run, 5, HUMAN)["completed"] == 0


# --- scripted scenario: rejection, fill, split, loss halt, human review ------------------------------


@pytest.fixture
def scripted(monkeypatch):
    """Buy X (within limits) and Y (10 times over the position cap) once; hold afterwards."""
    from trader.domain import Action
    from trader.paper import engine

    def decide(features, members, positions, nav, config):
        out = []
        for iid, weight in (("X", 0.09), ("Y", 0.90)):
            held = positions.get(iid, 0)
            price = features[iid].last_close_paise if features.get(iid) else 10_000
            target = held or int(weight * nav // price)
            action = Action.HOLD if held else Action.BUY
            out.append(Signal(iid, action, "SCRIPTED", target, 1 if iid == "X" else 2, {}))
        return out

    monkeypatch.setattr(engine, "decide", decide)


def crash_data(split_index=8, crash_index=12):
    data = flat_dataset({"X": 10_000, "Y": 10_000}, count=22)
    split = CorporateAction(
        action_id="s",
        instrument_id="X",
        type=ActionType.SPLIT,
        ex_date=data.sessions[split_index],
        available_at=datetime(2026, 4, 1, tzinfo=UTC),
        ratio_num=2,
    )
    bars = []
    for bar in data.bars:
        i = data.sessions.index(bar.session)
        price = 5_000 if bar.instrument_id == "X" and i >= split_index else 10_000
        if i >= crash_index:
            price = price // 5  # an 80% fall in both names
        bars.append(bar.model_copy(update=dict.fromkeys(("open", "high", "low", "close"), price)))
    # The default ADV cap would clip these tiny synthetic names, so give them deep volume.
    bars = [b.model_copy(update={"volume": 100_000_000}) for b in bars]
    return data.model_copy(update={"bars": tuple(bars), "actions": (split,)})


def test_paper_scenario_from_signal_to_halt_and_human_review(tmp_path, scripted):
    data = crash_data()
    paper, views, run = setup(tmp_path, data, start_index=4)
    paper.advance(run, 1, HUMAN)  # decision on the Friday (index 4)
    first = {i["instrument_id"]: i for i in views.scout(run)["items"]}
    assert first["X"]["risk_outcome"] == "approved" and first["X"]["order_status"] == "ACCEPTED"
    assert first["Y"]["risk_outcome"] == "clipped" and "POSITION_CAP" in first["Y"]["risk_codes"]

    paper.advance(run, 1, HUMAN)  # fills at the next open
    book = views.portfolio(run)
    assert {p["instrument_id"] for p in book["positions"]} == {"X", "Y"}
    shares = {p["instrument_id"]: p["shares"] for p in book["positions"]}
    paper.advance(run, 3, HUMAN)  # through the split
    after = views.portfolio(run)
    assert {p["instrument_id"]: p["shares"] for p in after["positions"]}["X"] == 2 * shares["X"]
    assert after["nav_paise"] == book["nav_paise"] and views.status()["risk_state"] == "RUNNING"

    paper.advance(run, 4, HUMAN)  # the crash
    assert views.status()["risk_state"] == "HALTED"
    codes = [e["code"] for e in views.status()["risk_events"]]
    assert "DRAWDOWN" in codes and "DAILY_LOSS" in codes
    with pytest.raises(Exception, match="append-only"), paper.engine.begin() as c:
        c.execute(text("DELETE FROM risk_events"))

    restarted = PaperService(Services(tmp_path))
    assert PaperViews(restarted).status()["risk_state"] == "HALTED"  # survives a restart
    with pytest.raises(RiskPolicyError):
        restarted.command(Command.RESUME, HUMAN, "too early")
    with pytest.raises(RiskPolicyError):
        restarted.command(Command.RESET, "system:engine", "automation may not")
    assert restarted.command(Command.RESET, HUMAN, "reviewed the fall") == "RISK_REVIEW"
    assert restarted.command(Command.RESUME, HUMAN, "accept the loss") == "RUNNING"
    restarted.advance(run, 1, HUMAN)
    assert views.status()["risk_state"] == "RUNNING" and views.portfolio(run)["drawdown"] == 0
    assert "REBASELINE" in [e["code"] for e in views.status()["risk_events"]]
    assert views.reconcile(run)["ok"]


def test_a_halt_blocks_buys_across_runs_and_cancels_pending_ones(tmp_path, scripted):
    paper, views, run = setup(tmp_path, crash_data(), start_index=4)
    paper.advance(run, 1, HUMAN)
    paper.command(Command.HALT, HUMAN, "kill switch")
    statuses = {i["instrument_id"]: i["order_status"] for i in views.scout(run)["items"]}
    assert set(statuses.values()) == {"CANCELLED"}
    other = paper.create_run(views.run(run)["dataset_snapshot_id"], HUMAN, start_index=9)
    paper.advance(other, 1, HUMAN)
    assert all("STATE_HALTED" in i["risk_codes"] for i in views.scout(other)["items"])


def test_exits_wait_for_a_human_while_under_review(tmp_path, monkeypatch, scripted):
    from trader.domain import Action
    from trader.paper import engine

    paper, views, run = setup(tmp_path, crash_data(crash_index=99), start_index=4)
    paper.advance(run, 2, HUMAN)
    monkeypatch.setattr(
        engine,
        "decide",
        lambda f, m, positions, n, c: [Signal(i, Action.EXIT, "SCRIPTED", 0, 1, {}) for i in positions],
    )
    paper.command(Command.PAUSE, HUMAN, "x")
    paper.command(Command.HALT, HUMAN, "review exits")
    paper.advance(run, 4, HUMAN)  # reaches the next Friday
    waiting = views.portfolio(run)["open_orders"]
    assert waiting and all(o["status"] == "SUBMITTED" and o["side"] == "sell" for o in waiting)
    with pytest.raises(Conflict):
        paper.confirm_order(waiting[0]["order_id"], "system:engine")
    paper.confirm_order(waiting[0]["order_id"], HUMAN)
    paper.advance(run, 1, HUMAN)
    assert waiting[0]["instrument_id"] not in {p["instrument_id"] for p in views.portfolio(run)["positions"]}


def test_missing_and_halted_opens_never_fill_and_orders_expire(tmp_path, scripted):
    data = crash_data(crash_index=99, split_index=20)
    bars = tuple(
        b.model_copy(update={"open": None}) if b.instrument_id == "X" and b.session > data.sessions[4] else b
        for b in data.bars
    )
    paper, views, run = setup(tmp_path, data.model_copy(update={"bars": bars}), start_index=4)
    paper.advance(run, 4, HUMAN)
    x = next(i for i in views.scout(run)["items"] if i["instrument_id"] == "X")
    events = views.trace(x["decision_id"])["events"]
    assert [e["reason"] for e in events].count("MISSING_OPEN") == 3
    assert events[-1]["status"] == "EXPIRED" and not views.trace(x["decision_id"])["ledger"]


def test_partial_fills_then_cancel(tmp_path, scripted):
    data = crash_data(crash_index=99, split_index=20)
    thin = tuple(b.model_copy(update={"volume": 2_000}) if b.instrument_id == "X" else b for b in data.bars)
    paper, views, run = setup(tmp_path, data.model_copy(update={"bars": thin}), start_index=4)
    paper.advance(run, 1, HUMAN)
    x = next(i for i in views.scout(run)["items"] if i["instrument_id"] == "X")
    # 2% of this name's traded value clips the order; 10% of its volume then limits each fill.
    assert "ADV_CLIP" in x["risk_codes"]
    paper.advance(run, 1, HUMAN)
    [order] = [o for o in views.portfolio(run)["open_orders"] if o["instrument_id"] == "X"] or [None]
    if order:
        assert order["status"] == "PARTIALLY_FILLED"
        paper.cancel_order(order["order_id"], HUMAN, "enough")
        with pytest.raises(Conflict):
            paper.cancel_order(order["order_id"], HUMAN, "twice")


def test_strategy_change_and_rollback_keep_history(tmp_path, full):
    paper, views, run = setup(tmp_path)
    paper.advance(run, 20, HUMAN)
    before = views.fingerprint(run)
    paper.set_strategy(run, StrategyConfig(id="tighter", max_names=5), HUMAN, "try fewer names")
    assert views.run(run)["strategy_id"] == "tighter" and views.fingerprint(run) == before
    assert paper.rollback_strategy(run, HUMAN, "undo").id == "momentum-trend-v1"
    assert views.run(run)["strategy_id"] == "momentum-trend-v1" and views.fingerprint(run) == before
    with pytest.raises(Conflict):
        paper.set_strategy(run, StrategyConfig(), "system:agent", "self-modify")


def test_strategy_switching_cannot_change_the_risk_policy_or_bypass_its_caps(tmp_path):
    """EL-024: `set_strategy`/`rollback_strategy` only ever write to `config_events.strategy_json`
    (see `PaperService.set_strategy`) -- the run's `RiskPolicy` lives in the immutable `config_json`
    captured at `create_run` and nothing in this path ever touches it. An aggressive strategy swap
    (a 100% per-name target, synthetic-only unset) must still be clipped by the original policy."""
    from trader.orchestration.services import load_strategy
    from trader.risk.policy import SYNTHETIC_POLICY, load_policy

    strategy = load_strategy(SYNTHETIC_POLICY.parents[1] / "strategies" / "momentum-trend-v2.yaml")
    policy = load_policy(SYNTHETIC_POLICY.with_name("synthetic-test-v2.yaml"))
    paper, views, run = setup(tmp_path, strategy=strategy, policy=policy)
    paper.advance(run, 10, HUMAN)
    before = views.run(run)
    assert before["policy_id"] == "synthetic-test-v2"

    hostile = StrategyConfig(id="hostile", target_weight=1.0, max_names=1)
    paper.set_strategy(run, hostile, HUMAN, "try to force full concentration")
    assert views.run(run)["policy_id"] == before["policy_id"]  # the policy itself never moved

    paper.advance(run, 10, HUMAN)
    assert views.reconcile(run)["ok"]
    book = views.portfolio(run)
    assert all(p["weight"] <= 0.10 + 1e-9 for p in book["positions"])  # v2's 10% cap, unmoved

    assert paper.rollback_strategy(run, HUMAN, "undo").id == "momentum-trend-v2"
    assert views.run(run)["policy_id"] == before["policy_id"]


def test_a_run_created_under_the_d09_v2_configs_advances_and_respects_the_unchanged_cap(tmp_path):
    """D-09: the revised synthetic-only policy and its paired strategy are not just files on disk."""
    from trader.orchestration.services import load_strategy
    from trader.risk.policy import SYNTHETIC_POLICY, load_policy

    strategy = load_strategy(SYNTHETIC_POLICY.parents[1] / "strategies" / "momentum-trend-v2.yaml")
    policy = load_policy(SYNTHETIC_POLICY.with_name("synthetic-test-v2.yaml"))
    assert strategy.target_weight == 0.08 and policy.target_position_pct == 8
    assert policy.max_position_pct == 10
    paper, views, run = setup(tmp_path, strategy=strategy, policy=policy)
    paper.advance(run, 260, HUMAN)
    assert views.reconcile(run)["ok"]
    assert views.run(run)["policy_id"] == "synthetic-test-v2"
    book = views.portfolio(run)
    # The gate's cap is still 10%, unchanged from v1; nothing here can exceed it even though the
    # strategy now targets only 8%.
    assert all(p["weight"] <= 0.10 + 1e-9 for p in book["positions"])


def test_future_data_cannot_change_past_paper_results(tmp_path, full):
    _, views, run = full
    from trader.data.synthetic import generate

    data = generate(7)
    cut = data.sessions[380]
    bars = tuple(
        b
        if b.session <= cut
        else b.model_copy(update={"open": 1_000, "high": 2_000, "low": 1_000, "close": 1_500})
        for b in data.bars
    )
    paper2, views2, run2 = setup(tmp_path, data.model_copy(update={"bars": bars}))
    paper2.advance(run2, 380 - 252 + 1, HUMAN)

    def booked(v, r):
        with v.engine.connect() as c:
            return [
                (e["session"], e["instrument_id"], e["shares_delta"], e["cash_delta_paise"])
                for e in store.rows(c, store.t.paper_ledger, r, "sequence")
                if e["session"] <= str(cut)
            ]

    assert booked(views, run) == booked(views2, run2)


# --- defects found by the independent M2 review --------------------------------------------------


def test_a_manual_halt_and_reset_cannot_restart_the_drawdown_peak(tmp_path):
    paper, views, run = setup(tmp_path)
    paper.advance(run, 60, HUMAN)

    def peak():
        with paper.engine.connect() as c:
            return store.rows(c, store.t.paper_valuations, run, "session")[-1]["peak_paise"]

    before = peak()
    assert views.portfolio(run)["drawdown"] > 0
    for command in (Command.HALT, Command.RESET, Command.RESUME):
        paper.command(command, HUMAN, "try to reset the peak")
    paper.advance(run, 1, HUMAN)
    assert peak() >= before
    assert "REBASELINE" not in [e["code"] for e in views.status()["risk_events"]]


@pytest.mark.parametrize("command", [Command.HALT, "DAILY_LOSS"])
def test_sells_accepted_before_a_restriction_wait_for_a_human(tmp_path, monkeypatch, scripted, command):
    from trader.domain import Action
    from trader.paper import engine

    data = crash_data(crash_index=99, split_index=20)
    if command == "DAILY_LOSS":
        # The session after the exits are decided: no open, so they stay pending, and the close falls.
        day = data.sessions[10]
        fall = {"open": None, "low": 7_000, "close": 7_000}
        bars = tuple(b.model_copy(update=fall) if b.session == day else b for b in data.bars)
        data = data.model_copy(update={"bars": bars})
    paper, views, run = setup(tmp_path, data, start_index=4)
    paper.advance(run, 2, HUMAN)
    monkeypatch.setattr(
        engine,
        "decide",
        lambda f, m, positions, n, c: [Signal(i, Action.EXIT, "SCRIPTED", 0, 1, {}) for i in positions],
    )
    paper.advance(run, 4, HUMAN)  # decides the exits on the second Friday
    assert {o["status"] for o in views.portfolio(run)["open_orders"]} == {"ACCEPTED"}
    if command == "DAILY_LOSS":
        paper.advance(run, 1, HUMAN)
        assert views.status()["risk_state"] == "RISK_REVIEW"
    else:
        paper.command(command, HUMAN, "stop")
    held = {p["instrument_id"]: p["shares"] for p in views.portfolio(run)["positions"]}
    assert {o["status"] for o in views.portfolio(run)["open_orders"]} == {"SUBMITTED"}
    paper.advance(run, 1, HUMAN)
    assert {p["instrument_id"]: p["shares"] for p in views.portfolio(run)["positions"]} == held


def test_each_decision_names_the_strategy_that_made_it(tmp_path):
    paper, views, run = setup(tmp_path)
    paper.advance(run, 10, HUMAN)
    paper.set_strategy(run, StrategyConfig(id="other-v2", max_names=5), HUMAN, "try")
    paper.advance(run, 10, HUMAN)
    items = views.journal(run, limit=10_000)["items"]
    assert items[0]["detail"]["strategy_id"] == "other-v2"
    assert items[-1]["detail"]["strategy_id"] == "momentum-trend-v1"
    assert items[0]["detail"]["strategy_hash"] != items[-1]["detail"]["strategy_hash"]


def test_caps_are_rechecked_at_the_fill_price(tmp_path, monkeypatch):
    from trader.domain import Action
    from trader.paper import engine

    monkeypatch.setattr(
        engine,
        "decide",
        lambda f, m, positions, nav, c: [
            Signal("X", Action.BUY, "SCRIPTED", positions.get("X", 0) + int(0.05 * nav // 10_000), 1, {})
        ],
    )
    data = flat_dataset({"X": 10_000}, count=22)
    jump = data.sessions[10]  # the open after the second decision gaps up by 7%
    bars = tuple(
        b.model_copy(update={"open": 10_700, "high": 10_700, "close": 10_700} if b.session >= jump else {})
        for b in data.bars
    )
    bars = tuple(b.model_copy(update={"volume": 100_000_000}) for b in bars)
    paper, views, run = setup(tmp_path, data.model_copy(update={"bars": bars}), start_index=4)
    paper.advance(run, 7, HUMAN)
    [position] = views.portfolio(run)["positions"]
    assert position["weight"] <= 0.10


def test_a_same_session_gap_cannot_hide_a_sector_breach_from_a_later_sibling_buy(tmp_path, monkeypatch):
    """EL-037: A, B and D share a sector (the default "UNKNOWN") and are each decided on the same
    Friday at 9% of NAV (27% combined, over the 25% sector cap). A gaps up 7% (within the 8% gap
    limit) at the Monday open, where all three settle in the same `_settle` call, A first
    (alphabetical tie-break). Before this fix, D's own sector-room check -- the last of the three
    to settle -- still priced A at Thursday's close, not A's real, just-filled price moments
    earlier the same session, so D was approved for more than the sector cap actually allowed and
    the three together landed past 25% of NAV. B is unaffected either way (it never gapped, and
    the position cap binds before the sector cap does for it)."""
    from trader.domain import Action
    from trader.paper import engine

    def decide(features, members, positions, nav, config):
        out = []
        for iid in ("A", "B", "D"):
            held = positions.get(iid, 0)
            price = features[iid].last_close_paise if features.get(iid) else 10_000
            target = held or int(0.09 * nav // price)
            action = Action.HOLD if held else Action.BUY
            out.append(Signal(iid, action, "SCRIPTED", target, 1, {}))
        return out

    monkeypatch.setattr(engine, "decide", decide)

    data = flat_dataset({"A": 10_000, "B": 10_000, "D": 10_000}, count=22)
    gap = data.sessions[5]  # the Monday fill: the session right after the Friday decision
    bars = tuple(
        b.model_copy(update={"open": 10_700, "high": 10_700, "low": 10_700, "close": 10_700})
        if b.instrument_id == "A" and b.session >= gap
        else b
        for b in data.bars
    )
    bars = tuple(b.model_copy(update={"volume": 100_000_000}) for b in bars)
    paper, views, run = setup(tmp_path, data.model_copy(update={"bars": bars}), start_index=4)
    paper.advance(run, 1, HUMAN)  # Friday: all three decided and accepted, none filled yet
    paper.advance(run, 1, HUMAN)  # Monday: all three settle; A gapped, B and D did not

    book = views.portfolio(run)
    shares = {p["instrument_id"]: p["shares"] for p in book["positions"]}
    true_close = {"A": 10_700, "B": 10_000, "D": 10_000}
    sector_value = sum(shares.get(i, 0) * true_close[i] for i in ("A", "B", "D"))
    assert shares["B"] == 900  # unaffected: position cap binds for B regardless of the fix
    assert shares["D"] < 900  # the sector cap must clip D below its own unconstrained target
    assert sector_value / book["nav_paise"] <= 0.25 + 1e-9  # the combined true exposure stays capped
