from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from math import isfinite, pow

from app.day_count import year_fraction
from app.schemas import BondInput, CashFlow, StubType

PRICE_SCALE = Decimal("0.000001")
DEMAND_SCALE = Decimal("0.000000000001")


def generate_cash_flows(bond: BondInput) -> list[CashFlow]:
    months_step = 12 // bond.frequency.payments_per_year
    coupon = (bond.face_value * bond.coupon_rate / bond.frequency.payments_per_year).quantize(
        Decimal("0.00000001"), rounding=ROUND_HALF_EVEN
    )
    preserve_end_of_month = (
        bond.issue_date.day == monthrange(bond.issue_date.year, bond.issue_date.month)[1]
    )
    previous_coupon_date = bond.issue_date
    current = _add_months(bond.issue_date, months_step, preserve_end_of_month)
    coupon_dates: list[date] = []

    while current < bond.maturity_date:
        coupon_dates.append(current)
        previous_coupon_date = current
        current = _add_months(current, months_step, preserve_end_of_month)

    if current != bond.maturity_date and bond.stub_type is StubType.LONG_FINAL and coupon_dates:
        coupon_dates.pop()
        previous_coupon_date = coupon_dates[-1] if coupon_dates else bond.issue_date

    flows: list[CashFlow] = [
        CashFlow(
            payment_date=payment_date,
            amount=coupon,
            year_fraction=year_fraction(
                bond.settlement_date, payment_date, bond.day_count_convention
            ),
        )
        for payment_date in coupon_dates
    ]

    final_coupon = (
        coupon
        if current == bond.maturity_date
        else bond.face_value
        * bond.coupon_rate
        * Decimal(
            str(year_fraction(previous_coupon_date, bond.maturity_date, bond.day_count_convention))
        )
    )
    flows.append(
        CashFlow(
            payment_date=bond.maturity_date,
            amount=final_coupon + bond.face_value,
            year_fraction=year_fraction(
                bond.settlement_date, bond.maturity_date, bond.day_count_convention
            ),
        )
    )
    return flows


def calculate_dirty_price(flows: list[CashFlow], market_yield: float) -> Decimal:
    _validate_yield(market_yield)
    return _present_value(flows, market_yield).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)


def calculate_accrued_interest(
    bond: BondInput, flows: list[CashFlow] | None = None
) -> Decimal:
    flows = flows if flows is not None else generate_cash_flows(bond)
    next_coupon = next((flow for flow in flows if flow.payment_date >= bond.settlement_date), None)
    if next_coupon is None:
        raise ValueError("No coupon follows settlementDate")
    if next_coupon.payment_date == bond.settlement_date:
        return Decimal("0").quantize(PRICE_SCALE)

    previous_coupon = bond.issue_date
    for flow in flows:
        if flow.payment_date < next_coupon.payment_date:
            previous_coupon = flow.payment_date
        else:
            break
    period = year_fraction(previous_coupon, next_coupon.payment_date, bond.day_count_convention)
    elapsed = year_fraction(previous_coupon, bond.settlement_date, bond.day_count_convention)
    coupon_amount = (
        next_coupon.amount - bond.face_value
        if next_coupon.payment_date == bond.maturity_date
        else next_coupon.amount
    )
    return (coupon_amount * Decimal(str(elapsed / period))).quantize(
        PRICE_SCALE, rounding=ROUND_HALF_EVEN
    )


def calculate_clean_price(
    bond: BondInput,
    market_yield: float,
    flows: list[CashFlow] | None = None,
    dirty_price: Decimal | None = None,
    accrued_interest: Decimal | None = None,
) -> Decimal:
    resolved_flows = flows if flows is not None else generate_cash_flows(bond)
    resolved_dirty = (
        dirty_price
        if dirty_price is not None
        else calculate_dirty_price(resolved_flows, market_yield)
    )
    resolved_accrued = (
        accrued_interest
        if accrued_interest is not None
        else calculate_accrued_interest(bond, resolved_flows)
    )
    return (resolved_dirty - resolved_accrued).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)


def calculate_ytm(flows: list[CashFlow], target_price: float) -> float:
    if not isfinite(target_price) or target_price <= 0:
        raise ValueError("targetPrice must be finite and greater than zero")
    if not flows or not any(flow.year_fraction >= 0 for flow in flows):
        raise ValueError("At least one future cash flow is required")

    tolerance = max(1e-13, target_price * 1e-13)
    low, high = -0.999999999, 0.05
    if _price_at_yield(flows, low) < target_price:
        raise ValueError("targetPrice is outside the solvable YTM range")
    while _price_at_yield(flows, high) > target_price and high < 1_000_000:
        high = high * 2 + 0.05
    if _price_at_yield(flows, high) > target_price:
        raise ValueError("targetPrice is outside the solvable YTM range")

    current = max(low, min(high, 0.05))
    for _ in range(100):
        price = _price_at_yield(flows, current)
        difference = price - target_price
        if abs(difference) <= tolerance:
            return current
        if difference > 0:
            low = current
        else:
            high = current
        derivative = _derivative_at_yield(flows, current)
        newton = current - difference / derivative if derivative else float("nan")
        current = newton if isfinite(newton) and low < newton < high else low + (high - low) / 2

    result = low + (high - low) / 2
    if abs(_price_at_yield(flows, result) - target_price) <= tolerance * 10:
        return result
    raise ValueError("YTM solver did not converge")


def calculate_demand(
    reference_demand: Decimal, reference_price: Decimal, current_price: Decimal, elasticity: Decimal
) -> Decimal:
    try:
        factor = pow(float(current_price / reference_price), -float(elasticity))
    except OverflowError as exc:
        raise ValueError("Calculated demand factor is not finite") from exc
    if not isfinite(factor):
        raise ValueError("Calculated demand factor is not finite")
    return (reference_demand * Decimal(str(factor))).quantize(
        DEMAND_SCALE, rounding=ROUND_HALF_EVEN
    )


def _present_value(flows: list[CashFlow], market_yield: float) -> Decimal:
    if not flows:
        raise ValueError("At least one cash flow is required")
    value = Decimal("0")
    with localcontext() as context:
        context.prec = 20
        for flow in flows:
            if not isfinite(flow.year_fraction):
                raise ValueError("Cash flows must contain finite values")
            if flow.year_fraction >= 0:
                try:
                    discount = pow(1 + market_yield, flow.year_fraction)
                except OverflowError as exc:
                    raise ValueError("Discount factor must be finite and positive") from exc
                if not isfinite(discount) or discount <= 0:
                    raise ValueError("Discount factor must be finite and positive")
                value += flow.amount / Decimal(str(discount))
    return value


def _price_at_yield(flows: list[CashFlow], market_yield: float) -> float:
    return float(_present_value(flows, market_yield))


def _derivative_at_yield(flows: list[CashFlow], market_yield: float) -> float:
    return sum(
        -flow.year_fraction
        * float(flow.amount)
        / (pow(1 + market_yield, flow.year_fraction) * (1 + market_yield))
        for flow in flows
        if flow.year_fraction >= 0
    )


def _validate_yield(value: float) -> None:
    if not isfinite(value) or value <= -1:
        raise ValueError("yield must be finite and greater than -1")


def _add_months(value: date, months: int, preserve_end_of_month: bool) -> date:
    total_months = value.year * 12 + value.month - 1 + months
    year, month_index = divmod(total_months, 12)
    month = month_index + 1
    last_day = monthrange(year, month)[1]
    return date(year, month, last_day if preserve_end_of_month else min(value.day, last_day))
