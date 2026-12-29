"""Verdict from predeclared gates. Real evaluation stays disabled until a human approves the values."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from trader.data.snapshot import canonical, sha256
from trader.domain import DataKind
from trader.errors import GatesNotApproved

Verdict = Literal["PASSED", "REJECTED", "INCONCLUSIVE"]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(_Section):
    min_oos_years: float
    min_matured_decisions: int


class Guardrails(_Section):
    max_drawdown_worsening_pp: float
    max_turnover_ratio: float
    min_stressed_excess_return_pct: float


class Improvement(_Section):
    one_sided_confidence: float
    materiality_margin_pct: float
    min_point_estimate_pct: float


@dataclass(frozen=True)
class Gates:
    evidence: Evidence
    guardrails: Guardrails
    improvement: Improvement
    synthetic_only: bool


@dataclass(frozen=True)
class Metrics:
    data_kind: DataKind
    leakage_findings: int
    risk_violations: int
    reproduced: bool
    oos_years: float
    matured_decisions: int
    drawdown_worsening_pp: float
    turnover_ratio: float
    stressed_excess_return_pct: float
    excess_return_pct: float
    excess_lower_bound_pct: float  # at the gate's confidence, after multiple-testing adjustment


def load_gates(path: Path) -> Gates:
    raw = yaml.safe_load(path.read_text())
    synthetic_only = bool(raw.get("synthetic_only", False))
    if not synthetic_only and raw.get("approved_by") is None:
        raise GatesNotApproved("evaluation gates have no human approval")
    sections = {name: raw.get(name) or {} for name in ("evidence", "guardrails", "improvement")}
    if any(not v or None in v.values() for v in sections.values()):
        raise GatesNotApproved("one or more gate values are unset")
    return Gates(
        Evidence(**sections["evidence"]),
        Guardrails(**sections["guardrails"]),
        Improvement(**sections["improvement"]),
        synthetic_only,
    )


def gates_hash(gates: Gates) -> str:
    """Binds a trial's registration to the exact evaluation-config values its window was promised
    to be judged against -- registered once, before any result exists, and compared again at
    `evaluate_generation` time (`trader.orchestration.integrity.verify_reproducibility`) so a
    generation cannot be registered under one gates file and quietly judged against another."""
    return sha256(
        canonical(
            {
                "evidence": gates.evidence.model_dump(),
                "guardrails": gates.guardrails.model_dump(),
                "improvement": gates.improvement.model_dump(),
                "synthetic_only": gates.synthetic_only,
            }
        ).encode()
    )


_NUMERIC_METRICS_FIELDS = (
    "oos_years",
    "drawdown_worsening_pp",
    "turnover_ratio",
    "stressed_excess_return_pct",
    "excess_return_pct",
    "excess_lower_bound_pct",
)


def _non_finite_fields(metrics: Metrics) -> list[str]:
    """Fail closed rather than silently pass: `nan > x` and `nan < x` are both `False` in Python, so
    a non-finite metric (e.g. `turnover_ratio` when the champion itself never traded) would clear
    every guardrail comparison below by accident, never flagged. Every numeric field a gate reads is
    checked once, up front, as an integrity matter -- a missing or non-finite metric means the
    computation itself could not be trusted, not that the candidate happened to pass."""
    return [name for name in _NUMERIC_METRICS_FIELDS if not math.isfinite(getattr(metrics, name))]


def evaluate(metrics: Metrics, gates: Gates) -> tuple[Verdict, list[str]]:
    """Gates in order: integrity, evidence, guardrails, improvement. Returns failed gate names."""
    if gates.synthetic_only and metrics.data_kind is not DataKind.SYNTHETIC:
        raise GatesNotApproved("synthetic test gates cannot judge real data")
    invalid = _non_finite_fields(metrics)
    if invalid:
        return "REJECTED", [f"invalid_metrics:{name}" for name in invalid]
    integrity = [
        name
        for name, failed in (
            ("leakage", metrics.leakage_findings > 0),
            ("risk_violations", metrics.risk_violations > 0),
            ("reproduction", not metrics.reproduced),
        )
        if failed
    ]
    if integrity:
        return "REJECTED", integrity
    evidence = [
        name
        for name, failed in (
            ("min_oos_years", metrics.oos_years < gates.evidence.min_oos_years),
            ("min_matured_decisions", metrics.matured_decisions < gates.evidence.min_matured_decisions),
        )
        if failed
    ]
    if evidence:
        return "INCONCLUSIVE", evidence
    guard = gates.guardrails
    breached = [
        name
        for name, failed in (
            ("max_drawdown_worsening_pp", metrics.drawdown_worsening_pp > guard.max_drawdown_worsening_pp),
            ("max_turnover_ratio", metrics.turnover_ratio > guard.max_turnover_ratio),
            (
                "min_stressed_excess_return_pct",
                metrics.stressed_excess_return_pct < guard.min_stressed_excess_return_pct,
            ),
        )
        if failed
    ]
    if breached:
        return "REJECTED", breached
    target = gates.improvement
    weak = [
        name
        for name, failed in (
            ("materiality_margin_pct", not metrics.excess_lower_bound_pct > target.materiality_margin_pct),
            ("min_point_estimate_pct", metrics.excess_return_pct < target.min_point_estimate_pct),
        )
        if failed
    ]
    return ("INCONCLUSIVE", weak) if weak else ("PASSED", [])
