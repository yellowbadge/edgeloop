"""M3-01: point-in-time, 5-session, market-relative labels. Missing outcomes are resolved,
not dropped: a delisting pays its recovery value, a suspension carries the last print forward."""

from datetime import UTC, datetime

from tests.conftest import flat_dataset
from trader.data.universe import MarketIndex
from trader.domain import ActionType, CorporateAction
from trader.learning.labels import build_labels


def test_a_flat_market_labels_everyone_zero():
    data = flat_dataset({"A": 10_000, "B": 10_000}, count=30)
    market = MarketIndex(data)
    rows = build_labels(market, data.sessions[4])
    assert {r.instrument_id for r in rows} == {"A", "B"}
    assert all(r.raw_return == 0.0 and r.market_return == 0.0 and r.label == 0.0 for r in rows)
    assert all(r.status == "normal" for r in rows)


def test_labels_are_market_relative_not_raw():
    data = flat_dataset({"A": 10_000, "B": 10_000}, count=30)
    market = MarketIndex(data)
    decision = data.sessions[4]
    exit_ = data.sessions[10]
    bars = tuple(
        b.model_copy(update=dict.fromkeys(("open", "high", "low", "close"), 12_000))
        if b.instrument_id == "A" and b.session == exit_
        else b
        for b in data.bars
    )
    market = MarketIndex(data.model_copy(update={"bars": bars}))
    rows = {r.instrument_id: r for r in build_labels(market, decision)}
    assert rows["A"].raw_return > 0 > rows["B"].raw_return - rows["A"].raw_return  # A outpaces B
    assert abs(rows["A"].market_return - rows["B"].market_return) < 1e-12  # same market term
    assert rows["A"].label > 0 and rows["B"].label < 0  # relative to the equal-weight market
    assert abs(rows["A"].label + rows["B"].label) < 1e-9  # two names: labels net to ~zero


def test_a_suspended_name_is_carried_forward_not_dropped():
    data = flat_dataset({"A": 10_000, "B": 10_000}, count=30)
    decision = data.sessions[4]
    exit_session = data.sessions[10]
    bars = tuple(b for b in data.bars if not (b.instrument_id == "A" and b.session >= exit_session))
    market = MarketIndex(data.model_copy(update={"bars": bars}))
    rows = {r.instrument_id: r for r in build_labels(market, decision)}
    assert rows["A"].status == "suspended_carried"
    assert rows["A"].exit_price == rows["A"].entry_price  # carried at the flat pre-suspension price
    assert rows["B"].status == "normal"


def test_a_delisted_name_uses_its_recovery_value_not_dropped():
    data = flat_dataset({"A": 10_000, "B": 10_000}, count=30)
    decision = data.sessions[4]
    exit_session = data.sessions[10]
    delisting = CorporateAction(
        action_id="d1",
        instrument_id="A",
        type=ActionType.DELISTING,
        ex_date=data.sessions[8],
        available_at=datetime.combine(data.sessions[8], datetime.min.time(), tzinfo=UTC),
        cash_paise=4_000,
    )
    bars = tuple(b for b in data.bars if not (b.instrument_id == "A" and b.session >= exit_session))
    market = MarketIndex(data.model_copy(update={"bars": bars, "actions": (delisting,)}))
    rows = {r.instrument_id: r for r in build_labels(market, decision)}
    assert rows["A"].status == "delisted" and rows["A"].exit_price == 4_000
    assert rows["A"].raw_return < 0  # 10,000 -> 4,000 paise is a real loss, not silently dropped


def test_too_close_to_the_end_of_history_yields_no_labels():
    data = flat_dataset({"A": 10_000}, count=10)
    market = MarketIndex(data)
    assert build_labels(market, data.sessions[-1]) == []


def test_a_name_never_listed_by_entry_has_no_label_that_date():
    data = flat_dataset({"A": 10_000, "B": 10_000}, count=30)
    bars = tuple(b for b in data.bars if b.instrument_id != "B" or b.session >= data.sessions[20])
    market = MarketIndex(data.model_copy(update={"bars": bars}))
    rows = build_labels(market, data.sessions[4])
    assert {r.instrument_id for r in rows} == {"A"}
