"""Regression for a genuine, hand-built v1-schema snapshot -- not a v2 round trip. The 2026-12-28
point-in-time ingestion guardrail added `provenance`/`announced_at`/`retrieved_at`/`lag_model` fields
with defaults to `Bar`/`CorporateAction`/`MembershipEvent`. `load_snapshot` previously verified a
snapshot's content by re-dumping records reconstructed via *today's* Pydantic models -- which, for a
v1 snapshot missing those new keys, would silently gain them (filled with their defaults) before the
hash comparison, making a perfectly intact v1 snapshot fail its own integrity check. The fix verifies
content against the raw rows exactly as stored on disk, before any in-memory upgrade to the current
schema's defaults, so an old snapshot's own hash is never recomputed against fields it never had.

This file hand-builds a v1-shaped snapshot directory the way the pre-provenance writer actually would
have -- no provenance/announced_at/retrieved_at/lag_model keys anywhere -- rather than writing one
with today's code and merely reading it back, so a regression here would be caught even if write and
load drifted together."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from trader.data import snapshot
from trader.data.rights import SYNTHETIC
from trader.data.snapshot import canonical, load_snapshot, sha256
from trader.domain import TimestampProvenance
from trader.errors import IntegrityError


def _write_v1_snapshot(root: Path) -> Path:
    instruments = [
        {
            "id": "X", "symbol": "X", "exchange": "NSE", "isin": None, "sector": "UNKNOWN",
            "active_from": "2026-01-05", "active_to": None,
        },
    ]  # fmt: skip
    bars = [
        {
            "instrument_id": "X", "session": "2026-01-05", "available_at": "2026-01-05T10:05:00Z",
            "open": 10000, "high": 10000, "low": 10000, "close": 10000, "volume": 1000, "halted": False,
        },
    ]  # fmt: skip
    actions = [
        {
            "action_id": "a1", "instrument_id": "X", "type": "split", "ex_date": "2026-01-05",
            "available_at": "2026-01-05T10:05:00Z", "ratio_num": 2, "ratio_den": 1, "cash_paise": 0,
            "payment_date": None,
        },
    ]  # fmt: skip
    membership = [
        {
            "instrument_id": "X", "change": "add", "effective_date": "2026-01-05",
            "available_at": "2026-01-05T10:05:00Z",
        },
    ]  # fmt: skip
    tables = {
        "instruments": sorted(instruments, key=canonical),
        "bars": sorted(bars, key=canonical),
        "actions": sorted(actions, key=canonical),
        "membership": sorted(membership, key=canonical),
        "sessions": [{"session": "2026-01-05"}],
    }
    identity = {
        "schema_version": "1",
        "kind": "SYNTHETIC",
        "provider_id": "v1-contract-test",
        "rights": snapshot._rights_json(SYNTHETIC),
        "source": {"generator": "hand-built-v1-fixture"},
        "content": {name: sha256(canonical(rows).encode()) for name, rows in tables.items()},
    }
    snapshot_id = sha256(canonical(identity).encode())
    directory = root / snapshot_id
    directory.mkdir(parents=True)
    files = {}
    for name, rows in tables.items():
        path = directory / f"{name}.parquet"
        frame = pl.DataFrame(rows, infer_schema_length=None) if rows else pl.DataFrame({"_empty": []})
        frame.write_parquet(path)
        files[path.name] = sha256(path.read_bytes())
    manifest = {
        **identity,
        "snapshot_id": snapshot_id,
        "files": files,
        "row_counts": {name: len(rows) for name, rows in tables.items()},
        "as_of": "2026-01-05",
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return directory


def test_a_genuine_v1_snapshot_loads_with_its_identity_and_content_preserved(tmp_path):
    directory = _write_v1_snapshot(tmp_path)
    data, _rights, manifest = load_snapshot(directory)
    assert manifest["schema_version"] == "1"
    assert len(data.instruments) == 1 and data.instruments[0].id == "X"
    assert len(data.bars) == 1 and data.bars[0].close == 10000
    assert len(data.actions) == 1 and data.actions[0].ratio_num == 2
    assert len(data.membership) == 1
    # Upgraded in memory only *after* verification passed: new fields present with v2's own defaults,
    # never silently inferred as anything stronger than that.
    assert data.bars[0].retrieved_at is None
    assert data.actions[0].provenance is TimestampProvenance.SOURCE_DECLARED
    assert data.actions[0].announced_at is None
    assert data.membership[0].provenance is TimestampProvenance.SOURCE_DECLARED


def test_a_tampered_v1_snapshot_bar_is_rejected(tmp_path):
    directory = _write_v1_snapshot(tmp_path)
    frame = pl.read_parquet(directory / "bars.parquet").with_columns(pl.col("close") * 2)
    frame.write_parquet(directory / "bars.parquet")
    with pytest.raises(IntegrityError, match="bars"):
        load_snapshot(directory)


def test_an_unknown_schema_version_is_rejected(tmp_path):
    directory = _write_v1_snapshot(tmp_path)
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest["schema_version"] = "99"
    (directory / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(IntegrityError, match="schema_version"):
        load_snapshot(directory)
