from datetime import timedelta

from trader.data.rights import SYNTHETIC
from trader.data.snapshot import load_snapshot, write_snapshot
from trader.data.synthetic import generate
from trader.data.universe import MarketIndex
from trader.domain import ActionType
from trader.orchestration.replay import run_replay
from trader.signals.baseline import StrategyConfig

CASH = 100_000_000


def test_generator_and_replay_are_deterministic(synthetic):
    assert generate(7) == synthetic and generate(8) != synthetic
    first, second = (
        run_replay(synthetic, StrategyConfig(), CASH),
        run_replay(synthetic, StrategyConfig(), CASH),
    )
    assert first.result_hash == second.result_hash
    assert first.summary()["fills"] > 0


def test_every_fill_is_after_its_decision(synthetic):
    result = run_replay(synthetic, StrategyConfig(), CASH)
    decisions = sorted({d for d, _ in result.signals})
    fills = [e for e in result.ledger if e.event_type == "fill"]
    for fill in fills:
        decided = max(d for d in decisions if d < fill.session)
        assert synthetic.sessions.index(fill.session) == synthetic.sessions.index(decided) + 1
    assert fills[0].session > decisions[0]


def test_changing_the_future_cannot_change_the_past(synthetic):
    cut = synthetic.sessions[400]
    bars = tuple(
        b
        if b.session <= cut
        else b.model_copy(update={"open": 1_000, "high": 2_000, "low": 1_000, "close": 1_500})
        for b in synthetic.bars
    )
    altered = synthetic.model_copy(update={"bars": bars})
    base = run_replay(synthetic, StrategyConfig(), CASH)
    other = run_replay(altered, StrategyConfig(), CASH)
    assert [(d, s) for d, s in base.signals if d <= cut] == [(d, s) for d, s in other.signals if d <= cut]
    assert [v for v in base.valuations if v.session <= cut] == [
        v for v in other.valuations if v.session <= cut
    ]


def test_late_records_are_invisible_until_available(synthetic):
    market = MarketIndex(synthetic)
    session = synthetic.sessions[365]
    assert market.visible_bar("SYN07", session, session) is None
    assert market.visible_bar("SYN07", session, synthetic.sessions[367]) is not None


def test_adjustment_applies_only_from_the_ex_date(synthetic):
    market = MarketIndex(synthetic)
    split = next(a for a in synthetic.actions if a.type is ActionType.SPLIT)
    before = split.ex_date - timedelta(days=1)
    before = max(s for s in synthetic.sessions if s <= before)
    raw = market.bars[split.instrument_id][before].close
    assert market.adjusted_closes(split.instrument_id, before)[-1][1] == raw
    restated = dict(market.adjusted_closes(split.instrument_id, split.ex_date))[before]
    assert restated == raw / 2


def test_snapshot_round_trip_and_stable_id(tmp_path, synthetic):
    today = synthetic.sessions[-1]
    first, path = write_snapshot(tmp_path, synthetic, SYNTHETIC, today, {"seed": 7})
    second, _ = write_snapshot(tmp_path, synthetic, SYNTHETIC, today, {"seed": 7})
    loaded, rights, _ = load_snapshot(path)
    assert first == second and rights == SYNTHETIC
    assert (
        run_replay(loaded, StrategyConfig(), CASH).result_hash
        == run_replay(synthetic, StrategyConfig(), CASH).result_hash
    )
