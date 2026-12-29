"""Eligibility rules with a reason code for every exclusion."""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from trader.features.build import Features


class Eligibility(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    min_history: int = 252
    min_price_paise: int = 2_000
    min_adv20_paise: int = 5_000_000_000  # ₹5 crore median daily traded value
    max_move: float = 0.35


def reason_not_eligible(features: Features | None, rules: Eligibility) -> str | None:
    if features is None:
        return "NO_CURRENT_BAR"
    if features.history < rules.min_history:
        return "INSUFFICIENT_HISTORY"
    if features.missing_recent:
        return "MISSING_RECENT_BARS"
    if features.max_abs_move_5 > rules.max_move:
        return "UNEXPLAINED_JUMP"
    if features.last_close_paise < rules.min_price_paise:
        return "PRICE_TOO_LOW"
    if features.adv20_paise < rules.min_adv20_paise:
        return "ILLIQUID"
    return None


def regime_on(eligible: Sequence[Features]) -> bool:
    """Equal-weight index of eligible names above its 100-session mean."""
    paths = [f.path_100 for f in eligible if len(f.path_100) == 100]
    if not paths:
        return False
    index = [statistics.fmean(column) for column in zip(*paths, strict=True)]
    return index[-1] > statistics.fmean(index)
