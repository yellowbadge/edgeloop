"""momentum-trend-v1: a fixed, transparent rule. It is a baseline, not a claim of skill."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from trader.domain import Action
from trader.features.build import Features
from trader.scout.eligibility import Eligibility, reason_not_eligible, regime_on


class StrategyConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = "momentum-trend-v1"
    max_names: int = Field(default=10, gt=0)
    hold_rank: int = Field(default=20, gt=0)
    target_weight: float = Field(default=0.10, gt=0, le=1)
    max_vol: float = 0.60
    cash_buffer: float = Field(default=0.01, ge=0, lt=1)
    rebalance_band: float = Field(default=0.01, ge=0, lt=1)  # ignore drift smaller than this share of NAV
    eligibility: Eligibility = Eligibility()


@dataclass(frozen=True)
class Signal:
    instrument_id: str
    action: Action
    reason_code: str
    target_shares: int
    rank: int | None
    detail: dict[str, Any]


def decide(
    features: dict[str, Features | None],
    members: list[str],
    positions: dict[str, int],
    nav_paise: int,
    config: StrategyConfig,
) -> list[Signal]:
    """One signal for every member and every held instrument."""
    excluded: dict[str, str] = {}
    eligible: dict[str, Features] = {}
    for iid in sorted(set(members) | set(positions)):
        item = features.get(iid)
        reason = reason_not_eligible(item, config.eligibility) if iid in members else "NOT_IN_UNIVERSE"
        if reason is None and item is not None:
            eligible[iid] = item
        else:
            excluded[iid] = reason or "NO_CURRENT_BAR"

    passing = [i for i, f in eligible.items() if f.trend_100 > 0 and f.vol_60 <= config.max_vol]
    ranked = sorted(passing, key=lambda i: (-eligible[i].mom_126_5, i))
    rank = {iid: n for n, iid in enumerate(ranked, start=1)}
    risk_on = regime_on(list(eligible.values()))

    keep = [i for i in ranked if i in positions and rank[i] <= config.hold_rank][: config.max_names]
    entries = [i for i in ranked if i not in positions][: max(config.max_names - len(keep), 0)]
    chosen = set(keep) | (set(entries) if risk_on else set())

    signals: list[Signal] = []
    for iid in sorted(set(members) | set(positions)):
        held = positions.get(iid, 0)
        item = features.get(iid)
        detail: dict[str, Any] = {"rank": rank.get(iid), "regime_on": risk_on}
        if item is not None:
            for name in ("mom_126_5", "trend_100", "vol_60"):
                value = getattr(item, name)
                detail[name] = value if math.isfinite(value) else None  # missing stays missing

        def emit(
            action: Action, reason: str, target: int, iid: str = iid, detail: dict[str, Any] = detail
        ) -> None:
            signals.append(Signal(iid, action, reason, target, rank.get(iid), detail))

        if iid in excluded and iid in members:
            # Cannot judge a name without trustworthy data: leave any holding alone.
            emit(Action.BLOCKED, excluded[iid], held)
        elif iid not in chosen:
            if held:
                reason = (
                    "NOT_IN_UNIVERSE"
                    if iid in excluded
                    else ("RANK_OR_CAPACITY" if iid in rank else "FAILED_FILTER")
                )
                emit(Action.EXIT, reason, 0)
            else:
                reason = (
                    "REGIME_OFF" if iid in entries else "BELOW_CUTOFF" if iid in rank else "FAILED_FILTER"
                )
                emit(Action.HOLD, reason, 0)
        else:
            value = config.target_weight * nav_paise * (1 - config.cash_buffer)
            target = int(value // eligible[iid].last_close_paise)
            gap = (target - held) * eligible[iid].last_close_paise
            if held and abs(gap) <= config.rebalance_band * nav_paise:
                emit(Action.HOLD, "WITHIN_BAND", held)
            elif target > held:
                if held and not risk_on:
                    emit(Action.HOLD, "REGIME_OFF", held)
                else:
                    emit(Action.BUY, "ENTRY" if not held else "INCREASE", target)
            elif target < held:
                emit(Action.REDUCE if target else Action.EXIT, "ABOVE_TARGET", target)
            else:
                emit(Action.HOLD, "AT_TARGET", held)
    return signals
