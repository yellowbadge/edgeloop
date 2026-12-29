"""Core value types. Money is integer paise, quantities are integer shares, times are aware UTC."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# NSE cash session in UTC: 09:15 IST open, 15:30 IST close.
MARKET_CLOSE_UTC = time(10, 0, tzinfo=UTC)
# Decisions use only records available by 18:00 IST on the decision session.
DECISION_CUTOFF_UTC = time(12, 30, tzinfo=UTC)


def cutoff_for(session: date) -> datetime:
    return datetime.combine(session, DECISION_CUTOFF_UTC)


class DataKind(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    IMPORTED = "IMPORTED"


class Action(StrEnum):
    BUY = "BUY"
    REDUCE = "REDUCE"
    EXIT = "EXIT"
    HOLD = "HOLD"
    BLOCKED = "BLOCKED"


class ActionType(StrEnum):
    SPLIT = "split"
    BONUS = "bonus"
    DIVIDEND = "dividend"
    DELISTING = "delisting"


class TimestampProvenance(StrEnum):
    """What `available_at` is actually backed by, declared per record rather than assumed.

    `available_at` itself stays the one field everything downstream (cutoff filtering, decisions,
    validation) reads -- this enum and its companion fields below are provenance metadata about that
    value, not a replacement for it. Default is SOURCE_DECLARED: today's existing behavior for every
    record already in a snapshot (synthetic generation, attested user imports), unchanged.
    """

    ANNOUNCED = "announced"
    """`available_at` is a genuinely independent, first-public-knowledge timestamp (e.g. an exchange
    filing or circular's own publication time), distinct from the action's effective/ex-date."""
    DERIVED = "derived"
    """`available_at` is computed from the effective/ex-date plus a declared, documented `lag_model`
    (e.g. "record date + 1 session") -- allowed, but the model must be stated, never silent."""
    SOURCE_DECLARED = "source_declared"
    """`available_at` is whatever the source/provider states, not independently verified against a
    true announcement timestamp. The default; matches every provider shipped so far -- including
    `SyntheticProvider` and `FileProvider`, neither of which claims real-world provenance at all.
    **This value is a statement of "unverified," not a statement of "trustworthy."** It exists so
    ingestion is not blocked on a question no current provider can answer, not to imply that a
    real-data feed declaring it has actually had its timestamps independently checked against a
    genuine announcement. A real, licensed provider should declare ANNOUNCED or DERIVED instead,
    with the evidence those require -- SOURCE_DECLARED is the honest fallback when that evidence
    genuinely isn't available, not a license to skip asking the question."""
    RETRIEVAL_ONLY = "retrieval_only"
    """No genuine historical timestamp is known at all; only EdgeLoop's own retrieval time exists.
    Retrieval time is never proof of historical availability -- see `validate()`'s fail-closed rule."""


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Instrument(_Record):
    id: str
    symbol: str
    exchange: str = "NSE"
    isin: str | None = None
    sector: str = "UNKNOWN"
    active_from: date
    active_to: date | None = None


class Bar(_Record):
    """One daily observation of raw (unadjusted) prices."""

    instrument_id: str
    session: date
    available_at: AwareDatetime
    open: int | None = Field(default=None, gt=0)
    high: int = Field(gt=0)
    low: int = Field(gt=0)
    close: int = Field(gt=0)
    volume: int = Field(ge=0)
    halted: bool = False
    # Audit only -- when EdgeLoop's own ingestion pipeline captured this row. Never a substitute for
    # `available_at`; a late backfill's retrieval time says nothing about historical availability.
    retrieved_at: AwareDatetime | None = None


class CorporateAction(_Record):
    """`ratio_num/ratio_den` is shares held after per share before (2/1 for a 2-for-1 split)."""

    action_id: str
    instrument_id: str
    type: ActionType
    ex_date: date
    available_at: AwareDatetime
    ratio_num: int = Field(default=1, gt=0)
    ratio_den: int = Field(default=1, gt=0)
    cash_paise: int = Field(default=0, ge=0)  # dividend per share, or delisting recovery per share
    payment_date: date | None = None
    provenance: TimestampProvenance = TimestampProvenance.SOURCE_DECLARED
    # The genuine first-public-knowledge timestamp, if independently known -- distinct from `ex_date`
    # (the action's own effective date) and from `available_at` (what the system actually uses).
    announced_at: AwareDatetime | None = None
    # Audit only -- when EdgeLoop's own ingestion pipeline captured this row. Never a substitute for
    # `available_at`; see TimestampProvenance.RETRIEVAL_ONLY.
    retrieved_at: AwareDatetime | None = None
    # Required and must be stated when provenance is DERIVED; documents how available_at was computed
    # from ex_date (e.g. "record date + 1 session"), so a derivation is never silent.
    lag_model: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> CorporateAction:
        if self.type is ActionType.DIVIDEND:
            if self.payment_date is None or self.payment_date < self.ex_date or self.cash_paise <= 0:
                raise ValueError("dividend needs cash_paise > 0 and payment_date >= ex_date")
        return self


class MembershipEvent(_Record):
    instrument_id: str
    change: str = Field(pattern="^(add|remove)$")
    effective_date: date
    available_at: AwareDatetime
    provenance: TimestampProvenance = TimestampProvenance.SOURCE_DECLARED
    # The genuine first-public-knowledge timestamp, if independently known -- distinct from
    # `effective_date` (when the membership change itself takes effect).
    announced_at: AwareDatetime | None = None
    # Audit only -- see Bar.retrieved_at and TimestampProvenance.RETRIEVAL_ONLY.
    retrieved_at: AwareDatetime | None = None
    # Required and must be stated when provenance is DERIVED.
    lag_model: str | None = None


class Dataset(_Record):
    kind: DataKind
    provider_id: str
    sessions: tuple[date, ...]
    instruments: tuple[Instrument, ...]
    bars: tuple[Bar, ...]
    actions: tuple[CorporateAction, ...] = ()
    membership: tuple[MembershipEvent, ...] = ()
