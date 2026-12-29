"""Immutable snapshots: Parquet files plus a manifest whose hashes identify the content."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
from pydantic import BaseModel

from trader.data.rights import Purpose, Rights
from trader.domain import Bar, CorporateAction, DataKind, Dataset, Instrument, MembershipEvent
from trader.errors import IntegrityError

# v2: Bar/CorporateAction/MembershipEvent gained provenance/announced_at/retrieved_at/lag_model fields
# (point-in-time ingestion guardrail). Non-breaking for existing snapshots: load_snapshot recomputes
# the identity hash from each snapshot's own stored manifest, never from the current constant, so a
# v1 snapshot already on disk keeps its own schema_version and remains byte-identical and loadable.
SCHEMA_VERSION = "2"
_SUPPORTED_SCHEMA_VERSIONS = frozenset({"1", "2"})
_TABLES: dict[str, type[BaseModel]] = {
    "instruments": Instrument,
    "bars": Bar,
    "actions": CorporateAction,
    "membership": MembershipEvent,
}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rows(records: Sequence[BaseModel]) -> list[dict[str, Any]]:
    return sorted((r.model_dump(mode="json") for r in records), key=canonical)


def _rights_json(rights: Rights) -> dict[str, Any]:
    return {
        "policy_id": rights.policy_id,
        "provider_id": rights.provider_id,
        "allowed": sorted(rights.allowed),
        "reviewed": rights.reviewed,
        "checked_at": rights.checked_at.isoformat() if rights.checked_at else None,
        "expires_on": rights.expires_on.isoformat() if rights.expires_on else None,
    }


def rights_from_json(raw: dict[str, Any]) -> Rights:
    def day(value: str | None) -> date | None:
        return date.fromisoformat(value) if value else None

    return Rights(
        raw["policy_id"],
        raw["provider_id"],
        frozenset(Purpose(p) for p in raw["allowed"]),
        day(raw["checked_at"]),
        raw["reviewed"],
        day(raw["expires_on"]),
    )


def write_snapshot(
    root: Path, data: Dataset, rights: Rights, today: date, source: dict[str, Any] | None = None
) -> tuple[str, Path]:
    """Write atomically and return (snapshot_id, directory). Identical content gives the same id."""
    rights.require(Purpose.INGEST, today)
    rights.require(Purpose.PERSIST, today)
    tables = {name: _rows(getattr(data, name)) for name in _TABLES}
    tables["sessions"] = [{"session": s.isoformat()} for s in data.sessions]
    identity = {
        "schema_version": SCHEMA_VERSION,
        "kind": data.kind,
        "provider_id": data.provider_id,
        "rights": _rights_json(rights),
        "source": source or {},
        "content": {name: sha256(canonical(rows).encode()) for name, rows in tables.items()},
    }
    snapshot_id = sha256(canonical(identity).encode())
    final = root / snapshot_id
    if final.exists():
        load_snapshot(final)
        return snapshot_id, final
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(dir=root, prefix=".staging-"))
    try:
        files = {}
        for name, rows in tables.items():
            path = staging / f"{name}.parquet"
            # An empty table has no columns to infer; keep the file with a placeholder column.
            frame = pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame({"_empty": []})
            frame.write_parquet(path)
            files[path.name] = sha256(path.read_bytes())
        manifest = {
            **identity,
            "snapshot_id": snapshot_id,
            "files": files,
            "row_counts": {name: len(rows) for name, rows in tables.items()},
            "as_of": data.sessions[-1].isoformat(),
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
        staging.rename(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return snapshot_id, final


def read_manifest(directory: Path) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((directory / "manifest.json").read_text())
    return result


def load_snapshot(directory: Path) -> tuple[Dataset, Rights, dict[str, Any]]:
    """Load and verify file hashes, content hashes and the snapshot id.

    Content is verified against the RAW rows as stored on disk, at whatever schema version they were
    actually written with -- never against rows re-dumped from today's Pydantic models. A schema
    change (like v1 -> v2's new provenance fields) adds fields with defaults to those models, so
    re-dumping an upgraded-in-memory v1 row would silently gain keys the original write never had and
    its recomputed hash would no longer match -- exactly the failure this ordering avoids. Old rows
    are upgraded to the current schema's in-memory shape (defaults filling in whatever an older
    version never recorded) only *after* this verification passes, never before.
    """
    manifest = read_manifest(directory)
    if manifest["schema_version"] not in _SUPPORTED_SCHEMA_VERSIONS:
        raise IntegrityError(f"unsupported schema_version {manifest['schema_version']!r}")
    identity = {
        k: manifest[k] for k in ("schema_version", "kind", "provider_id", "rights", "source", "content")
    }
    if (
        sha256(canonical(identity).encode()) != manifest["snapshot_id"]
        or directory.name != manifest["snapshot_id"]
    ):
        raise IntegrityError("manifest does not match its snapshot id")
    records: dict[str, list[dict[str, Any]]] = {}
    for name in manifest["content"]:
        path = directory / f"{name}.parquet"
        if sha256(path.read_bytes()) != manifest["files"][path.name]:
            raise IntegrityError(f"{path.name} was modified")
        frame = pl.read_parquet(path)
        records[name] = [] if frame.columns == ["_empty"] else frame.to_dicts()
    for name, expected in manifest["content"].items():
        if sha256(canonical(records[name]).encode()) != expected:
            raise IntegrityError(f"content of {name} does not match the manifest")
    data = Dataset.model_validate(
        {
            "kind": DataKind(manifest["kind"]),
            "provider_id": manifest["provider_id"],
            "sessions": tuple(sorted(date.fromisoformat(r["session"]) for r in records["sessions"])),
            **{
                name: tuple(model.model_validate_json(canonical(r)) for r in records[name])
                for name, model in _TABLES.items()
            },
        }
    )
    return data, rights_from_json(manifest["rights"]), manifest
