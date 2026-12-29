"""Read models of paper runs, plus reconciliation and the determinism fingerprint."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import select

from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.errors import NotFound
from trader.orchestration.paper import PaperService
from trader.paper import store
from trader.paper.model import OPEN, Order
from trader.portfolio.pnl import project


def _decision(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row.pop("run_id")
    row["risk_codes"] = json.loads(row.pop("risk_codes_json"))
    row["detail"] = json.loads(row.pop("detail_json"))
    return row


def _order(order: Order) -> dict[str, Any]:
    out = asdict(order)
    out["created_session"], out["expires_session"] = str(order.created_session), str(order.expires_session)
    return out


class PaperViews:
    def __init__(self, service: PaperService) -> None:
        self.service = service
        self.engine = service.engine

    def run(self, prefix: str) -> dict[str, Any]:
        record = dict(self.service.services._resolve(t.paper_runs, prefix))
        config = json.loads(record.pop("config_json"))
        with self.engine.connect() as c:
            kind, storage = c.execute(
                select(t.snapshots.c.kind, t.snapshots.c.storage_path).where(
                    t.snapshots.c.id == record["dataset_snapshot_id"]
                )
            ).one()
            steps = [r["session"] for r in store.rows(c, t.paper_steps, record["id"], "session")]
            valuations = store.rows(c, t.paper_valuations, record["id"], "session")
            jobs = store.rows(c, t.job_events, record["id"], "seq")
            history = store.rows(c, t.config_events, record["id"], "seq")
        manifest = json.loads((self.service.services.data_dir / storage / "manifest.json").read_text())
        last = valuations[-1] if valuations else None
        strategy = json.loads(history[-1]["strategy_json"]) if history else config["strategy"]
        return {
            **record,
            "mode": "PAPER",
            "data_kind": kind,
            "strategy_id": strategy["id"],
            "policy_id": config["policy"]["id"],
            "starting_cash_paise": config["starting_cash_paise"],
            "steps": len(steps),
            "total_steps": self._total(record, manifest),
            "last_session": steps[-1] if steps else None,
            "dataset_as_of": manifest["as_of"],
            "nav_paise": last["nav_paise"] if last else config["starting_cash_paise"],
            "cash_paise": last["cash_paise"] if last else config["starting_cash_paise"],
            "drawdown": last["drawdown"] if last else 0.0,
            "latest_job": {k: v for k, v in jobs[-1].items() if k not in ("seq", "run_id")} if jobs else None,
        }

    def _total(self, record: dict[str, Any], manifest: dict[str, Any]) -> int:
        _, data, _ = self.service.services.load(record["dataset_snapshot_id"])
        return sum(str(s) >= record["start_session"] for s in data.sessions)

    def runs(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            ids = c.execute(select(t.paper_runs.c.id).order_by(t.paper_runs.c.created_at.desc())).scalars()
            found = list(ids)
        return [self.run(i) for i in found]

    def status(self) -> dict[str, Any]:
        with self.engine.connect() as c:
            state, _ = store.risk_state(c)
            events = c.execute(select(t.risk_events).order_by(t.risk_events.c.seq.desc()).limit(20))
            recent = [dict(r) for r in events.mappings()]
        return {"risk_state": str(state), "risk_events": recent}

    def _run_id(self, prefix: str) -> str:
        return str(self.service.services._resolve(t.paper_runs, prefix)["id"])

    def scout(self, run: str, session: str | None = None) -> dict[str, Any]:
        """Ranked setups and rejections for one decision date (default: the latest)."""
        run_id = self._run_id(run)
        with self.engine.connect() as c:
            found = store.rows(c, t.decisions, run_id, "session", "instrument_id")
            orders = store.load_orders(c, run_id)
        dates = sorted({r["session"] for r in found})
        chosen = session or (dates[-1] if dates else None)
        if session and session not in dates:
            raise NotFound("no decisions on that date")
        status = {o.decision_id: str(o.status) for o in orders.values()}
        items = [
            _decision(r) | {"order_status": status.get(r["decision_id"])}
            for r in found
            if r["session"] == chosen
        ]
        items.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["instrument_id"]))
        return {"session": chosen, "sessions": dates, "items": items}

    def portfolio(self, run: str, history: int = 60) -> dict[str, Any]:
        record = dict(self.service.services._resolve(t.paper_runs, run))
        config = json.loads(record["config_json"])
        _, data, _ = self.service.services.load(record["dataset_snapshot_id"])
        sectors = {i.id: i.sector for i in data.instruments}
        with self.engine.connect() as c:
            ledger = store.load_ledger(c, record["id"])
            valuations = store.rows(c, t.paper_valuations, record["id"], "session")
            orders = store.load_orders(c, record["id"]).values()
        pnl = project(ledger.entries)
        last = valuations[-1] if valuations else None
        marks = json.loads(last["marks_json"]) if last else {}
        nav = last["nav_paise"] if last else config["starting_cash_paise"]
        positions: list[dict[str, Any]] = []
        by_sector: dict[str, int] = {}
        for iid, position in sorted(pnl.positions.items()):
            value = position.shares * marks[iid]
            by_sector[sectors[iid]] = by_sector.get(sectors[iid], 0) + value
            positions.append(
                {
                    "instrument_id": iid,
                    "sector": sectors[iid],
                    "shares": position.shares,
                    "price_paise": marks[iid],
                    "value_paise": value,
                    "weight": value / nav,
                    "unrealised_paise": value - position.cost_paise,
                }
            )
        return {
            "as_of": last["session"] if last else None,
            "nav_paise": nav,
            "cash_paise": ledger.cash if last else nav,
            "receivable_paise": ledger.receivable,
            "gross_exposure": sum(p["value_paise"] for p in positions) / nav,
            "drawdown": last["drawdown"] if last else 0.0,
            "daily_return": last["daily_return"] if last else None,
            "stale": bool(last["stale"]) if last else False,
            "realised_paise": pnl.realised_paise,
            "unrealised_paise": sum(p["unrealised_paise"] for p in positions),
            "dividends_paise": pnl.dividends_paise,
            "fees_paise": pnl.fees_paise,
            "positions": positions,
            "sectors": {k: v / nav for k, v in sorted(by_sector.items())},
            "open_orders": [_order(o) for o in orders if o.status in OPEN],
            "limits": {k: v for k, v in config["policy"].items() if k.startswith(("max_", "min_"))},
            "policy_id": config["policy"]["id"],
            "history": [
                {"session": v["session"], "nav_paise": v["nav_paise"], "drawdown": v["drawdown"]}
                for v in valuations[-history:]
            ],
        }

    def journal(self, run: str, query: str = "", limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """Decisions newest first. `query` matches instrument, action, reason or risk code."""
        run_id = self._run_id(run)
        with self.engine.connect() as c:
            found = store.rows(c, t.decisions, run_id, "session", "instrument_id")
            orders = store.load_orders(c, run_id)
        status = {o.decision_id: str(o.status) for o in orders.values()}
        items: list[dict[str, Any]] = [
            _decision(r) | {"order_status": status.get(r["decision_id"])} for r in reversed(found)
        ]
        words = query.lower().split()
        if words:
            fields = ("instrument_id", "action", "reason_code", "risk_outcome", "session", "order_status")
            items = [
                i
                for i in items
                if all(w in " ".join([str(i[f]) for f in fields] + i["risk_codes"]).lower() for w in words)
            ]
        return {"total": len(items), "items": items[offset : offset + limit]}

    def trace(self, decision_id: str) -> dict[str, Any]:
        """Everything recorded for one decision: signal, risk verdict, orders, fills, fees and outcome."""
        with self.engine.connect() as c:
            row = c.execute(select(t.decisions).where(t.decisions.c.decision_id == decision_id)).mappings()
            found = row.first()
            if not found:
                raise NotFound("unknown decision")
            run_id = found["run_id"]
            orders = [o for o in store.load_orders(c, run_id).values() if o.decision_id == decision_id]
            ids = {o.order_id for o in orders}
            events = [e for e in store.rows(c, t.order_events, run_id, "seq") if e["order_id"] in ids]
            ledger = store.load_ledger(c, run_id)
            outcome = (
                c.execute(select(t.decision_outcomes).where(t.decision_outcomes.c.decision_id == decision_id))
                .mappings()
                .first()
            )
            record = c.execute(select(t.paper_runs).where(t.paper_runs.c.id == run_id)).mappings().one()
        keys = {
            f"fill:{e['session']}:{found['instrument_id']}:{o.side}"
            for o in orders
            for e in events
            if e["filled"] and e["order_id"] == o.order_id
        }
        keys |= {f"{k}:fee" for k in keys}
        entries = [
            {**asdict(e), "session": str(e.session)} for e in ledger.entries if e.idempotency_key in keys
        ]
        return {
            "decision": _decision(dict(found)),
            "run": {
                k: record[k]
                for k in ("id", "dataset_snapshot_id", "config_hash", "policy_hash", "code_hash", "env_hash")
            },
            "orders": [_order(o) for o in orders],
            "events": [{k: v for k, v in e.items() if k not in ("seq", "run_id")} for e in events],
            "ledger": entries,
            "outcome": {k: v for k, v in outcome.items() if k != "run_id"} if outcome else None,
        }

    def reconcile(self, run: str) -> dict[str, Any]:
        """Rebuild the book from the ledger alone and compare it with everything stored."""
        run_id = self._run_id(run)
        with self.engine.connect() as c:
            ledger = store.load_ledger(c, run_id)
            valuations = store.rows(c, t.paper_valuations, run_id, "session")
            events = store.rows(c, t.order_events, run_id, "seq")
        entries = ledger.entries
        mismatches: list[str] = []
        for v in valuations:
            upto = [e for e in entries if str(e.session) <= v["session"]]
            cash = sum(e.cash_delta_paise for e in upto)
            receivable = sum(e.receivable_delta_paise for e in upto)
            shares: dict[str, int] = {}
            for e in upto:
                if e.instrument_id:
                    shares[e.instrument_id] = shares.get(e.instrument_id, 0) + e.shares_delta
            holdings = {k: q for k, q in shares.items() if q}
            marks = json.loads(v["marks_json"])
            value = sum(q * marks[i] for i, q in holdings.items())
            pnl = project(upto)
            identity = (
                pnl.opening_paise
                + pnl.realised_paise
                + (value - pnl.open_cost_paise)
                + pnl.dividends_paise
                - pnl.fees_paise
            )
            if (
                (cash, receivable, value) != (v["cash_paise"], v["receivable_paise"], v["market_value_paise"])
                or holdings != json.loads(v["holdings_json"])
                or v["nav_paise"] != cash + receivable + value
                or identity != v["nav_paise"]
            ):
                mismatches.append(v["session"])
        ordered = sum(e["filled"] for e in events)
        booked = sum(abs(e.shares_delta) for e in entries if e.event_type == "fill")
        return {
            "sessions_checked": len(valuations),
            "mismatched_sessions": mismatches,
            "filled_in_orders": ordered,
            "filled_in_ledger": booked,
            "ok": not mismatches and ordered == booked,
        }

    def fingerprint(self, run: str) -> str:
        """Hash of everything the run decided and booked, excluding wall-clock times."""
        run_id = self._run_id(run)
        skip = {"at", "seq", "risk_seq"}
        with self.engine.connect() as c:
            parts = [
                [{k: v for k, v in row.items() if k not in skip} for row in store.rows(c, table, run_id, *by)]
                for table, by in (
                    (t.paper_ledger, ("sequence",)),
                    (t.order_events, ("seq",)),
                    (t.decisions, ("session", "instrument_id")),
                    (t.decision_outcomes, ("decision_id",)),
                    (t.paper_valuations, ("session",)),
                )
            ]
        return sha256(canonical(parts).encode())
