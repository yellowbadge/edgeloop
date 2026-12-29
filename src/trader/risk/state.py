"""Account-wide risk state. Code may only make it stricter; only a named human may relax it."""

from __future__ import annotations

from enum import StrEnum

from trader.errors import RiskPolicyError


class RiskState(StrEnum):
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    RISK_REVIEW = "RISK_REVIEW"
    HALTED = "HALTED"


class Command(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"  # from PAUSED, or after reviewing RISK_REVIEW
    HALT = "halt"
    RESET = "reset"  # HALTED -> RISK_REVIEW; a second, separate resume is still required


_HUMAN: dict[tuple[RiskState, Command], RiskState] = {
    (RiskState.RUNNING, Command.PAUSE): RiskState.PAUSED,
    (RiskState.PAUSED, Command.RESUME): RiskState.RUNNING,
    (RiskState.RISK_REVIEW, Command.RESUME): RiskState.RUNNING,
    (RiskState.RUNNING, Command.HALT): RiskState.HALTED,
    (RiskState.PAUSED, Command.HALT): RiskState.HALTED,
    (RiskState.RISK_REVIEW, Command.HALT): RiskState.HALTED,
    (RiskState.HALTED, Command.RESET): RiskState.RISK_REVIEW,
}
_STRICTNESS = {
    RiskState.RUNNING: 0,
    RiskState.PAUSED: 1,
    RiskState.RISK_REVIEW: 2,
    RiskState.HALTED: 3,
}


def apply_command(state: RiskState, command: Command, actor: str, reason: str) -> RiskState:
    if not actor.startswith("human:"):
        raise RiskPolicyError("only a human may issue risk commands")
    if not reason.strip():
        raise RiskPolicyError("a reason is required")
    target = _HUMAN.get((state, command))
    if target is None:
        raise RiskPolicyError(f"cannot {command} while {state}")
    return target


def escalate(state: RiskState, target: RiskState) -> RiskState:
    """Automatic transitions never relax the state."""
    return target if _STRICTNESS[target] > _STRICTNESS[state] else state


def needs_confirmation(state: RiskState) -> bool:
    """Risk-reducing sells wait for a human while the book is under review or halted."""
    return state in (RiskState.RISK_REVIEW, RiskState.HALTED)
