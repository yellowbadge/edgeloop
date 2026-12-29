"""M4-01: deterministic, read-only analysis of a paper run's own history up to `as_of`.

Produces structured findings with supporting decision IDs, sample counts, an observation (a plain
measurement), a pattern (a candidate explanation, never asserted as causal) and an uncertainty note
(why this might be noise). Never writes to risk, execution or orchestration, and never activates a
strategy; this package only reads `paper`'s own append-only records and writes its own findings.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import fmean, pstdev
from typing import Any, Literal

from sqlalchemy import Connection, insert, select
from sqlalchemy.exc import IntegrityError

from trader.data.snapshot import canonical, sha256
from trader.db import schema as t

Category = Literal[
    "forecast_error",
    "entry_exit_quality",
    "drawdown_concentration",
    "regime_sensitivity",
    "missed_opportunity",
    "unjustified_no_trade",
]

DRIFT_CODES = ("POSITION_DRIFT", "SECTOR_DRIFT", "GROSS_DRIFT", "CASH_FLOOR_DRIFT")


@dataclass(frozen=True)
class Finding:
    id: str
    category: Category
    decision_ids: tuple[str, ...]
    sample_count: int
    observation: str
    pattern: str | None
    uncertainty: str


def _finding(
    category: Category,
    decision_ids: list[str],
    sample_count: int,
    observation: str,
    pattern: str | None,
    uncertainty: str,
) -> Finding:
    ordered = tuple(sorted(decision_ids))
    content = canonical({"category": category, "decision_ids": ordered, "observation": observation})
    return Finding(
        sha256(content.encode())[:24], category, ordered, sample_count, observation, pattern, uncertainty
    )


def _read(connection: Connection, run_id: str) -> tuple[list[Any], dict[str, Any], list[Any], list[Any]]:
    decisions = list(connection.execute(select(t.decisions).where(t.decisions.c.run_id == run_id)).mappings())
    outcomes = {
        r["decision_id"]: r
        for r in connection.execute(
            select(t.decision_outcomes).where(t.decision_outcomes.c.run_id == run_id)
        ).mappings()
    }
    valuations = list(
        connection.execute(
            select(t.paper_valuations)
            .where(t.paper_valuations.c.run_id == run_id)
            .order_by(t.paper_valuations.c.session)
        ).mappings()
    )
    risk_events = list(
        connection.execute(select(t.risk_events).where(t.risk_events.c.run_id == run_id)).mappings()
    )
    return decisions, outcomes, valuations, risk_events


def review(connection: Connection, run_id: str, as_of: date) -> list[Finding]:
    """Uses only sessions at or before `as_of`: a review never looks past the moment it is dated."""
    decisions, outcomes, valuations, risk_events = _read(connection, run_id)
    cutoff = as_of.isoformat()
    decisions = [d for d in decisions if d["session"] <= cutoff]
    valuations = [v for v in valuations if v["session"] <= cutoff]
    findings: list[Finding] = []

    traded = [
        d for d in decisions if d["action"] in ("BUY", "REDUCE", "EXIT") and d["decision_id"] in outcomes
    ]
    if traded:
        wrong = [
            d for d in traded if (d["action"] == "BUY") != (outcomes[d["decision_id"]]["forward_return"] > 0)
        ]
        rate = len(wrong) / len(traded)
        findings.append(
            _finding(
                "forecast_error",
                [d["decision_id"] for d in wrong],
                len(traded),
                f"{len(wrong)} of {len(traded)} traded decisions ({rate:.0%}) moved opposite to their "
                "action over the following 5 sessions",
                "the ranking rule may be reacting to noise rather than durable momentum"
                if rate > 0.5
                else None,
                f"based on {len(traded)} decisions; a single regime can swing this rate by chance alone",
            )
        )

    matured = [d for d in decisions if d["decision_id"] in outcomes]
    if matured:
        rets = [outcomes[d["decision_id"]]["forward_return"] for d in matured]
        findings.append(
            _finding(
                "entry_exit_quality",
                [d["decision_id"] for d in matured],
                len(matured),
                f"mean 5-session forward return {fmean(rets):.4f}, spread (population stdev) "
                f"{pstdev(rets) if len(rets) > 1 else 0.0:.4f} across {len(matured)} matured decisions",
                None,
                "an aggregate only; it makes no claim about any single name's edge",
            )
        )

    breaches = [e for e in risk_events if e["code"] in DRIFT_CODES]
    if breaches:
        findings.append(
            _finding(
                "drawdown_concentration",
                [],
                len(breaches),
                f"{len(breaches)} concentration drift events were logged on this run as of {as_of}",
                "position sizing may be pushing against caps more than the strategy intends"
                if len(breaches) > 3
                else None,
                "a drift event is a warning, not a loss by itself; read it beside realised drawdown",
            )
        )
    if valuations:
        peak_drawdown = max(v["drawdown"] for v in valuations)
        findings.append(
            _finding(
                "drawdown_concentration",
                [],
                len(valuations),
                f"maximum observed drawdown {peak_drawdown:.2%} over {len(valuations)} sessions",
                None,
                "one run is one path; a different seed or window could show a different peak-to-trough",
            )
        )

    held = [d for d in decisions if d["action"] in ("HOLD", "BLOCKED") and d["decision_id"] in outcomes]
    if held:
        missed = [d for d in held if outcomes[d["decision_id"]]["forward_return"] > 0]
        category: Category = "unjustified_no_trade" if len(missed) > len(held) / 2 else "missed_opportunity"
        findings.append(
            _finding(
                category,
                [d["decision_id"] for d in missed],
                len(held),
                f"{len(missed)} of {len(held)} HOLD/BLOCKED decisions had a positive 5-session "
                "forward return anyway",
                "a HOLD can still be correct even when the outcome was positive" if missed else None,
                f"based on {len(held)} no-trade decisions; this compares against what later "
                "happened, not against what else the strategy could have held instead",
            )
        )
    return findings


def persist(connection: Connection, run_id: str, as_of: date, findings: list[Finding]) -> list[str]:
    """Idempotent: a finding's id is a hash of its own content, so reviewing the same run and
    `as_of` twice writes nothing new the second time. The `existing` check-then-insert below is a
    pure optimization (skip an insert this call's own transaction already knows is pointless), not
    the actual guard: two concurrent reviews of the same `paper_run_id`/`as_of` -- e.g. two
    different generations started over the same paper run, a real scenario this module's own
    crash-recovery test drives -- derive the identical content-addressed finding ids and can both
    pass this check before either commits. `critic_findings.id` is the primary key, so the loser's
    insert raises `IntegrityError`; caught and skipped per finding, the same way
    `experiments.register`'s own `DuplicateHypothesis` race is resolved by the database's unique
    index rather than this snapshot read, since a finding is immutable and content-addressed, the
    loser's insert would have written byte-identical rows anyway."""
    existing = {r for (r,) in connection.execute(select(t.critic_findings.c.id))}
    for finding in findings:
        if finding.id in existing:
            continue
        try:
            connection.execute(
                insert(t.critic_findings).values(
                    id=finding.id,
                    paper_run_id=run_id,
                    as_of=as_of.isoformat(),
                    category=finding.category,
                    decision_ids_json=canonical(list(finding.decision_ids)),
                    sample_count=finding.sample_count,
                    observation=finding.observation,
                    pattern=finding.pattern,
                    uncertainty=finding.uncertainty,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
        except IntegrityError:
            pass  # another concurrent reviewer already persisted this exact, content-addressed finding
    return [f.id for f in findings]
