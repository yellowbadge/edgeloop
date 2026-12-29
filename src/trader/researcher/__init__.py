"""M4-02: a bounded hypothesis generator. Converts Critic findings into candidate `StrategyConfig`
changes -- never arbitrary generated code, never a new field, never a risk policy change.

Every hypothesis names exactly one field from `ALLOWED_FIELDS`, a bounded step, and the finding(s)
it responds to. Building the candidate goes through `StrategyConfig` itself (frozen, `extra="forbid"`,
with its own `Field` bounds), so an out-of-bounds or unknown-field edit fails before it can become an
experiment. This module never imports `risk`, `execution`, `paper` or `orchestration`: it has no way
to place an order, change a risk policy, or activate a strategy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from trader.critic import Finding
from trader.signals.baseline import StrategyConfig

Field_ = Literal["max_names", "hold_rank", "target_weight", "max_vol"]
ALLOWED_FIELDS: tuple[Field_, ...] = ("max_names", "hold_rank", "target_weight", "max_vol")


@dataclass(frozen=True)
class Hypothesis:
    weakness: str
    evidence: tuple[str, ...]  # finding ids
    field: Field_
    old_value: float
    new_value: float
    expected_improvement: str
    risks: str
    experiment_criteria: str

    def candidate(self, champion: StrategyConfig) -> StrategyConfig:
        return _try(champion, self.field, self.new_value)


class BoundsExceeded(Exception):
    """A proposed step would take `StrategyConfig` out of its own declared bounds."""


def _try(champion: StrategyConfig, field: Field_, new_value: float) -> StrategyConfig:
    """`model_copy(update=...)` does not re-run field validation in pydantic v2, so bounds would
    silently pass through it; `model_validate` on the full dict does validate every field again."""
    try:
        return StrategyConfig.model_validate({**champion.model_dump(), field: new_value})
    except ValidationError as error:
        raise BoundsExceeded(f"{field}={new_value} is out of bounds: {error}") from error


_STEP = {"max_names": 2, "hold_rank": 5, "target_weight": 0.02, "max_vol": 0.05}


def propose(
    findings: list[Finding], champion: StrategyConfig, *, max_candidates: int = 5
) -> list[Hypothesis]:
    """Deterministic given the same findings and champion. Stops at `max_candidates`; the caller
    (the experiment registry) separately enforces the per-generation trial budget."""
    candidates: list[Hypothesis] = []
    seen: set[tuple[Field_, float]] = set()

    def _add(
        field: Field_, direction: int, finding: Finding, weakness: str, improvement: str, risk: str
    ) -> None:
        if len(candidates) >= max_candidates:
            return
        old = getattr(champion, field)
        new = round(old + direction * _STEP[field], 6)
        if new <= 0 or (field, new) in seen:
            return
        try:
            _try(champion, field, new)
        except BoundsExceeded:
            return
        seen.add((field, new))
        candidates.append(
            Hypothesis(
                weakness,
                (finding.id,),
                field,
                old,
                new,
                improvement,
                risk,
                "D-08 synthetic-test gates (docs/EVALUATION_PROTOCOL.md): PASS requires evidence, "
                "guardrails and improvement all to clear; otherwise REJECTED or INCONCLUSIVE.",
            )
        )

    for finding in findings:
        if finding.category == "forecast_error" and finding.pattern:
            _add(
                "max_names",
                -1,
                finding,
                finding.observation,
                "fewer, higher-conviction names may reduce the share of traded decisions that "
                "move opposite to their action",
                "a tighter name limit also cuts diversification and can raise idiosyncratic risk",
            )
            _add(
                "hold_rank",
                -1,
                finding,
                finding.observation,
                "a stricter rank threshold may filter out the weaker-conviction trades this finding flags",
                "fewer eligible names can leave the strategy under-invested in a thin universe",
            )
        elif finding.category == "drawdown_concentration" and finding.pattern:
            _add(
                "target_weight",
                -1,
                finding,
                finding.observation,
                "a smaller per-name target may cut the frequency of the logged concentration drift",
                "a smaller target also caps the upside of the strategy's best-ranked names",
            )
        elif finding.category in ("missed_opportunity", "unjustified_no_trade") and finding.pattern:
            _add(
                "max_vol",
                1,
                finding,
                finding.observation,
                "a looser volatility filter may let the strategy act on some of the missed moves "
                "this finding flags",
                "a looser filter also admits noisier names the eligibility check was built to exclude",
            )
    return candidates
