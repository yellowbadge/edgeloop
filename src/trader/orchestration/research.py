"""M3 acceptance: a read-only research diagnostics report. Forecast quality only -- this never
touches a risk policy, an order, or an active strategy (tests/security/test_boundaries.py)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from sqlalchemy import select

from trader.data.universe import MarketIndex, decision_sessions
from trader.db import schema as t
from trader.features.build import Features, compute
from trader.learning.calibration import Diagnostics, evaluate
from trader.learning.labels import build_labels
from trader.learning.models import (
    FEATURE_MANIFEST,
    LightGBMQuantileForecaster,
    QuantileForecast,
    RidgeForecaster,
    no_skill,
    rule_based,
)
from trader.learning.splits import Split, chronological_split
from trader.orchestration.services import Services, code_hash
from trader.registry import register


@dataclass(frozen=True)
class ModelReport:
    kind: str
    version_id: str
    n_train: int
    n_test: int
    diagnostics: Diagnostics
    sample_forecast: list[dict[str, float]]  # first few test rows: q10/q50/q90/label, for the view


@dataclass(frozen=True)
class DiagnosticsReport:
    dataset_snapshot_id: str
    data_kind: str
    as_of: str
    code_hash: str
    feature_manifest: tuple[str, ...]
    split: dict[str, Any]
    models: list[ModelReport]


def _point_quantiles(predictions: list[float]) -> QuantileForecast:
    return QuantileForecast(q10=list(predictions), q50=list(predictions), q90=list(predictions))


def _gather(market: MarketIndex, decisions: tuple[date, ...]) -> tuple[list[Features], list[float]]:
    rows: list[Features] = []
    labels: list[float] = []
    for decision in sorted(decisions):
        for label_row in build_labels(market, decision):
            features = compute(market, label_row.instrument_id, decision)
            if features is None:
                continue
            rows.append(features)
            labels.append(label_row.label)
    return rows, labels


def _fit_all(
    train_rows: list[Features], train_labels: list[float], test_rows: list[Features], seed: int
) -> list[tuple[str, object, QuantileForecast]]:
    ridge = RidgeForecaster(seed=seed).fit(train_rows, train_labels)
    lgbm = LightGBMQuantileForecaster(seed=seed).fit(train_rows, train_labels)
    return [
        ("no_skill", None, _point_quantiles(no_skill(test_rows))),
        ("rule_based", None, _point_quantiles(rule_based(test_rows))),
        ("ridge", ridge, _point_quantiles(ridge.predict(test_rows))),
        ("lightgbm_quantile", lgbm, lgbm.predict(test_rows)),
    ]


def run_diagnostics(services: Services, prefix: str, seed: int = 0) -> DiagnosticsReport:
    """Fits every M3-02 model on the dataset's `train` split, scores it on the locked `test`
    split, and registers each as a new `model_versions` row. Nothing here is promoted or
    activated: these are research artifacts, read by the diagnostics report and nothing else."""
    snapshot_id, data, _ = services.load(prefix)
    market = MarketIndex(data)
    decisions = tuple(sorted(decision_sessions(data.sessions)))
    split: Split = chronological_split(data.sessions, decisions)

    train_rows, train_labels = _gather(market, split.train)
    test_rows, test_labels = _gather(market, split.test)
    split_summary = {
        "train": {"decisions": len(split.train), "rows": len(train_rows)},
        "tune": {"decisions": len(split.tune)},
        "test": {"decisions": len(split.test), "rows": len(test_rows)},
    }

    reports: list[ModelReport] = []
    with services.engine.begin() as connection:
        for kind, model, forecast in _fit_all(train_rows, train_labels, test_rows, seed):
            diagnostics = evaluate(forecast.q10, forecast.q50, forecast.q90, test_labels)
            version_id = register(
                connection,
                kind=kind,  # type: ignore[arg-type]
                dataset_snapshot_id=snapshot_id,
                split={"train": len(split.train), "tune": len(split.tune), "test": len(split.test)},
                config={"seed": seed},
                source_revision=code_hash(),
                model=model,
                metrics=asdict(diagnostics),
            )
            sample = [
                {
                    "q10": forecast.q10[i],
                    "q50": forecast.q50[i],
                    "q90": forecast.q90[i],
                    "label": test_labels[i],
                }
                for i in range(min(5, len(test_labels)))
            ]
            reports.append(
                ModelReport(
                    kind=kind,
                    version_id=version_id,
                    n_train=len(train_rows),
                    n_test=len(test_rows),
                    diagnostics=diagnostics,
                    sample_forecast=sample,
                )
            )

    return DiagnosticsReport(
        dataset_snapshot_id=snapshot_id,
        data_kind=data.kind.value,
        as_of=str(data.sessions[-1]),
        code_hash=code_hash(),
        feature_manifest=FEATURE_MANIFEST,
        split=split_summary,
        models=reports,
    )


def list_model_versions(services: Services, dataset_snapshot_id: str | None = None) -> list[dict[str, Any]]:
    """Pure read: every registered model version, newest first. Fits and registers nothing --
    that only happens via `run_diagnostics` (CLI `edgeloop research report`), never a GET route,
    so this view stays safe to call with no side effect, like every other API read in this app."""
    query = select(t.model_versions).order_by(t.model_versions.c.created_at.desc())
    if dataset_snapshot_id is not None:
        query = query.where(t.model_versions.c.dataset_snapshot_id == dataset_snapshot_id)
    with services.engine.connect() as connection:
        rows = [dict(r) for r in connection.execute(query).mappings()]
    for row in rows:
        for field in ("config_json", "metrics_json"):
            row[field] = json.loads(row[field])
        del row["artifact_text"]  # the view never needs the raw model text
    return rows
