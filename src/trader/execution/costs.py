"""Dated NSE delivery charges. Statutory levies are kept apart from variable friction.

Sources (checked 2026-12-23): NSE "SEBI Turnover Fees, STT and Other levies" page; NSE circular
NSE/FA/73061 (27 Feb 2026) for exchange charge and IPFT; STT Rules 2004 rule 4 (value and tax round
to the nearest rupee, 50 paise up); zerodha.com/charges for the GST base.
UNVERIFIED against a contract note: stamp-duty rounding per trade, paisa rounding of the other lines,
the GST base and depository (DP) charges (broker specific, default zero). FEE_ACCURACY therefore
stays "unverified", which restricts simulation to synthetic data (see require_fee_scope).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from trader.domain import DataKind
from trader.errors import ValidationFailed

CHARGES_VERSION = "nse-delivery-charges-v2"
FEE_ACCURACY = "unverified"  # change only with a reconciled genuine contract note


@dataclass(frozen=True)
class Levies:
    id: str
    effective_from: date
    effective_to: date | None
    stt_buy: Decimal
    stt_sell: Decimal
    exchange: Decimal
    ipft: Decimal
    sebi: Decimal
    stamp_buy: Decimal
    gst: Decimal


def _levies(name: str, start: date, end: date | None, exchange: str, ipft: str) -> Levies:
    return Levies(
        name,
        start,
        end,
        Decimal("0.001"),
        Decimal("0.001"),
        Decimal(exchange),
        Decimal(ipft),
        Decimal("0.000001"),
        Decimal("0.00015"),
        Decimal("0.18"),
    )


SCHEDULES = (
    _levies("nse-delivery-2024-10", date(2024, 10, 1), date(2026, 2, 28), "0.0000297", "0.000001"),
    _levies("nse-delivery-2026-03", date(2026, 3, 1), None, "0.000030699", "0.000000001"),
)


@dataclass(frozen=True)
class Friction:
    """Assumptions about execution quality and broker pricing. Stress these, not the levies."""

    slippage_bps: int = 5
    brokerage_bps: int = 0
    dp_charge_paise: int = 0


def require_fee_scope(kind: DataKind) -> None:
    if FEE_ACCURACY != "verified" and kind is not DataKind.SYNTHETIC:
        raise ValidationFailed(
            "FEE_ACCURACY_UNVERIFIED: charges are not reconciled with a contract note, "
            "so simulation is limited to synthetic data"
        )


def schedule_for(session: date) -> Levies:
    for item in SCHEDULES:
        if item.effective_from <= session and (item.effective_to is None or session <= item.effective_to):
            return item
    raise ValueError(f"no charge schedule covers {session}; refusing to guess")


def fill_price(reference_paise: int, side: str, friction: Friction) -> int:
    """Slippage moves the price against the trader, rounded adversely."""
    factor = Decimal(friction.slippage_bps) / 10_000
    if side == "buy":
        return int((reference_paise * (1 + factor)).to_integral_value(ROUND_CEILING))
    return int((reference_paise * (1 - factor)).to_integral_value(ROUND_FLOOR))


def charges(
    session: date, side: str, notional_paise: int, friction: Friction, *, first_sell_of_day: bool = True
) -> dict[str, int]:
    if side not in ("buy", "sell") or notional_paise < 0:
        raise ValueError("side must be buy or sell and notional non-negative")
    levy, value = schedule_for(session), Decimal(notional_paise)

    def paise(amount: Decimal) -> int:
        return int(amount.to_integral_value(ROUND_HALF_UP))

    def rupees(amount: Decimal) -> int:
        return paise(amount / 100) * 100

    lines = {
        "brokerage": paise(value * friction.brokerage_bps / 10_000),
        "stt": rupees(rupees(value) * (levy.stt_buy if side == "buy" else levy.stt_sell)),
        "exchange": paise(value * levy.exchange),
        "ipft": paise(value * levy.ipft),
        "sebi": paise(value * levy.sebi),
        "stamp": rupees(value * levy.stamp_buy) if side == "buy" else 0,
        "dp": friction.dp_charge_paise if side == "sell" and first_sell_of_day else 0,
    }
    taxable = lines["brokerage"] + lines["exchange"] + lines["ipft"] + lines["sebi"] + lines["dp"]
    lines["gst"] = paise(taxable * levy.gst)
    return lines
