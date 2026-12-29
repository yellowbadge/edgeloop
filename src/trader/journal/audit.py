"""Hash-chained audit events. Detects edits by bugs or casual tampering, not a determined file owner."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Connection, insert, select

from trader.data.snapshot import canonical, sha256
from trader.db.schema import audit_events
from trader.errors import IntegrityError

GENESIS = "0" * 64


def record(connection: Connection, event_type: str, actor: str, reason: str) -> None:
    last = connection.execute(
        select(audit_events.c.row_hash).order_by(audit_events.c.seq.desc()).limit(1)
    ).scalar()
    row = {
        "event_type": event_type,
        "actor": actor,
        "reason": reason,
        "at": datetime.now(UTC).isoformat(),
        "prev_hash": last or GENESIS,
    }
    connection.execute(insert(audit_events).values(**row, row_hash=sha256(canonical(row).encode())))


def verify_chain(connection: Connection) -> int:
    previous, count = GENESIS, 0
    for row in connection.execute(select(audit_events).order_by(audit_events.c.seq)).mappings():
        body = {k: row[k] for k in ("event_type", "actor", "reason", "at", "prev_hash")}
        if row["prev_hash"] != previous or sha256(canonical(body).encode()) != row["row_hash"]:
            raise IntegrityError(f"audit chain broken at seq {row['seq']}")
        previous, count = row["row_hash"], count + 1
    return count
