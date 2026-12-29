"""Append-only model/version registry (M3-04).

Every row is immutable once written (see migration 0003's triggers) and carries the hashes needed
to reproduce it: the dataset snapshot, the feature manifest, the split, the training configuration
and the source revision. `load()` recomputes the artifact's hash before touching its contents and
refuses a mismatch -- and never deserializes anything executable: a Ridge model is its coefficients
as plain JSON numbers, and a LightGBM model is `Booster.model_to_string()`'s plain text, not a
pickle. Nothing reconstructed here can place an order, change a risk policy, or alter an active
strategy; this is storage for research artifacts only.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

import numpy as np
from sklearn.linear_model import Ridge
from sqlalchemy import Connection, insert, select

from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.learning.models import FEATURE_MANIFEST, LightGBMQuantileForecaster, RidgeForecaster

Kind = Literal["no_skill", "rule_based", "ridge", "lightgbm_quantile"]


class ArtifactIntegrityError(Exception):
    """The stored artifact's hash no longer matches its text."""


def _serialize(kind: Kind, model: object) -> tuple[str, str]:
    """Returns (artifact_format, artifact_text). Never pickle, never joblib."""
    if kind in ("no_skill", "rule_based"):
        return "none", ""
    if kind == "ridge":
        assert isinstance(model, RidgeForecaster)
        inner = model._model
        if inner is None:
            raise ValueError("fit() must be called before registering a ridge model")
        payload = {"alpha": model.alpha, "coef": list(inner.coef_), "intercept": float(inner.intercept_)}
        return "json", canonical(payload)
    if kind == "lightgbm_quantile":
        assert isinstance(model, LightGBMQuantileForecaster)
        models = model._models
        if models is None:
            raise ValueError("fit() must be called before registering a lightgbm model")
        # `models` holds freshly-fitted `LGBMRegressor`s here (never a registry-restored
        # `_BoosterPredictor`, which this function is never called with), so `.booster_` exists.
        texts = {str(q): cast(Any, m).booster_.model_to_string() for q, m in models.items()}
        return "lightgbm_text", canonical(texts)
    raise ValueError(f"unknown model kind: {kind}")


def register(
    connection: Connection,
    *,
    kind: Kind,
    dataset_snapshot_id: str,
    feature_manifest: tuple[str, ...] = FEATURE_MANIFEST,
    split: dict[str, Any],
    config: dict[str, Any],
    source_revision: str,
    model: object,
    metrics: dict[str, Any],
) -> str:
    artifact_format, artifact_text = _serialize(kind, model)
    version_id = str(uuid.uuid4())
    connection.execute(
        insert(t.model_versions).values(
            id=version_id,
            kind=kind,
            dataset_snapshot_id=dataset_snapshot_id,
            feature_manifest_hash=sha256(canonical(feature_manifest).encode()),
            split_hash=sha256(canonical(split).encode()),
            config_json=canonical(config),
            config_hash=sha256(canonical(config).encode()),
            source_revision=source_revision,
            artifact_format=artifact_format,
            artifact_text=artifact_text,
            artifact_hash=sha256(artifact_text.encode()),
            metrics_json=canonical(metrics),
            metrics_hash=sha256(canonical(metrics).encode()),
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    return version_id


def load(connection: Connection, version_id: str) -> object:
    """Validates the artifact's hash before deserializing anything from it."""
    row = (
        connection.execute(select(t.model_versions).where(t.model_versions.c.id == version_id))
        .mappings()
        .one()
    )
    if sha256(row["artifact_text"].encode()) != row["artifact_hash"]:
        raise ArtifactIntegrityError(f"model_versions.{version_id}: artifact hash mismatch")
    kind, text = row["kind"], row["artifact_text"]
    if kind == "no_skill" or kind == "rule_based":
        return {"no_skill": _NoSkill, "rule_based": _RuleBased}[kind]()
    if kind == "ridge":
        payload = json.loads(text)
        inner = Ridge(alpha=payload["alpha"])
        inner.coef_ = np.array(payload["coef"])
        inner.intercept_ = payload["intercept"]
        ridge = RidgeForecaster(alpha=payload["alpha"])
        ridge._model = inner
        return ridge
    if kind == "lightgbm_quantile":
        from lightgbm import Booster

        texts = json.loads(text)
        quantile = LightGBMQuantileForecaster()
        quantile._models = {float(q): _BoosterPredictor(Booster(model_str=t)) for q, t in texts.items()}
        return quantile
    raise ValueError(f"unknown model kind in registry row: {kind}")


class _BoosterPredictor:
    """Wraps a safely-reconstructed `Booster` with the `.predict` surface `LightGBMQuantileForecaster`
    expects from an `LGBMRegressor`, without ever going through `LGBMRegressor` (and its pickle path)."""

    def __init__(self, booster: Any) -> None:
        self._booster = booster

    def predict(self, x: Any) -> Any:
        return self._booster.predict(x)


class _NoSkill:
    def predict(self, rows: Any) -> list[float]:
        return [0.0 for _ in rows]


class _RuleBased:
    def predict(self, rows: Any) -> list[float]:
        from trader.learning.models import rule_based

        return rule_based(rows)
