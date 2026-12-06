from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from math import isfinite, pow

from app.pricing import PRICE_SCALE, calculate_dirty_price, generate_cash_flows
from app.schemas import BondInput, CashFlow, YieldCurvePoint


def risk_metrics(
    bond: BondInput,
    market_yield: float,
    flows: list[CashFlow] | None = None,
) -> tuple[float, float, float, Decimal]:
    if not isfinite(market_yield) or market_yield <= -1:
        raise ValueError("yield must be finite and greater than -1")
    resolved_flows = flows if flows is not None else generate_cash_flows(bond)
    total_pv = 0.0
    weighted_time = 0.0
    convexity_numerator = 0.0
    for flow in resolved_flows:
        if flow.year_fraction < 0:
            continue
        discount = pow(1 + market_yield, flow.year_fraction)
        present_value = float(flow.amount) / discount
        total_pv += present_value
        weighted_time += flow.year_fraction * present_value
        convexity_numerator += flow.year_fraction * (flow.year_fraction + 1) * present_value
    macaulay = weighted_time / total_pv
    modified = macaulay / (1 + market_yield)
    convexity = convexity_numerator / (total_pv * pow(1 + market_yield, 2))
    bump = 0.0001
    up = calculate_dirty_price(resolved_flows, market_yield + bump)
    if market_yield - bump > -1:
        down = calculate_dirty_price(resolved_flows, market_yield - bump)
        dv01 = ((down - up) / Decimal("2")).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    else:
        base = calculate_dirty_price(resolved_flows, market_yield)
        dv01 = (base - up).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    return macaulay, modified, convexity, dv01


def curve_price(
    bond: BondInput,
    curve: list[YieldCurvePoint],
    credit_spread: float,
    flows: list[CashFlow] | None = None,
) -> tuple[Decimal, list[float]]:
    if not isfinite(credit_spread) or credit_spread <= -1:
        raise ValueError("creditSpread must be finite and greater than -1")
    resolved_flows = flows if flows is not None else generate_cash_flows(bond)
    present_value = Decimal("0")
    discount_factors: list[float] = []
    with localcontext() as context:
        context.prec = 20
        for flow in resolved_flows:
            if flow.year_fraction < 0:
                continue
            rate = interpolate_zero_rate(curve, flow.year_fraction) + credit_spread
            if not isfinite(rate) or rate <= -1:
                raise ValueError("effective curve rate must be finite and greater than -1")
            compounding = pow(1 + rate, flow.year_fraction)
            if not isfinite(compounding) or compounding <= 0:
                raise ValueError("Discount factor must be finite and positive")
            discount_factors.append(1.0 / compounding)
            present_value += flow.amount / Decimal(str(compounding))
    return present_value.quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN), discount_factors


def interpolate_zero_rate(curve: list[YieldCurvePoint], maturity: float) -> float:
    if maturity <= curve[0].maturity_years:
        return curve[0].zero_rate
    if maturity >= curve[-1].maturity_years:
        return curve[-1].zero_rate
    for left, right in zip(curve, curve[1:]):
        if left.maturity_years <= maturity <= right.maturity_years:
            weight = (maturity - left.maturity_years) / (right.maturity_years - left.maturity_years)
            return left.zero_rate + weight * (right.zero_rate - left.zero_rate)
    raise ValueError("Curve interpolation failed")
