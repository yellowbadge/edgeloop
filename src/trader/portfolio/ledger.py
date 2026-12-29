"""Append-only ledger. Cash, holdings and receivables are always projections of the entries."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from trader.errors import LedgerError


@dataclass(frozen=True)
class Entry:
    sequence: int
    session: date
    event_type: str
    instrument_id: str | None
    shares_delta: int
    cash_delta_paise: int
    receivable_delta_paise: int
    idempotency_key: str
    detail: dict[str, Any] = field(default_factory=dict)


class Ledger:
    def __init__(self) -> None:
        self._entries: list[Entry] = []
        self._keys: set[str] = set()
        self._cash = 0
        self._receivable = 0
        self._shares: dict[str, int] = {}

    @property
    def entries(self) -> tuple[Entry, ...]:
        return tuple(self._entries)

    @property
    def cash(self) -> int:
        return self._cash

    @property
    def receivable(self) -> int:
        return self._receivable

    def shares(self, instrument_id: str) -> int:
        return self._shares.get(instrument_id, 0)

    def positions(self) -> dict[str, int]:
        return {k: v for k, v in sorted(self._shares.items()) if v}

    def post(
        self,
        session: date,
        event_type: str,
        key: str,
        *,
        instrument_id: str | None = None,
        shares: int = 0,
        cash: int = 0,
        receivable: int = 0,
        detail: dict[str, Any] | None = None,
    ) -> bool:
        """Append once per key. Returns False for a replayed key (idempotent retry)."""
        if key in self._keys:
            return False
        if event_type != "opening" and not self._entries:
            raise LedgerError("ledger has no opening entry")
        if event_type == "opening" and self._entries:
            raise LedgerError("opening already written")
        if shares and instrument_id is None:
            raise LedgerError("share movement without an instrument")
        held = self.shares(instrument_id) + shares if instrument_id else 0
        if self._cash + cash < 0 or self._receivable + receivable < 0 or held < 0:
            raise LedgerError(f"{key}: entry would make cash, receivable or holding negative")
        self._entries.append(
            Entry(
                len(self._entries) + 1,
                session,
                event_type,
                instrument_id,
                shares,
                cash,
                receivable,
                key,
                detail or {},
            )
        )
        self._keys.add(key)
        self._cash += cash
        self._receivable += receivable
        if instrument_id and shares:
            self._shares[instrument_id] = held
        return True

    def reconcile(self) -> None:
        """Re-derive every balance from the entries and compare with the running totals."""
        shares: dict[str, int] = {}
        for entry in self._entries:
            if entry.instrument_id:
                shares[entry.instrument_id] = shares.get(entry.instrument_id, 0) + entry.shares_delta
        if (
            sum(e.cash_delta_paise for e in self._entries) != self._cash
            or sum(e.receivable_delta_paise for e in self._entries) != self._receivable
            or {k: v for k, v in shares.items() if v} != self.positions()
        ):
            raise LedgerError("ledger projection does not reconcile")
