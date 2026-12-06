from decimal import Decimal

import pytest

from app.analytics import curve_price, interpolate_zero_rate, risk_metrics
from app.pricing import calculate_dirty_price, generate_cash_flows
from app.schemas import BondInput, YieldCurvePoint


def bond(**overrides) -> BondInput:
    payload = {
        "faceValue": 100,
        "couponRate": 0.05,
        "issueDate": "2023-01-01",
        "maturityDate": "2028-01-01",
        "settlementDate": "2023-01-01",
        "frequency": "ANNUAL",
        "dayCountConvention": "THIRTY_360",
    }
    payload.update(overrides)
    return BondInput.model_validate(payload)


def curve() -> list[YieldCurvePoint]:
    return [
        YieldCurvePoint(maturityYears=1, zeroRate=0.03),
        YieldCurvePoint(maturityYears=5, zeroRate=0.04),
        YieldCurvePoint(maturityYears=10, zeroRate=0.045),
    ]


def test_linear_curve_interpolation_and_extrapolation():
    assert interpolate_zero_rate(curve(), 0.5) == 0.03
    assert interpolate_zero_rate(curve(), 3) == 0.035
    assert interpolate_zero_rate(curve(), 7.5) == pytest.approx(0.0425)
    assert interpolate_zero_rate(curve(), 15) == 0.045


def test_risk_metrics_are_positive_and_zero_coupon_matches_maturity():
    macaulay, modified, convexity, dv01 = risk_metrics(bond(), 0.05)
    assert macaulay > modified > 0
    assert convexity > 0
    assert dv01 > 0

    zero_coupon = bond(couponRate="0", maturityDate="2026-01-01")
    z_macaulay, z_modified, _, _ = risk_metrics(zero_coupon, 0.05)
    assert z_macaulay == pytest.approx(3.0, abs=1e-9)
    assert z_modified == pytest.approx(3.0 / 1.05, abs=1e-9)


def test_risk_metrics_handles_extreme_negative_yield_near_lower_bound():
    macaulay, modified, convexity, dv01 = risk_metrics(bond(maturityDate="2024-01-01"), -0.99995)
    assert macaulay > 0
    assert modified > 0
    assert convexity > 0
    assert dv01 > Decimal("0")


def test_credit_spread_and_discount_factors_follow_no_arbitrage():
    without_spread, dfs_base = curve_price(bond(), curve(), 0)
    with_spread, dfs_spread = curve_price(bond(), curve(), 0.01)
    assert with_spread < without_spread
    assert all(0 < df < 1 for df in dfs_base)
    assert all(df_s < df_b for df_s, df_b in zip(dfs_spread, dfs_base))
    assert dfs_base[0] == pytest.approx(1 / 1.03, rel=1e-9)


def test_risk_metrics_rejects_invalid_yield():
    with pytest.raises(ValueError):
        risk_metrics(bond(), -1.0)
    with pytest.raises(ValueError):
        risk_metrics(bond(), float("nan"))


def test_curve_price_skips_past_cash_flows():
    seasoned_bond = bond(settlementDate="2024-06-01")
    price, dfs = curve_price(seasoned_bond, curve(), 0.005)
    assert price > Decimal("0")
    assert len(dfs) == 4
    assert all(0 < df < 1 for df in dfs)


def test_curve_price_rejects_combined_rate_at_or_below_minus_one():
    negative_curve = [
        YieldCurvePoint(maturityYears=1, zeroRate=-0.6),
        YieldCurvePoint(maturityYears=5, zeroRate=-0.6),
    ]
    with pytest.raises(ValueError):
        curve_price(bond(), negative_curve, -0.45)


def test_parallel_rate_shock_reduces_price():
    flows = generate_cash_flows(bond())
    assert calculate_dirty_price(flows, 0.06) < calculate_dirty_price(flows, 0.05)
