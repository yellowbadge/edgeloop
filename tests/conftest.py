from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from trader.data.synthetic import generate
from trader.domain import Bar, DataKind, Dataset, Instrument, MembershipEvent
from trader.orchestration.services import Services


@pytest.fixture(scope="session")
def synthetic():
    return generate(7)


@pytest.fixture
def services(tmp_path):
    return Services(tmp_path)


def weekdays(start: date, count: int) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def flat_dataset(prices: dict[str, int], count: int = 10, actions=()) -> Dataset:
    sessions = weekdays(date(2026, 4, 6), count)
    bars = []
    for iid, price in prices.items():
        for s in sessions:
            bars.append(
                Bar(
                    instrument_id=iid,
                    session=s,
                    available_at=datetime.combine(s, time(10, 30, tzinfo=UTC)),
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=1_000_000,
                )
            )
    return Dataset(
        kind=DataKind.SYNTHETIC,
        provider_id="synthetic",
        sessions=tuple(sessions),
        instruments=tuple(Instrument(id=i, symbol=i, active_from=sessions[0]) for i in prices),
        bars=tuple(bars),
        actions=tuple(actions),
        membership=tuple(
            MembershipEvent(
                instrument_id=i,
                change="add",
                effective_date=sessions[0],
                available_at=datetime.combine(sessions[0], time(10, 30, tzinfo=UTC)),
            )
            for i in prices
        ),
    )
