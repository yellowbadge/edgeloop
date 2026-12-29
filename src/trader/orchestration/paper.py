"""Paper-trading services: the only way the CLI and API can create, advance or control a paper run.

A paper run steps through a dataset one session at a time and persists every step. With synthetic data it
is a *simulated feed*: it exercises the machinery and is never forward evidence.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

from sqlalchemy import insert, select

from trader.data.rights import Purpose
from trader.data.snapshot import canonical, sha256
from trader.data.universe import MarketIndex
from trader.db import schema as t
from trader.errors import Conflict, NotFound
from trader.execution.costs import CHARGES_VERSION, Friction, require_fee_scope
from trader.journal import audit
from trader.orchestration.services import Services, code_hash, env_hash
from trader.paper import store
from trader.paper.engine import Engine
from trader.paper.model import OPEN, OrderEvent, RiskEvent, Status
from trader.risk.gate import Book, OpenOrder, Request, check
from trader.risk.policy import RiskPolicy, load_policy
from trader.risk.state import Command, RiskState, apply_command, needs_confirmation
from trader.signals.baseline import StrategyConfig

WARMUP_SESSIONS = 252


class PaperService:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.engine = services.engine

    # runs ---------------------------------------------------------------------
    def create_run(
        self,
        dataset: str,
        actor: str,
        *,
        strategy: StrategyConfig | None = None,
        policy: RiskPolicy | None = None,
        friction: Friction | None = None,
        starting_cash_paise: int = 100_000_000,
        start_index: int = WARMUP_SESSIONS,
    ) -> str:
        """Idempotent: the same data, configuration and code give the same run id."""
        snapshot_id, data, rights = self.services.load(dataset)
        self.services._require(rights, Purpose.RESEARCH, "paper")
        self.services._require(rights, Purpose.SIMULATE, "paper")
        require_fee_scope(data.kind)
        policy = policy or load_policy()
        policy.require_usable(data.kind)
        if not 0 <= start_index < len(data.sessions) or starting_cash_paise <= 0:
            raise Conflict("start session or starting cash out of range")
        config = canonical(
            {
                "strategy": (strategy or StrategyConfig()).model_dump(),
                "policy": policy.model_dump(),
                "friction": (friction or Friction()).__dict__,
                "starting_cash_paise": starting_cash_paise,
                "charges_version": CHARGES_VERSION,
            }
        )
        code = code_hash()
        start = str(data.sessions[start_index])
        run_id = sha256(canonical([snapshot_id, start, config, code]).encode())[:32]
        with store.write(self.engine) as c:
            if not c.execute(select(t.paper_runs.c.id).where(t.paper_runs.c.id == run_id)).first():
                c.execute(
                    insert(t.paper_runs).values(
                        id=run_id,
                        dataset_snapshot_id=snapshot_id,
                        start_session=start,
                        config_json=config,
                        config_hash=sha256(config.encode()),
                        policy_hash=policy.hash,
                        code_hash=code,
                        env_hash=env_hash(),
                        created_at=store.now(),
                    )
                )
                audit.record(c, "paper_run_created", actor, run_id)
        return run_id

    def _row(self, prefix: str) -> dict[str, Any]:
        return dict(self.services._resolve(t.paper_runs, prefix))

    def advance(self, run: str, sessions: int, actor: str) -> dict[str, Any]:
        """Process up to `sessions` sessions, committing each one. Safe to retry after any failure."""
        if not 1 <= sessions <= 2_000:
            raise Conflict("sessions must be between 1 and 2000")
        record = self._row(run)
        if record["code_hash"] != code_hash():
            raise Conflict("CODE_CHANGED: this run was created by different code; create a new run")
        config = json.loads(record["config_json"])
        _, data, rights = self.services.load(record["dataset_snapshot_id"])
        self.services._require(rights, Purpose.SIMULATE, "paper")
        require_fee_scope(data.kind)
        engine = Engine(
            record["id"],
            MarketIndex(data),
            RiskPolicy.model_validate(config["policy"]),
            Friction(**config["friction"]),
            record["dataset_snapshot_id"],
        )
        strategy = StrategyConfig.model_validate(config["strategy"])
        with store.write(self.engine) as c:
            self._reconcile_orphaned_job(c, record["id"])
        job, completed = str(uuid.uuid4()), 0
        self._progress(job, record["id"], "running", sessions, 0)
        try:
            while completed < sessions:
                if not self._step(engine, record, strategy, config["starting_cash_paise"]):
                    break
                completed += 1
                self._progress(job, record["id"], "running", sessions, completed)
        except BaseException as error:
            self._progress(job, record["id"], "failed", sessions, completed, type(error).__name__)
            raise
        self._progress(job, record["id"], "completed", sessions, completed)
        return {"job_id": job, "requested": sessions, "completed": completed}

    def _step(self, engine: Engine, record: dict[str, Any], strategy: StrategyConfig, cash: int) -> bool:
        calendar = engine.market.data.sessions
        with store.write(self.engine) as c:
            done = [r["session"] for r in store.rows(c, t.paper_steps, record["id"], "session")]
            after = done[-1] if done else ""
            todo = [s for s in calendar if str(s) >= record["start_session"] and str(s) > after]
            if not todo:
                return False
            state = store.load_state(c, record["id"], strategy)
            already = len(state.ledger.entries)
            if not already:
                state.ledger.post(todo[0], "opening", "opening", cash=cash)
            step = engine.step(state, todo[0])
            store.save_step(c, record["id"], step, state, already)
            for event in step.risk_events:
                audit.record(c, "risk_breach", event.actor, f"{event.code} {event.session} {event.to_state}")
        return True

    def _reconcile_orphaned_job(self, c: Any, run_id: str) -> None:
        """EL-023: a hard process kill leaves the last job event `running` forever. The step data
        itself is consistent (each session commits before its progress row is written), so this
        only closes out the stale status with what had actually completed, before a new job starts."""
        jobs = store.rows(c, t.job_events, run_id, "seq")
        if jobs and jobs[-1]["status"] == "running":
            stale = jobs[-1]
            c.execute(
                insert(t.job_events).values(
                    job_id=stale["job_id"],
                    run_id=run_id,
                    status="interrupted",
                    requested=stale["requested"],
                    completed=stale["completed"],
                    message="process ended before this job finished",
                    at=store.now(),
                )
            )

    def _progress(
        self, job: str, run_id: str, status: str, requested: int, completed: int, message: str = ""
    ) -> None:
        with store.write(self.engine) as c:
            c.execute(
                insert(t.job_events).values(
                    job_id=job,
                    run_id=run_id,
                    status=status,
                    requested=requested,
                    completed=completed,
                    message=message,
                    at=store.now(),
                )
            )

    # human controls -------------------------------------------------------------
    def command(self, command: Command, actor: str, reason: str) -> str:
        with store.write(self.engine) as c:
            current, _ = store.risk_state(c)
            target = apply_command(current, command, actor, reason)
            store.add_risk_events(c, None, [RiskEvent(current, target, command.upper(), actor, reason)])
            audit.record(c, f"risk_{command}", actor, f"{current} -> {target}: {reason}")
            if command is Command.RESUME and current is RiskState.RISK_REVIEW:
                for run_id in self._reset_drawdown_runs(c):
                    event = RiskEvent(target, target, "REBASELINE", actor, reason, rebaseline=True)
                    store.add_risk_events(c, run_id, [event])
                    audit.record(c, "drawdown_peak_restarted", actor, run_id)
            if target is not RiskState.RUNNING:
                self._restrict_orders(c, target, actor)
        return target

    def _restrict_orders(self, c: Any, state: RiskState, actor: str) -> None:
        """Cancel open buys everywhere; under review or halt, sells need confirming again."""
        for run_id in c.execute(select(t.paper_runs.c.id)).scalars().all():
            events = []
            for order in store.load_orders(c, run_id).values():
                if order.status not in OPEN:
                    continue
                if order.side == "buy":
                    status, why = Status.CANCELLED, f"STATE_{state}"
                elif needs_confirmation(state) and order.status is not Status.SUBMITTED:
                    status, why = Status.SUBMITTED, "AWAITING_CONFIRMATION"
                else:
                    continue
                as_of = self._as_of(c, run_id)
                events.append(
                    OrderEvent(order.order_id, as_of, status, order.remaining, reason=why, actor=actor)
                )
            store.add_order_events(c, run_id, events)

    def _reset_drawdown_runs(self, c: Any) -> list[str]:
        """Runs that breached drawdown and have been reset since trading was last RUNNING.

        A manual halt and reset restarts no peak: otherwise repeating it would defeat the drawdown limit.
        """
        since: list[Any] = []
        for event in c.execute(select(t.risk_events).order_by(t.risk_events.c.seq.desc())).mappings():
            if event["to_state"] == RiskState.RUNNING and event["code"] != "REBASELINE" and since:
                break  # the newest row is the resume being processed
            since.append(event)
        if not any(e["code"] == Command.RESET.upper() for e in since):
            return []
        return sorted({e["run_id"] for e in since if e["code"] == "DRAWDOWN"})

    def _as_of(self, c: Any, run_id: str) -> date:
        steps = store.rows(c, t.paper_steps, run_id, "session")
        return date.fromisoformat(steps[-1]["session"])

    def _open_order(self, c: Any, order_id: str) -> tuple[str, Any]:
        row = c.execute(select(t.paper_orders.c.run_id).where(t.paper_orders.c.order_id == order_id)).first()
        if not row:
            raise NotFound("unknown order")
        order = store.load_orders(c, row[0])[order_id]
        if order.status not in OPEN:
            raise Conflict(f"order is already {order.status}")
        return row[0], order

    def confirm_order(self, order_id: str, actor: str) -> None:
        """Release a risk-reducing sell that is waiting for a human."""
        if not actor.startswith("human:"):
            raise Conflict("only a human may confirm an order")
        with store.write(self.engine) as c:
            run_id, order = self._open_order(c, order_id)
            if order.status is not Status.SUBMITTED or order.side != "sell":
                raise Conflict("only a submitted sell can be confirmed")
            ledger = store.load_ledger(c, run_id)
            others = tuple(
                OpenOrder(o.instrument_id, o.side, o.remaining, o.price_paise)
                for o in store.load_orders(c, run_id).values()
                if o.status in OPEN and o.order_id != order_id
            )
            state, _ = store.risk_state(c)
            book = Book(
                self._as_of(c, run_id), state, ledger.cash, 0, ledger.positions(), {}, {}, False, others
            )
            config = json.loads(self._row(run_id)["config_json"])
            verdict = check(
                Request(order.instrument_id, "sell", order.remaining, order.price_paise, None),
                book,
                RiskPolicy.model_validate(config["policy"]),
                Friction(**config["friction"]),
            )
            if not verdict.approved:
                raise Conflict(",".join(verdict.codes))
            store.add_order_events(
                c,
                run_id,
                [
                    OrderEvent(
                        order_id,
                        book.session,
                        Status.ACCEPTED,
                        verdict.approved,
                        reason="HUMAN_CONFIRMED",
                        actor=actor,
                    )
                ],  # fmt: skip
            )
            audit.record(c, "order_confirmed", actor, order_id)

    def cancel_order(self, order_id: str, actor: str, reason: str) -> None:
        if not actor.startswith("human:") or not reason.strip():
            raise Conflict("a human and a reason are required")
        with store.write(self.engine) as c:
            run_id, order = self._open_order(c, order_id)
            store.add_order_events(
                c,
                run_id,
                [
                    OrderEvent(
                        order_id,
                        self._as_of(c, run_id),
                        Status.CANCELLED,
                        order.remaining,
                        reason="HUMAN_CANCEL",
                        actor=actor,
                    )
                ],  # fmt: skip
            )
            audit.record(c, "order_cancelled", actor, f"{order_id}: {reason}")

    # strategy configuration -----------------------------------------------------
    def set_strategy(self, run: str, strategy: StrategyConfig, actor: str, reason: str) -> None:
        """Applies from the next step. Executed history is never rewritten."""
        if not actor.startswith("human:") or not reason.strip():
            raise Conflict("a human and a reason are required")
        run_id = self._row(run)["id"]
        with store.write(self.engine) as c:
            c.execute(
                insert(t.config_events).values(
                    run_id=run_id,
                    strategy_json=canonical(strategy.model_dump()),
                    actor=actor,
                    reason=reason,
                    at=store.now(),
                )
            )
            audit.record(c, "strategy_changed", actor, f"{run_id}: {reason}")

    def rollback_strategy(self, run: str, actor: str, reason: str) -> StrategyConfig:
        record = self._row(run)
        with self.engine.connect() as c:
            history = [r["strategy_json"] for r in store.rows(c, t.config_events, record["id"], "seq")]
        if not history:
            raise Conflict("this run has no configuration change to roll back")
        original = canonical(json.loads(record["config_json"])["strategy"])
        chain = [original, *history]
        previous = next((x for x in reversed(chain[:-1]) if x != chain[-1]), None)
        if previous is None:
            raise Conflict("nothing earlier differs from the current configuration")
        config = StrategyConfig.model_validate_json(previous)
        self.set_strategy(record["id"], config, actor, f"ROLLBACK: {reason}")
        return config
