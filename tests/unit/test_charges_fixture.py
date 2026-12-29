import json
from datetime import date
from pathlib import Path

import pytest

from trader.domain import DataKind
from trader.errors import ValidationFailed
from trader.execution.costs import CHARGES_VERSION, FEE_ACCURACY, Friction, charges, require_fee_scope

FIXTURE = json.loads((Path(__file__).parents[1] / "fixtures" / "charges-v2.json").read_text())


def test_fixture_matches_the_code_version():
    assert FIXTURE["version"] == CHARGES_VERSION


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["name"])
def test_charge_lines(case):
    friction = Friction(
        brokerage_bps=case.get("brokerage_bps", 0), dp_charge_paise=case.get("dp_charge_paise", 0)
    )
    day = date.fromisoformat(case["date"])
    assert charges(day, case["side"], case["notional"], friction) == case["lines"]


def test_unverified_fees_restrict_simulation_to_synthetic_data():
    assert FEE_ACCURACY == "unverified"
    require_fee_scope(DataKind.SYNTHETIC)
    with pytest.raises(ValidationFailed, match="FEE_ACCURACY_UNVERIFIED"):
        require_fee_scope(DataKind.IMPORTED)
