"""Synthetic contract tests for the point-in-time ingestion guardrail (2026-12-28).

`trader.domain.TimestampProvenance` and the new `provenance`/`announced_at`/`retrieved_at`/
`lag_model` fields on `CorporateAction`/`MembershipEvent` (plus `retrieved_at` on `Bar`) let a
record declare, rather than leave implicit, what its own `available_at` is actually backed by.
`trader.data.validation.validate` fails closed -- as an `error`, not a `warning` -- whenever that
declaration is missing, contradictory, or amounts to a guess:

- `PROVENANCE_RETRIEVAL_ONLY_NOT_PERMITTED`: the record admits it has no genuine historical
  timestamp at all, only EdgeLoop's own retrieval time. Retrieval time is never proof of historical
  availability, so this is always rejected, not merely warned about.
- `PROVENANCE_ANNOUNCED_TIMESTAMP_MISSING` / `PROVENANCE_DERIVED_WITHOUT_LAG_MODEL`: a provenance
  claim with no evidence to back it (missing).
- `PROVENANCE_AVAILABLE_AT_PRECEDES_ANNOUNCED` / `PROVENANCE_RETRIEVED_BEFORE_AVAILABLE`: a
  chronologically impossible ordering of the independent timestamps (contradictory).

Every test here is synthetic, fixture-only data -- no network, no credentials, no real provider.
Existing snapshots and historical verdicts are unaffected: every new field defaults to
`TimestampProvenance.SOURCE_DECLARED`/`None`, exactly matching today's `SyntheticProvider`/
`FileProvider` behavior, and triggers none of the new rules (see
`test_source_declared_default_is_unaffected_by_the_new_checks` below).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from trader.data.validation import validate
from trader.domain import (
    MARKET_CLOSE_UTC,
    Bar,
    CorporateAction,
    DataKind,
    Dataset,
    Instrument,
    MembershipEvent,
    TimestampProvenance,
    cutoff_for,
)

_IID = "X"
_SESSIONS = [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)]
_INSTRUMENT = Instrument(id=_IID, symbol=_IID, active_from=_SESSIONS[0])


def _clean_bar(session: date, close: int = 100_00) -> Bar:
    available_at = datetime.combine(session, MARKET_CLOSE_UTC) + timedelta(minutes=5)
    return Bar(
        instrument_id=_IID,
        session=session,
        available_at=available_at,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=1_000,
    )


def _dataset(*, bars=None, actions=(), membership=()) -> Dataset:
    return Dataset(
        kind=DataKind.IMPORTED,
        provider_id="contract-test",
        sessions=tuple(_SESSIONS),
        instruments=(_INSTRUMENT,),
        bars=tuple(bars if bars is not None else (_clean_bar(s) for s in _SESSIONS)),
        actions=tuple(actions),
        membership=tuple(membership),
    )


def _codes(data: Dataset, *, severity: str = "error") -> set[str]:
    return {i.code for i in validate(data) if i.severity == severity}


# -- valid clean inputs --------------------------------------------------------------------------


def test_source_declared_default_is_unaffected_by_the_new_checks(synthetic):
    """Today's existing providers (SyntheticProvider, an attested FileProvider import) never set
    the new fields -- their records default to SOURCE_DECLARED with no announced_at/retrieved_at.
    None of the new provenance rules may fire for them; this is the regression guard."""
    assert not {
        "PROVENANCE_RETRIEVAL_ONLY_NOT_PERMITTED",
        "PROVENANCE_ANNOUNCED_TIMESTAMP_MISSING",
        "PROVENANCE_DERIVED_WITHOUT_LAG_MODEL",
        "PROVENANCE_AVAILABLE_AT_PRECEDES_ANNOUNCED",
        "PROVENANCE_RETRIEVED_BEFORE_AVAILABLE",
    } & _codes(synthetic)


def test_a_future_announced_corporate_action_passes_cleanly():
    """The ordinary, legitimate case: a split announced well before its own ex_date, with a
    genuine announced_at distinct from ex_date, and available_at honestly no earlier than that
    announcement -- the guardrail must not punish correctly-early, honest provenance."""
    ex_date = _SESSIONS[2]
    announced_at = datetime.combine(_SESSIONS[0], MARKET_CLOSE_UTC)
    action = CorporateAction(
        action_id="split-1",
        instrument_id=_IID,
        type="split",
        ex_date=ex_date,
        available_at=announced_at,
        ratio_num=2,
        ratio_den=1,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=announced_at,
    )
    assert not _codes(_dataset(actions=(action,)))


def test_a_derived_provenance_with_a_documented_lag_model_passes_cleanly():
    """No independent announcement timestamp is known, but the provider honestly declares DERIVED
    plus the exact lag model used -- a legitimate, non-silent way to compute available_at."""
    ex_date = _SESSIONS[1]
    action = CorporateAction(
        action_id="div-1",
        instrument_id=_IID,
        type="dividend",
        ex_date=ex_date,
        available_at=datetime.combine(ex_date, MARKET_CLOSE_UTC) + timedelta(minutes=5),
        cash_paise=500,
        payment_date=ex_date + timedelta(days=7),
        provenance=TimestampProvenance.DERIVED,
        lag_model="ex_date + 0 sessions (same-day record-date filing observed historically)",
    )
    assert not _codes(_dataset(actions=(action,)))


def test_a_backdated_membership_change_consistent_with_its_announcement_passes_cleanly():
    """A membership change effective immediately on the same session it was announced (NSE index
    reshuffles are sometimes announced with very short notice) -- backdated relative to a normal
    advance-notice assumption, but chronologically consistent (available_at >= announced_at), so
    it must not be flagged."""
    announced_at = datetime.combine(_SESSIONS[1], MARKET_CLOSE_UTC)
    event = MembershipEvent(
        instrument_id=_IID,
        change="add",
        effective_date=_SESSIONS[1],
        available_at=announced_at,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=announced_at,
    )
    assert not _codes(_dataset(membership=(event,)))


def test_a_late_and_corrected_bar_with_retrieved_at_well_after_available_at_passes_cleanly():
    """A bar backfilled long after the fact: retrieved_at trails available_at by months, which is
    normal (and the only chronologically sane order) -- must not be flagged."""
    session = _SESSIONS[0]
    available_at = datetime.combine(session, MARKET_CLOSE_UTC) + timedelta(minutes=5)
    bar = _clean_bar(session)
    bar = bar.model_copy(update={"retrieved_at": available_at + timedelta(days=90)})
    assert not _codes(_dataset(bars=[bar, _clean_bar(_SESSIONS[1]), _clean_bar(_SESSIONS[2])]))


# -- missing timestamps ---------------------------------------------------------------------------


def test_announced_provenance_without_an_announced_at_timestamp_is_rejected():
    action = CorporateAction(
        action_id="split-2",
        instrument_id=_IID,
        type="split",
        ex_date=_SESSIONS[1],
        available_at=datetime.combine(_SESSIONS[1], MARKET_CLOSE_UTC),
        ratio_num=2,
        ratio_den=1,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=None,
    )
    assert "PROVENANCE_ANNOUNCED_TIMESTAMP_MISSING" in _codes(_dataset(actions=(action,)))


def test_derived_provenance_without_a_lag_model_is_rejected():
    event = MembershipEvent(
        instrument_id=_IID,
        change="remove",
        effective_date=_SESSIONS[2],
        available_at=datetime.combine(_SESSIONS[2], MARKET_CLOSE_UTC),
        provenance=TimestampProvenance.DERIVED,
        lag_model=None,
    )
    assert "PROVENANCE_DERIVED_WITHOUT_LAG_MODEL" in _codes(_dataset(membership=(event,)))


def test_retrieval_only_provenance_is_always_rejected_even_with_no_other_defect():
    """The guessed case: no genuine historical timestamp exists, only a retrieval time. Per
    instruction, retrieval time is never proof of historical availability -- this must fail closed
    unconditionally, not merely warn, even though nothing else about the record looks wrong."""
    now = datetime.combine(_SESSIONS[2], MARKET_CLOSE_UTC) + timedelta(minutes=5)
    event = MembershipEvent(
        instrument_id=_IID,
        change="add",
        effective_date=_SESSIONS[0],
        available_at=now,
        provenance=TimestampProvenance.RETRIEVAL_ONLY,
        retrieved_at=now,
    )
    assert "PROVENANCE_RETRIEVAL_ONLY_NOT_PERMITTED" in _codes(_dataset(membership=(event,)))


# -- contradictory timestamps -----------------------------------------------------------------


def test_available_at_before_its_own_announced_at_is_rejected():
    """Claims the action was knowable before it was ever announced -- impossible, and exactly the
    shape of bug this guardrail exists to catch: a provider silently back-dating available_at."""
    announced_at = datetime.combine(_SESSIONS[2], MARKET_CLOSE_UTC)
    action = CorporateAction(
        action_id="split-3",
        instrument_id=_IID,
        type="split",
        ex_date=_SESSIONS[2],
        available_at=announced_at - timedelta(days=1),
        ratio_num=2,
        ratio_den=1,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=announced_at,
    )
    assert "PROVENANCE_AVAILABLE_AT_PRECEDES_ANNOUNCED" in _codes(_dataset(actions=(action,)))


def test_a_bar_retrieved_before_its_own_claimed_availability_is_rejected():
    """Claims EdgeLoop's own pipeline captured this bar before the bar was even available --
    impossible under any honest ingestion process."""
    session = _SESSIONS[0]
    available_at = datetime.combine(session, MARKET_CLOSE_UTC) + timedelta(minutes=5)
    bar = _clean_bar(session).model_copy(update={"retrieved_at": available_at - timedelta(hours=1)})
    assert "PROVENANCE_RETRIEVED_BEFORE_AVAILABLE" in _codes(
        _dataset(bars=[bar, _clean_bar(_SESSIONS[1]), _clean_bar(_SESSIONS[2])])
    )


def test_a_membership_event_retrieved_before_its_own_announcement_is_rejected():
    announced_at = datetime.combine(_SESSIONS[1], MARKET_CLOSE_UTC)
    event = MembershipEvent(
        instrument_id=_IID,
        change="add",
        effective_date=_SESSIONS[1],
        available_at=announced_at,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=announced_at,
        retrieved_at=announced_at - timedelta(days=1),
    )
    assert "PROVENANCE_RETRIEVED_BEFORE_AVAILABLE" in _codes(_dataset(membership=(event,)))


def test_cutoff_for_still_governs_the_pre_existing_late_action_warning_independent_of_provenance():
    """The new checks are additive, not a replacement: an honestly ANNOUNCED action that is simply
    late past its own session's decision cutoff still gets the pre-existing LATE_ACTION warning --
    confirming the two mechanisms coexist rather than one silently suppressing the other."""
    ex_date = _SESSIONS[0]
    announced_at = cutoff_for(ex_date) + timedelta(hours=1)
    action = CorporateAction(
        action_id="split-4",
        instrument_id=_IID,
        type="split",
        ex_date=ex_date,
        available_at=announced_at,
        ratio_num=2,
        ratio_den=1,
        provenance=TimestampProvenance.ANNOUNCED,
        announced_at=announced_at,
    )
    issues = validate(_dataset(actions=(action,)))
    assert "LATE_ACTION" in {i.code for i in issues if i.severity == "warning"}
    assert not {i.code for i in issues if i.severity == "error"}
