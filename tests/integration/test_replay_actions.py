"""Corporate actions through the whole replay loop, with a scripted strategy that buys 100 shares once."""

from datetime import UTC, datetime

import pytest

from tests.conftest import flat_dataset
from trader.domain import Action, ActionType, CorporateAction
from trader.execution.costs import Friction
from trader.orchestration import replay
from trader.signals.baseline import Signal, StrategyConfig


@pytest.fixture(autouse=True)
def buy_once(monkeypatch):
    def scripted(features, members, positions, nav, config):
        action = Action.HOLD if positions else Action.BUY
        return [Signal("X", action, "SCRIPTED", positions.get("X", 100), 1, {})]

    monkeypatch.setattr(replay, "decide", scripted)


def run(
    ex_index: int, kind: ActionType, *, price_after: int | None = None, drop_ex_bar: bool = False, **extra
):
    data = flat_dataset({"X": 10_000}, count=12)
    ex = data.sessions[ex_index]
    action = CorporateAction(
        action_id="a",
        instrument_id="X",
        type=kind,
        ex_date=ex,
        available_at=datetime(2026, 4, 1, tzinfo=UTC),
        **extra,
    )
    bars = []
    for bar in data.bars:
        if drop_ex_bar and bar.session == ex:
            continue
        if price_after and bar.session >= ex:
            bar = bar.model_copy(update=dict.fromkeys(("open", "high", "low", "close"), price_after))
        bars.append(bar)
    data = data.model_copy(update={"bars": tuple(bars), "actions": (action,)})
    result = replay.run_replay(data, StrategyConfig(), 2_000_000, Friction(slippage_bps=0))
    return result, {v.session: v for v in result.valuations}, ex, data.sessions


def test_split_on_a_held_position_leaves_nav_unchanged():
    result, by_day, ex, sessions = run(8, ActionType.SPLIT, price_after=5_000, ratio_num=2)
    before = by_day[sessions[7]]
    assert before.holdings == {"X": 100} and by_day[ex].holdings == {"X": 200}
    assert by_day[ex].nav_paise == before.nav_paise


def test_split_on_the_fill_day_restates_the_pending_order():
    # The week ends at index 4, so the order fills at index 5, which is also the ex-date.
    _, by_day, ex, _ = run(5, ActionType.SPLIT, price_after=5_000, ratio_num=2)
    assert by_day[ex].holdings == {"X": 200}


def test_stale_mark_does_not_double_count_a_dividend():
    sessions = flat_dataset({"X": 10_000}, count=12).sessions
    _, by_day, ex, _ = run(
        8, ActionType.DIVIDEND, drop_ex_bar=True, cash_paise=500, payment_date=sessions[10]
    )
    assert by_day[ex].stale and by_day[ex].receivable_paise == 50_000
    assert by_day[ex].nav_paise == by_day[sessions[7]].nav_paise
