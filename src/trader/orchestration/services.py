"""Application services. The CLI and API both go through this class; neither writes the database."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import insert, select

from trader.data.providers import DataProvider
from trader.data.rights import Purpose, Rights, combine
from trader.data.snapshot import (
    SCHEMA_VERSION,
    canonical,
    load_snapshot,
    rights_from_json,
    sha256,
    write_snapshot,
)
from trader.data.validation import Issue, validate
from trader.db import schema as t
from trader.db.engine import migrate, open_engine
from trader.domain import Dataset
from trader.errors import NotFound, RightsDenied, ValidationFailed
from trader.execution.costs import CHARGES_VERSION, Friction, require_fee_scope
from trader.journal import audit
from trader.orchestration.replay import ReplayResult, run_replay
from trader.signals.baseline import StrategyConfig

_ROOT = Path(__file__).resolve().parents[3]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def code_hash() -> str:
    package = Path(__file__).resolve().parents[1]
    parts = [f"{p.relative_to(package)}:{sha256(p.read_bytes())}" for p in sorted(package.rglob("*.py"))]
    return sha256("\n".join(parts).encode())


def env_hash() -> str:
    lock = _ROOT / "uv.lock"
    return sha256(lock.read_bytes()) if lock.exists() else "unknown"


def source_revision() -> str:
    """The exact git commit this process is running from, `-dirty` if the worktree has uncommitted
    changes -- stored on every registered trial so a verdict is traceable to the code that produced
    it (never left blank). `code_hash()` above is what actually gates reproduction (it is baked into
    every paper run's content-addressed id), so this is provenance for a human reading the trial
    log, not itself an equality check: the same commit can legitimately differ across two genuinely
    uncommitted local edits, which is exactly what `-dirty` flags."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=_ROOT, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=_ROOT, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
        return f"{commit}-dirty" if dirty else commit
    except (subprocess.SubprocessError, OSError, FileNotFoundError):
        return "unknown"


def load_strategy(path: Path | None) -> StrategyConfig:
    if path is None:
        return StrategyConfig()
    return StrategyConfig.model_validate(yaml.safe_load(path.read_text()))


class Services:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.engine = open_engine(data_dir / "edgeloop.db")
        migrate(self.engine)

    def _audit(self, event: str, reason: str) -> None:
        with self.engine.begin() as connection:
            audit.record(connection, event, "system:services", reason)

    def _require(self, rights: Rights, purpose: Purpose, what: str) -> None:
        try:
            rights.require(purpose, datetime.now(UTC).date())
        except RightsDenied as error:
            self._audit("rights_blocked", f"{what}: {error}")
            raise

    # datasets -------------------------------------------------------------
    def ingest(self, provider: DataProvider) -> tuple[str, list[Issue]]:
        try:
            data, rights, source = provider.load()
        except RightsDenied as error:
            self._audit("rights_blocked", f"{provider.id}: {error}")
            raise
        self._require(rights, Purpose.INGEST, provider.id)
        self._require(rights, Purpose.PERSIST, provider.id)
        issues = validate(data)
        errors = [i for i in issues if i.severity == "error"]
        if errors:
            self._audit("ingest_rejected", f"{provider.id}: {len(errors)} errors")
            shown = "; ".join(f"{i.code} {i.instrument_id} {i.session}".strip() for i in errors[:5])
            raise ValidationFailed(f"{len(errors)} errors, first: {shown}")
        snapshot_id, path = write_snapshot(
            self.data_dir / "snapshots", data, rights, datetime.now(UTC).date(), source
        )
        with self.engine.begin() as c:
            if not c.execute(select(t.snapshots.c.id).where(t.snapshots.c.id == snapshot_id)).first():
                policy = f"{rights.policy_id}:{sha256(canonical(sorted(rights.allowed)).encode())[:12]}"
                if not c.execute(select(t.providers).where(t.providers.c.id == data.provider_id)).first():
                    c.execute(insert(t.providers).values(id=data.provider_id))
                if not c.execute(
                    select(t.rights_policies.c.id).where(t.rights_policies.c.id == policy)
                ).first():
                    c.execute(
                        insert(t.rights_policies).values(
                            id=policy,
                            provider_id=data.provider_id,
                            permissions_json=canonical(sorted(rights.allowed)),
                            checked_at=str(rights.checked_at) if rights.checked_at else None,
                        )
                    )
                c.execute(
                    insert(t.snapshots).values(
                        id=snapshot_id,
                        provider_id=data.provider_id,
                        rights_policy_id=policy,
                        kind=data.kind,
                        as_of=str(data.sessions[-1]),
                        storage_path=str(path.relative_to(self.data_dir)),
                        schema_version=SCHEMA_VERSION,
                        validation_json=canonical([i.as_dict() for i in issues]),
                        created_at=_now(),
                    )
                )
                audit.record(c, "snapshot_created", "system:services", snapshot_id)
        return snapshot_id, issues

    def _resolve(self, table: Any, prefix: str) -> Any:
        if not prefix or not prefix.replace("-", "").isalnum():
            raise NotFound("invalid id")
        with self.engine.connect() as c:
            rows = c.execute(select(table).where(table.c.id.startswith(prefix)).limit(2)).mappings().all()
        if len(rows) != 1:
            raise NotFound(f"{len(rows)} records match '{prefix}'")
        return rows[0]

    def datasets(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(select(t.snapshots).order_by(t.snapshots.c.created_at.desc())).mappings().all()
        return [self._dataset_view(dict(r)) for r in rows]

    def _dataset_view(self, row: dict[str, Any]) -> dict[str, Any]:
        manifest = json.loads((self.data_dir / row["storage_path"] / "manifest.json").read_text())
        issues = json.loads(row.pop("validation_json"))
        row.pop("storage_path")
        return {
            **row,
            "row_counts": manifest["row_counts"],
            "allowed_purposes": manifest["rights"]["allowed"],
            "warning_counts": {
                code: sum(i["code"] == code for i in issues) for code in sorted({i["code"] for i in issues})
            },
        }

    def dataset(self, prefix: str) -> dict[str, Any]:
        return self._dataset_view(dict(self._resolve(t.snapshots, prefix)))

    def load(self, prefix: str) -> tuple[str, Dataset, Rights]:
        row = self._resolve(t.snapshots, prefix)
        data, rights, _ = load_snapshot(self.data_dir / row["storage_path"])
        return row["id"], data, rights

    def revalidate(self, prefix: str) -> list[Issue]:
        _, data, rights = self.load(prefix)
        self._require(rights, Purpose.RESEARCH, "validate")
        return validate(data)

    # runs -------------------------------------------------------------------
    def replay(
        self,
        prefix: str,
        config: StrategyConfig,
        starting_cash_paise: int = 100_000_000,
        friction: Friction | None = None,
    ) -> str:
        snapshot_id, data, rights = self.load(prefix)
        inherited = combine([rights])
        self._require(inherited, Purpose.RESEARCH, "replay")
        self._require(inherited, Purpose.SIMULATE, "replay")
        require_fee_scope(data.kind)
        friction = friction or Friction()
        result = run_replay(data, config, starting_cash_paise, friction)
        config_json = canonical(
            {
                "strategy": config.model_dump(),
                "starting_cash_paise": starting_cash_paise,
                "friction": friction.__dict__,
                "charges_version": CHARGES_VERSION,
            }
        )
        run_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            self._store(c, run_id, snapshot_id, config, config_json, result, inherited)
        return run_id

    def _store(
        self,
        c: Any,
        run_id: str,
        snapshot_id: str,
        config: StrategyConfig,
        config_json: str,
        result: ReplayResult,
        rights: Rights,
    ) -> None:
        c.execute(
            insert(t.runs).values(
                id=run_id,
                type="research",
                strategy_id=config.id,
                dataset_snapshot_id=snapshot_id,
                status="succeeded",
                code_hash=code_hash(),
                env_hash=env_hash(),
                config_hash=sha256(config_json.encode()),
                config_json=config_json,
                result_hash=result.result_hash,
                summary_json=canonical(result.summary()),
                created_at=_now(),
            )
        )
        c.execute(
            insert(t.lineage).values(
                artifact_id=run_id,
                source_snapshot_id=snapshot_id,
                inherited_rights_json=canonical(sorted(rights.allowed)),
            )
        )
        c.execute(
            insert(t.ledger_entries),
            [
                dict(
                    run_id=run_id,
                    sequence=e.sequence,
                    session=str(e.session),
                    event_type=e.event_type,
                    instrument_id=e.instrument_id,
                    shares_delta=e.shares_delta,
                    cash_delta_paise=e.cash_delta_paise,
                    receivable_delta_paise=e.receivable_delta_paise,
                    idempotency_key=e.idempotency_key,
                    detail_json=canonical(e.detail),
                )
                for e in result.ledger
            ],
        )
        c.execute(
            insert(t.portfolio_snapshots),
            [
                dict(
                    run_id=run_id,
                    session=str(v.session),
                    cash_paise=v.cash_paise,
                    receivable_paise=v.receivable_paise,
                    market_value_paise=v.market_value_paise,
                    nav_paise=v.nav_paise,
                    stale=int(v.stale),
                    holdings_json=canonical(v.holdings),
                )
                for v in result.valuations
            ],
        )
        if result.signals:
            c.execute(
                insert(t.signals),
                [
                    dict(
                        run_id=run_id,
                        instrument_id=s.instrument_id,
                        decision_session=str(d),
                        action=s.action,
                        reason_code=s.reason_code,
                        target_shares=s.target_shares,
                        detail_json=canonical(s.detail),
                    )
                    for d, s in result.signals
                ],
            )
        audit.record(c, "run_completed", "system:services", run_id)

    def _run_view(self, row: dict[str, Any]) -> dict[str, Any]:
        with self.engine.connect() as c:
            kind = c.execute(
                select(t.snapshots.c.kind).where(t.snapshots.c.id == row["dataset_snapshot_id"])
            ).scalar_one()
        row["summary"] = json.loads(row.pop("summary_json"))
        row["config"] = json.loads(row.pop("config_json"))
        return {**row, "data_kind": kind}

    def runs(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(select(t.runs).order_by(t.runs.c.created_at.desc())).mappings().all()
        return [self._run_view(dict(r)) for r in rows]

    def run(self, prefix: str) -> dict[str, Any]:
        return self._run_view(dict(self._resolve(t.runs, prefix)))

    def portfolio(self, prefix: str, cursor: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Newest first; `cursor` is the last session already received."""
        run_id = self._resolve(t.runs, prefix)["id"]
        table = t.portfolio_snapshots
        query = select(table).where(table.c.run_id == run_id)
        if cursor:
            query = query.where(table.c.session < date.fromisoformat(cursor).isoformat())
        with self.engine.connect() as c:
            rows = c.execute(query.order_by(table.c.session.desc()).limit(limit)).mappings().all()
        return [
            {
                **{k: v for k, v in r.items() if k not in ("run_id", "holdings_json", "stale")},
                "stale": bool(r["stale"]),
                "holdings": json.loads(r["holdings_json"]),
            }
            for r in rows
        ]

    def signals(self, prefix: str, session: str | None = None) -> list[dict[str, Any]]:
        """Signals for one decision session (default: the latest)."""
        run_id = self._resolve(t.runs, prefix)["id"]
        table = t.signals
        with self.engine.connect() as c:
            chosen = (
                session
                or c.execute(
                    select(table.c.decision_session)
                    .where(table.c.run_id == run_id)
                    .order_by(table.c.decision_session.desc())
                    .limit(1)
                ).scalar()
            )
            rows = (
                c.execute(
                    select(table)
                    .where(table.c.run_id == run_id, table.c.decision_session == chosen)
                    .order_by(table.c.instrument_id)
                )
                .mappings()
                .all()
            )
        return [
            {
                **{k: v for k, v in r.items() if k not in ("run_id", "detail_json")},
                "detail": json.loads(r["detail_json"]),
            }
            for r in rows
        ]

    def export_run(self, prefix: str, destination: Path) -> Path:
        run = self.run(prefix)
        with self.engine.connect() as c:
            sources = (
                c.execute(select(t.lineage.c.source_snapshot_id).where(t.lineage.c.artifact_id == run["id"]))
                .scalars()
                .all()
            )
        rights = combine(
            [rights_from_json(load_snapshot(self.data_dir / "snapshots" / s)[2]["rights"]) for s in sources]
        )
        self._require(rights, Purpose.EXPORT_LOCAL, "export")
        payload = {
            "label": f"{run['data_kind']} RESEARCH REPLAY - not investment performance",
            "run": run,
            "portfolio": self.portfolio(run["id"], limit=10_000),
        }
        destination.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str))
        self._audit("export", f"{run['id']} -> {destination.name}")
        return destination
