"""Seeded synthetic market with planted edge cases. It demonstrates mechanics, never market performance."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, time, timedelta

from trader.domain import (
    ActionType,
    Bar,
    CorporateAction,
    DataKind,
    Dataset,
    Instrument,
    MembershipEvent,
)

GENERATOR_VERSION = "synthetic-1"
_AVAILABLE = time(10, 30, tzinfo=UTC)  # 16:00 IST on the session
_SECTORS = ("ALPHA", "BETA", "GAMMA", "DELTA")


def _sessions(rng: random.Random, start: date, count: int) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < count:
        if day.weekday() < 5 and rng.random() > 0.035:  # synthetic holidays
            out.append(day)
        day += timedelta(days=1)
    return out


def generate(seed: int = 7, *, n_instruments: int = 16, n_sessions: int = 500) -> Dataset:
    if n_instruments < 12 or n_sessions < 420:
        raise ValueError("need at least 12 instruments and 420 sessions")
    rng = random.Random(seed)
    sessions = _sessions(rng, date(2024, 10, 1), n_sessions)

    def at(index: int, when: time = _AVAILABLE) -> datetime:
        return datetime.combine(sessions[index], when)

    ids = [f"SYN{i:02d}" for i in range(1, n_instruments + 1)]
    split_i, bonus_i, div_i, delist_i = 270, 340, 300, n_sessions - 60
    planted = {
        "split": ids[0],
        "bonus": ids[1],
        "dividend": ids[2],
        "delisting": ids[3],
        "missing_open": ids[4],
        "halt": ids[5],
        "late": ids[6],
        "gap": ids[7],
    }
    illiquid, late_joiner = ids[-1], ids[-2]

    actions = [
        CorporateAction(
            action_id="SPLIT-1",
            instrument_id=planted["split"],
            type=ActionType.SPLIT,
            ex_date=sessions[split_i],
            available_at=at(split_i - 15),
            ratio_num=2,
        ),
        CorporateAction(
            action_id="BONUS-1",
            instrument_id=planted["bonus"],
            type=ActionType.BONUS,
            ex_date=sessions[bonus_i],
            available_at=at(bonus_i - 15),
            ratio_num=3,
            ratio_den=2,
        ),
        CorporateAction(
            action_id="DIV-1",
            instrument_id=planted["dividend"],
            type=ActionType.DIVIDEND,
            ex_date=sessions[div_i],
            available_at=at(div_i - 15),
            cash_paise=1200,
            payment_date=sessions[div_i + 18],
        ),
        CorporateAction(
            action_id="DELIST-1",
            instrument_id=planted["delisting"],
            type=ActionType.DELISTING,
            ex_date=sessions[delist_i],
            available_at=at(delist_i - 30),
            cash_paise=4000,
        ),
    ]
    by_key = {(a.instrument_id, a.ex_date): a for a in actions}

    instruments: list[Instrument] = []
    bars: list[Bar] = []
    membership: list[MembershipEvent] = []
    for number, iid in enumerate(ids):
        delisted = sessions[delist_i] if iid == planted["delisting"] else None
        instruments.append(
            Instrument(
                id=iid, symbol=iid, sector=_SECTORS[number % 4], active_from=sessions[0], active_to=delisted
            )
        )
        joins = 120 if iid == late_joiner else 0
        membership.append(
            MembershipEvent(
                instrument_id=iid,
                change="add",
                effective_date=sessions[joins],
                available_at=at(max(joins - 5, 0)),
            )
        )
        if delisted:
            membership.append(
                MembershipEvent(
                    instrument_id=iid,
                    change="remove",
                    effective_date=delisted,
                    available_at=at(delist_i - 30),
                )
            )
        price = 40_000 + rng.randrange(0, 160_000)  # paise
        drift = rng.uniform(-0.0004, 0.0012)
        volume_base = 200 if iid == illiquid else 600_000
        for i, session in enumerate(sessions):
            if delisted and session >= delisted:
                break
            previous = price
            action = by_key.get((iid, session))
            if action and action.type in (ActionType.SPLIT, ActionType.BONUS):
                previous = previous * action.ratio_den // action.ratio_num
            elif action and action.type is ActionType.DIVIDEND:
                previous -= action.cash_paise
            # A shared momentum-crash window so the baseline has a known weak regime.
            crash = -0.012 if 380 <= i < 410 and drift > 0.0004 else 0.0
            price = max(1_000, round(previous * (1 + drift + crash + rng.gauss(0, 0.014))))
            opening = max(1_000, round(previous * (1 + rng.gauss(0, 0.004))))
            if iid == ids[8] and i == 330:  # large opening gap
                opening = round(previous * 1.12)
                price = round(previous * 1.11)
            high = round(max(opening, price) * (1 + abs(rng.gauss(0, 0.004))))
            low = max(1, round(min(opening, price) * (1 - abs(rng.gauss(0, 0.004)))))
            volume = int(volume_base * rng.uniform(0.6, 1.5))
            if iid == planted["gap"] and i in (350, 351):
                continue
            halted = iid == planted["halt"] and 360 <= i < 365
            available = at(i)
            if iid == planted["late"] and i == 365:
                available = at(i + 2)
            bars.append(
                Bar(
                    instrument_id=iid,
                    session=session,
                    available_at=available,
                    open=None if (iid == planted["missing_open"] and i % 97 == 0) or halted else opening,
                    high=high,
                    low=low,
                    close=price,
                    volume=0 if halted else volume,
                    halted=halted,
                )
            )
    return Dataset(
        kind=DataKind.SYNTHETIC,
        provider_id="synthetic",
        sessions=tuple(sessions),
        instruments=tuple(instruments),
        bars=tuple(bars),
        actions=tuple(actions),
        membership=tuple(membership),
    )
