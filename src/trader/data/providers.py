"""Provider contract. M1 ships synthetic and authorised local files; neither touches the network."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import polars as pl
from pydantic import BaseModel, ConfigDict

from trader.data import synthetic
from trader.data.rights import SYNTHETIC, USER_IMPORT_CEILING, Purpose, Rights
from trader.domain import Bar, CorporateAction, DataKind, Dataset, Instrument, MembershipEvent
from trader.errors import RightsDenied, ValidationFailed

MAX_FILE_BYTES = 200_000_000
# Sources whose published terms forbid storage or simulation. See docs/DATA_RIGHTS.md.
_PROHIBITED_SOURCES = ("nseindia",)


@dataclass(frozen=True)
class Capabilities:
    network: bool
    needs_credentials: bool
    point_in_time_universe: bool
    corporate_actions: bool


class DataProvider(Protocol):
    id: str
    capabilities: Capabilities

    def load(self) -> tuple[Dataset, Rights, dict[str, Any]]:
        """Return data, its effective rights, and source metadata for the manifest."""
        ...


@dataclass
class SyntheticProvider:
    seed: int = 7
    n_instruments: int = 16
    n_sessions: int = 500
    id: str = "synthetic"
    capabilities: Capabilities = Capabilities(False, False, True, True)

    def load(self) -> tuple[Dataset, Rights, dict[str, Any]]:
        data = synthetic.generate(self.seed, n_instruments=self.n_instruments, n_sessions=self.n_sessions)
        return data, SYNTHETIC, {"generator": synthetic.GENERATOR_VERSION, "seed": self.seed}


class ImportManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    license_ref: str
    rights_holder: str
    permitted_purposes: list[Purpose]
    acquisition_date: date
    coverage: str
    expires_on: date | None = None
    attestation: bool


def _paise(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    scaled = Decimal(value) * 100
    if scaled != scaled.to_integral_value():
        raise ValueError(f"price {value} has more than two decimal places")
    return int(scaled)


@dataclass
class FileProvider:
    """A directory holding rights.json plus instruments, calendar, bars (and optional actions, membership)
    as .csv or .parquet. Prices are in rupees; timestamps are ISO-8601 with an offset."""

    directory: Path
    id: str = "user-import"
    capabilities: Capabilities = Capabilities(False, False, False, True)

    def _table(self, name: str, required: bool) -> list[dict[str, str | None]]:
        for suffix in (".csv", ".parquet"):
            path = self.directory / f"{name}{suffix}"
            if not path.exists():
                continue
            if path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
                raise ValidationFailed(f"{path.name}: symlink or larger than {MAX_FILE_BYTES} bytes")
            if suffix == ".csv":
                frame = pl.read_csv(path, infer_schema=False)
            else:
                frame = pl.read_parquet(path).select(pl.all().cast(pl.Utf8))
            return frame.to_dicts()
        if required:
            raise ValidationFailed(f"missing {name}.csv or {name}.parquet")
        return []

    def load(self) -> tuple[Dataset, Rights, dict[str, Any]]:
        try:
            manifest = ImportManifest.model_validate_json((self.directory / "rights.json").read_text())
        except (OSError, ValueError) as error:
            raise RightsDenied(f"a valid rights.json is required: {error}") from error
        claimed = f"{manifest.source} {manifest.license_ref}".lower()
        if any(word in claimed for word in _PROHIBITED_SOURCES):
            raise RightsDenied("this source's terms forbid storage and simulation; import blocked")
        if not manifest.attestation:
            raise RightsDenied("the importer has not attested to these rights")
        rights = replace(
            USER_IMPORT_CEILING,
            expires_on=manifest.expires_on,
            allowed=USER_IMPORT_CEILING.allowed & frozenset(manifest.permitted_purposes),
        )
        rights.require(Purpose.INGEST, datetime.now(UTC).date())
        row_number, table = 0, ""
        try:

            def parse(name: str, required: bool, build: Any) -> tuple[Any, ...]:
                nonlocal row_number, table
                table, out = name, []
                for row_number, row in enumerate(self._table(name, required), start=2):  # noqa: B007
                    out.append(build({k: v for k, v in row.items() if v not in (None, "")}))
                return tuple(out)

            data = Dataset(
                kind=DataKind.IMPORTED,
                provider_id=self.id,
                sessions=tuple(sorted(parse("calendar", True, lambda r: date.fromisoformat(r["session"])))),
                instruments=parse("instruments", True, lambda r: Instrument.model_validate_strings(r)),
                bars=parse(
                    "bars",
                    True,
                    lambda r: Bar.model_validate_strings(
                        {**r, **{k: str(_paise(r[k])) for k in ("open", "high", "low", "close") if k in r}}
                    ),
                ),
                actions=parse(
                    "actions",
                    False,
                    lambda r: CorporateAction.model_validate_strings(
                        {
                            **{k: v for k, v in r.items() if k != "cash"},
                            **({"cash_paise": str(_paise(r["cash"]))} if "cash" in r else {}),
                        }
                    ),
                ),
                membership=parse("membership", False, lambda r: MembershipEvent.model_validate_strings(r)),
            )
        except (KeyError, ValueError, ArithmeticError) as error:
            raise ValidationFailed(f"{table} row {row_number}: {error}") from error
        source = json.loads(manifest.model_dump_json())
        return data, rights, source
