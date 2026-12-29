"""Lower layers must not import higher ones (docs/ARCHITECTURE.md)."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "trader"
LAYER = {
    "domain": 0,
    "errors": 0,
    "config": 1,
    "data": 1,
    "db": 2,
    "features": 2,
    "journal": 3,
    "scout": 3,
    "portfolio": 3,
    "learning": 3,
    "signals": 4,
    "execution": 4,
    "validation": 4,
    "registry": 4,
    "experiments": 4,
    "risk": 5,
    "paper": 6,
    "critic": 7,
    "researcher": 8,
    "orchestration": 9,
    "shadow": 10,
    "promotion": 11,
    "api": 12,
    "cli": 13,
}


def test_imports_only_point_downwards():
    for path in SRC.rglob("*.py"):
        parts = path.relative_to(SRC).with_suffix("").parts
        if parts == ("__init__",):
            continue
        own = parts[0]
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                other = node.module.split(".")[1]
                # portfolio is the lowest of the trading modules that execution writes to
                assert other == own or LAYER[other] < LAYER[own], f"{path}: {own} imports {other}"


def test_the_risk_gate_is_independent_of_strategy_code():
    for path in (SRC / "risk").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in {
                    "signals",
                    "features",
                    "scout",
                    "paper",
                    "validation",
                }


def test_models_cannot_reach_order_execution_risk_policy_or_active_strategies():
    """M3-04: a research model is storage and arithmetic only. `learning` and `registry` must
    never import the packages that place an order, enforce a risk policy, or run a live strategy."""
    forbidden = {"risk", "execution", "paper", "orchestration", "signals", "scout"}
    for package in ("learning", "registry"):
        for path in (SRC / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                    assert node.module.split(".")[1] not in forbidden, f"{path}: reaches {node.module}"


def test_critic_is_read_only():
    """M4-01: the Critic analyses a paper run's own history; it never places an order, changes a
    risk policy, or runs orchestration itself."""
    forbidden = {"risk", "execution", "orchestration"}
    for path in (SRC / "critic").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in forbidden, f"{path}: reaches {node.module}"


def test_researcher_cannot_alter_risk_or_activate_strategies():
    """M4-02: the Researcher only turns findings into declarative `StrategyConfig` candidates. It
    must never see live paper state, a risk policy, an order path, or orchestration itself."""
    forbidden = {"risk", "execution", "paper", "orchestration"}
    for path in (SRC / "researcher").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in forbidden, f"{path}: reaches {node.module}"


def test_experiments_registry_is_pure_storage():
    """M4-04: the experiment/holdout registry is storage and arithmetic only -- it never reaches
    the packages that would let a trial place an order or change a risk policy."""
    forbidden = {"risk", "execution", "paper", "orchestration", "signals", "scout", "critic", "researcher"}
    for path in (SRC / "experiments").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in forbidden, f"{path}: reaches {node.module}"


def test_shadow_cannot_reach_registry_approval_or_the_risk_gate_directly():
    """M5 Section 2: the shadow engine reads a trial's registered inputs and drives
    `PaperService`/`Engine` the same way `backtest.run_window` already does -- it never reaches
    the registry (the only place `approved_by` lives) at all, and never imports the risk gate
    itself (`trader.risk.gate`), so the real risk gate is only ever reached indirectly, through
    `PaperService`, never bypassed or re-implemented here. `trader.risk.policy`'s `RiskPolicy`
    type is read-only configuration, not gate logic, and is fine -- `orchestration.backtest`
    already imports it the same way."""
    forbidden_packages = {"registry"}
    forbidden_modules = {"trader.risk.gate"}
    for path in (SRC / "shadow").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in forbidden_packages, f"{path}: reaches {node.module}"
                assert node.module not in forbidden_modules, f"{path}: reaches {node.module}"


def test_promotion_cannot_reach_registry_or_the_risk_gate_directly_and_never_the_api():
    """M5-03/M5-04: promotion reads a shadow run's own evidence and re-runs `shadow.verify` --
    the same isolated-rerun discipline the shadow engine itself uses -- but never reaches the
    registry (the only place `approved_by` lives; a promoted hash is not a registered model
    version) and never imports the risk gate itself (`trader.risk.gate`), so the real risk gate
    stays reachable only indirectly, through `PaperService`, exactly as `trader.shadow` already
    requires. It is also never imported by `trader.api` -- CLAUDE.md's founder-mandated pattern
    that a mutating promotion/rollback is CLI-only, never a mutating API route."""
    forbidden_packages = {"registry"}
    forbidden_modules = {"trader.risk.gate"}
    for path in (SRC / "promotion").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] not in forbidden_packages, f"{path}: reaches {node.module}"
                assert node.module not in forbidden_modules, f"{path}: reaches {node.module}"
    for path in (SRC / "api").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
                assert node.module.split(".")[1] != "promotion", f"{path}: reaches {node.module}"


def test_validation_metrics_is_pure_arithmetic():
    """M4-05: the Validator's metrics module takes already-computed return series and never reaches
    for the data itself -- no DB, no paper, no orchestration."""
    forbidden = {"risk", "execution", "paper", "orchestration", "db"}
    for node in ast.walk(ast.parse((SRC / "validation" / "metrics.py").read_text())):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trader."):
            assert node.module.split(".")[1] not in forbidden, f"metrics.py reaches {node.module}"
