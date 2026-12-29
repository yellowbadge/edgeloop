"""Risk limits. Immutable, hashed into every paper run, and changeable only by editing a file a human owns."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from trader.data.snapshot import canonical, sha256
from trader.domain import DataKind
from trader.errors import RiskPolicyError

SYNTHETIC_POLICY = Path(__file__).resolve().parents[3] / "configs" / "risk" / "synthetic-test-v1.yaml"


class RiskPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    synthetic_only: bool
    approved_by: str | None = None
    # The normal, intended per-name weight a strategy should aim for. Informational only: the gate
    # never reads it, so it can never be what actually limits an order. `max_position_pct` below is the
    # one hard ceiling the gate enforces, independently of what any strategy is aiming for.
    target_position_pct: float | None = Field(default=None, gt=0, le=100)
    max_position_pct: float = Field(gt=0, le=100)
    max_sector_pct: float = Field(gt=0, le=100)
    max_gross_pct: float = Field(gt=0, le=100)  # long only, no leverage
    min_cash_pct: float = Field(ge=0, lt=100)
    max_adv_pct: float = Field(gt=0, le=100)
    max_participation_pct: float = Field(gt=0, le=100)
    cost_buffer_pct: float = Field(ge=0, le=20)
    max_open_gap_pct: float = Field(gt=0, le=100)
    max_daily_loss_pct: float = Field(gt=0, le=100)
    max_drawdown_pct: float = Field(gt=0, le=100)
    order_valid_sessions: int = Field(ge=1, le=20)
    review_on_halted_holding: bool = True

    @model_validator(mode="after")
    def _target_within_cap(self) -> RiskPolicy:
        if self.target_position_pct is not None and self.target_position_pct > self.max_position_pct:
            raise ValueError("target_position_pct cannot exceed max_position_pct")
        return self

    @property
    def hash(self) -> str:
        return sha256(canonical(self.model_dump()).encode())

    def require_usable(self, kind: DataKind) -> None:
        if self.synthetic_only:
            if kind is not DataKind.SYNTHETIC:
                raise RiskPolicyError(f"{self.id} is a synthetic test policy")
        elif not self.approved_by:
            raise RiskPolicyError(f"{self.id} has no human approval")


def load_policy(path: Path = SYNTHETIC_POLICY) -> RiskPolicy:
    return RiskPolicy.model_validate(yaml.safe_load(path.read_text()))
