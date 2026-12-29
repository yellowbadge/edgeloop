from dataclasses import replace
from datetime import date

import pytest
from pydantic import ValidationError

from trader.domain import DataKind
from trader.errors import RiskPolicyError
from trader.execution.costs import Friction
from trader.risk.gate import Book, OpenOrder, Request, check
from trader.risk.policy import SYNTHETIC_POLICY, RiskPolicy, load_policy
from trader.risk.state import Command, RiskState, apply_command, escalate

POLICY = load_policy()
FRICTION = Friction()
NAV = 100_000_000  # Rs 10 lakh
PRICE = 10_000  # Rs 100
HUGE = 10**13
BOOK = Book(date(2026, 6, 1), RiskState.RUNNING, NAV, NAV, {}, {}, {"A": "S1", "B": "S1", "C": "S1"}, False)


def buy(iid="A", quantity=10_000, adv=HUGE, price=PRICE, eligible=True) -> Request:
    return Request(iid, "buy", quantity, price, adv, eligible)


def held(**holdings) -> Book:
    spent = sum(holdings.values()) * PRICE
    return replace(BOOK, cash_paise=NAV - spent, holdings=holdings, prices=dict.fromkeys(holdings, PRICE))


def verdict(request, book):
    return check(request, book, POLICY, FRICTION)


def test_position_cap_clips_to_ten_percent():
    result = verdict(buy(), BOOK)
    assert (result.approved, result.codes) == (1_000, ("POSITION_CAP",))


def test_sector_cap_counts_other_names_in_the_sector():
    result = verdict(buy("C"), held(A=1_000, B=1_000))  # 20% already in S1, 25% allowed
    assert (result.approved, result.codes) == (500, ("SECTOR_CAP",))


def test_open_orders_consume_the_caps():
    book = replace(BOOK, prices={"A": PRICE}, open_orders=(OpenOrder("A", "buy", 900, PRICE),))
    assert verdict(buy(), book).approved == 100
    full = replace(book, open_orders=(OpenOrder("A", "buy", 1_000, PRICE),))
    assert verdict(buy(), full) == verdict(buy(), full)
    assert verdict(buy(), full).approved == 0


def test_gross_cap_and_cash_floor():
    sectors = {f"N{i}": f"S{i}" for i in range(12)} | {"A": "SA"}
    book = replace(held(**{f"N{i}": 1_000 for i in range(9)}), sectors=sectors)  # 90% invested
    result = verdict(buy(), book)
    # 95% gross leaves 500 shares; the 5% cash floor after buffer and charges leaves fewer.
    assert 0 < result.approved < 500 and result.codes == ("CASH_FLOOR",)


def test_liquidity_cap():
    result = verdict(buy(adv=5_000_000), BOOK)  # 2% of Rs 50,000 = Rs 1,000
    assert (result.approved, result.codes) == (10, ("ADV_CLIP",))


@pytest.mark.parametrize(
    ("request_change", "book_change", "code"),
    [
        ({}, {"state": RiskState.PAUSED}, "STATE_PAUSED"),
        ({}, {"state": RiskState.RISK_REVIEW}, "STATE_RISK_REVIEW"),
        ({}, {"state": RiskState.HALTED}, "STATE_HALTED"),
        ({}, {"stale": True}, "STALE_DATA"),
        ({"price": None}, {}, "NO_PRICE"),
        ({"eligible": False}, {}, "NOT_ELIGIBLE"),
        ({"adv": None}, {}, "NO_LIQUIDITY_DATA"),
        ({"quantity": 0}, {}, "INVALID_ORDER"),
    ],
)
def test_buys_fail_closed(request_change, book_change, code):
    result = verdict(buy(**request_change), replace(BOOK, **book_change))
    assert (result.approved, result.codes) == (0, (code,))


@pytest.mark.parametrize("state", list(RiskState))
def test_sells_reduce_risk_in_every_state_but_never_oversell(state):
    book = replace(held(A=100), state=state, stale=True, open_orders=(OpenOrder("A", "sell", 60, PRICE),))
    result = verdict(Request("A", "sell", 100, None, None), book)
    assert (result.approved, result.codes) == (40, ("HOLDING_CAP",))
    assert verdict(Request("B", "sell", 1, None, None), book).codes == ("NOTHING_TO_SELL",)


def test_only_a_human_can_relax_the_state():
    assert escalate(RiskState.HALTED, RiskState.RISK_REVIEW) is RiskState.HALTED
    assert escalate(RiskState.RUNNING, RiskState.HALTED) is RiskState.HALTED
    with pytest.raises(RiskPolicyError, match="only a human"):
        apply_command(RiskState.HALTED, Command.RESET, "system:engine", "auto")
    with pytest.raises(RiskPolicyError, match="reason"):
        apply_command(RiskState.HALTED, Command.RESET, "human:x", " ")
    with pytest.raises(RiskPolicyError):  # a halt cannot be resumed directly
        apply_command(RiskState.HALTED, Command.RESUME, "human:x", "please")
    assert apply_command(RiskState.HALTED, Command.RESET, "human:x", "reviewed") is RiskState.RISK_REVIEW


def test_unapproved_or_synthetic_policies_cannot_judge_real_data():
    POLICY.require_usable(DataKind.SYNTHETIC)
    with pytest.raises(RiskPolicyError):
        POLICY.require_usable(DataKind.IMPORTED)
    proposed = load_policy(SYNTHETIC_POLICY.with_name("paper-v1.proposed.yaml"))
    for kind in DataKind:
        with pytest.raises(RiskPolicyError, match="approval"):
            proposed.require_usable(kind)


# D-09: a revised synthetic-only policy that separates the strategy's intended allocation target from
# the gate's hard cap. v1 is untouched above; this is about v2 and the field itself.
def test_a_target_position_pct_above_the_cap_is_rejected():
    with pytest.raises(ValidationError, match="target_position_pct"):
        RiskPolicy.model_validate(POLICY.model_dump() | {"target_position_pct": POLICY.max_position_pct + 1})


def test_target_position_pct_is_informational_and_never_binds_the_gate():
    # The same request, same book: a tighter target than the cap changes nothing the gate approves.
    loose = RiskPolicy.model_validate(POLICY.model_dump() | {"target_position_pct": None})
    tight = RiskPolicy.model_validate(POLICY.model_dump() | {"target_position_pct": 1})
    assert verdict(buy(), BOOK) == check(buy(), BOOK, loose, FRICTION) == check(buy(), BOOK, tight, FRICTION)


def test_v2_keeps_the_ten_percent_cap_but_lowers_the_target():
    v2 = load_policy(SYNTHETIC_POLICY.with_name("synthetic-test-v2.yaml"))
    assert v2.synthetic_only and v2.max_position_pct == 10 and v2.target_position_pct == 8
    assert v2.max_gross_pct == 90 and v2.min_cash_pct == 10  # tightened from v1's 95 / 5
    v2.require_usable(DataKind.SYNTHETIC)  # usable without approved_by while synthetic_only is true
    with pytest.raises(RiskPolicyError):
        v2.require_usable(DataKind.IMPORTED)
    # Same cap as v1 (10%), so the same request clips to the same share count.
    result = check(buy(), BOOK, v2, FRICTION)
    assert (result.approved, result.codes) == (1_000, ("POSITION_CAP",))
