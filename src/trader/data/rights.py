"""Deny-by-default data rights. A derivative gets the intersection of its sources' rights."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from trader.errors import RightsDenied


class Purpose(StrEnum):
    INGEST = "ingest"
    PERSIST = "persist"
    RESEARCH = "research"
    TRAIN = "train"
    SIMULATE = "simulate"
    VALIDATE = "validate"
    EXPORT_LOCAL = "export_local"
    PUBLISH = "publish"
    THIRD_PARTY = "third_party_process"


ALL = frozenset(Purpose)
PRIVATE = ALL - {Purpose.PUBLISH, Purpose.THIRD_PARTY}
MAX_POLICY_AGE = timedelta(days=90)


@dataclass(frozen=True)
class Rights:
    policy_id: str
    provider_id: str
    allowed: frozenset[Purpose]
    checked_at: date | None  # None: no external terms to re-check (our own synthetic data)
    reviewed: bool = True
    expires_on: date | None = None

    def require(self, purpose: Purpose, today: date) -> None:
        if not self.reviewed:
            raise RightsDenied(f"{self.policy_id}: policy not reviewed")
        if self.expires_on is not None and today > self.expires_on:
            raise RightsDenied(f"{self.policy_id}: rights expired on {self.expires_on}")
        if purpose is Purpose.INGEST and self.checked_at and today - self.checked_at > MAX_POLICY_AGE:
            raise RightsDenied(f"{self.policy_id}: terms last checked {self.checked_at}; re-check them")
        if purpose not in self.allowed:
            raise RightsDenied(f"{self.policy_id}: purpose '{purpose}' is not permitted")


SYNTHETIC = Rights("synthetic-v1", "synthetic", ALL, None)
# Ceiling for user imports. A manifest can only narrow it.
USER_IMPORT_CEILING = Rights("user-import-v1", "user-import", PRIVATE, None)


def combine(sources: Iterable[Rights]) -> Rights:
    items = list(sources)
    if not items:
        raise RightsDenied("no source rights: lineage is unknown")
    allowed = ALL
    for item in items:
        allowed &= item.allowed
    expiries = [r.expires_on for r in items if r.expires_on]
    checks = [r.checked_at for r in items if r.checked_at]
    return Rights(
        "+".join(sorted({r.policy_id for r in items})),
        "+".join(sorted({r.provider_id for r in items})),
        allowed,
        min(checks) if checks else None,
        all(r.reviewed for r in items),
        min(expiries) if expiries else None,
    )
