"""Typed errors. `code` is stable and machine readable."""


class EdgeLoopError(Exception):
    code = "EDGELOOP_ERROR"


class RightsDenied(EdgeLoopError):
    code = "RIGHTS_DENIED"


class ValidationFailed(EdgeLoopError):
    code = "VALIDATION_FAILED"


class IntegrityError(EdgeLoopError):
    code = "INTEGRITY_ERROR"


class LedgerError(EdgeLoopError):
    code = "LEDGER_ERROR"


class NotFound(EdgeLoopError):
    code = "NOT_FOUND"


class UnsafeLocation(EdgeLoopError):
    code = "UNSAFE_LOCATION"


class GatesNotApproved(EdgeLoopError):
    code = "GATES_NOT_APPROVED"


class RiskPolicyError(EdgeLoopError):
    code = "RISK_POLICY"


class Conflict(EdgeLoopError):
    code = "CONFLICT"


class ShutdownTimeout(EdgeLoopError):
    code = "SHUTDOWN_TIMEOUT"
