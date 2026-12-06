import os
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from math import pow

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.analytics import curve_price, risk_metrics
from app.day_count import year_fraction
from app.pricing import (
    DEMAND_SCALE,
    PRICE_SCALE,
    _present_value,
    calculate_accrued_interest,
    calculate_clean_price,
    calculate_demand,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import BondInput, DayCountConvention, PaymentFrequency, YieldCurvePoint

settings.register_profile("ci", max_examples=200, deadline=None)
settings.register_profile("full", max_examples=10_000, deadline=None)
settings.load_profile(os.getenv("YUBI_HYPOTHESIS_PROFILE", "ci"))

ql = pytest.importorskip("QuantLib", reason="QuantLib not installed")


def _to_ql_date(value: date) -> "ql.Date":
    return ql.Date(value.day, value.month, value.year)


def _ql_day_counter(convention: DayCountConvention) -> "ql.DayCounter":
    # Explicit mapping of supported unadjusted conventions (no holiday calendar shifts).
    mapping: dict[DayCountConvention, ql.DayCounter] = {
        DayCountConvention.THIRTY_E_360: ql.Thirty360(ql.Thirty360.European),
        DayCountConvention.THIRTY_360: ql.Thirty360(ql.Thirty360.USA),
        DayCountConvention.ACT_360: ql.Actual360(),
        DayCountConvention.ACT_365: ql.Actual365Fixed(),
        DayCountConvention.ACT_365F: ql.Actual365Fixed(),
        DayCountConvention.ACT_ACT: ql.ActualActual(ql.ActualActual.ISDA),
    }
    return mapping[convention]


def _ql_frequency(frequency: PaymentFrequency) -> int:
    return {
        PaymentFrequency.ANNUAL: ql.Annual,
        PaymentFrequency.SEMI_ANNUAL: ql.Semiannual,
        PaymentFrequency.QUARTERLY: ql.Quarterly,
    }[frequency]


@pytest.mark.parametrize(
    ("convention", "frequency", "issue", "maturity", "settlement", "coupon", "market_yield"),
    [
        # 30E/360 aligns across all regular frequencies (period year fraction == 1/freq)
        (
            DayCountConvention.THIRTY_E_360,
            PaymentFrequency.ANNUAL,
            date(2023, 1, 1),
            date(2028, 1, 1),
            date(2023, 4, 15),
            "0.05",
            0.045,
        ),
        (
            DayCountConvention.THIRTY_E_360,
            PaymentFrequency.SEMI_ANNUAL,
            date(2023, 1, 1),
            date(2026, 1, 1),
            date(2023, 4, 1),
            "0.06",
            0.05,
        ),
        (
            DayCountConvention.THIRTY_E_360,
            PaymentFrequency.QUARTERLY,
            date(2023, 1, 1),
            date(2025, 1, 1),
            date(2023, 8, 10),
            "0.04",
            0.055,
        ),
        # Annual ACT/365F aligns with QuantLib when year has 365 days (coupon == face * rate)
        (
            DayCountConvention.ACT_365F,
            PaymentFrequency.ANNUAL,
            date(2023, 1, 1),
            date(2024, 1, 1),
            date(2023, 4, 1),
            "0.05",
            0.05,
        ),
    ],
)
def test_quantlib_differential_pricing_accrued_and_ytm(
    convention: DayCountConvention,
    frequency: PaymentFrequency,
    issue: date,
    maturity: date,
    settlement: date,
    coupon: str,
    market_yield: float,
):
    bond = BondInput(
        faceValue=Decimal("100"),
        couponRate=Decimal(coupon),
        issueDate=issue,
        maturityDate=maturity,
        settlementDate=settlement,
        frequency=frequency,
        dayCountConvention=convention,
    )
    ql_settlement = _to_ql_date(settlement)
    ql.Settings.instance().evaluationDate = ql_settlement
    dc = _ql_day_counter(convention)
    schedule = ql.Schedule(
        _to_ql_date(issue),
        _to_ql_date(maturity),
        ql.Period(_ql_frequency(frequency)),
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Forward,
        False,
    )
    ql_bond = ql.FixedRateBond(0, 100.0, schedule, [float(coupon)], dc)

    flows = generate_cash_flows(bond)
    unrounded_dirty = float(_present_value(flows, market_yield))
    ql_dirty = ql_bond.dirtyPrice(market_yield, dc, ql.Compounded, ql.Annual)
    ql_clean = ql_bond.cleanPrice(market_yield, dc, ql.Compounded, ql.Annual)
    ql_accrued = ql_bond.accruedAmount(ql_settlement)
    unrounded_accrued = ql_dirty - ql_clean

    # Unrounded PV minus unrounded accrued matches QuantLib clean price <= 1e-8
    assert abs((unrounded_dirty - unrounded_accrued) - ql_clean) <= 1e-8
    # API-rounded accrued interest and clean price match QuantLib rounded to engine scale (1e-6)
    assert calculate_accrued_interest(bond, flows) == Decimal(str(ql_accrued)).quantize(
        PRICE_SCALE, rounding=ROUND_HALF_EVEN
    )
    assert calculate_clean_price(bond, market_yield, flows=flows) == Decimal(
        str(ql_clean)
    ).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    # YTM round trip from unrounded PV achieves <= 1e-10
    assert calculate_ytm(flows, unrounded_dirty) == pytest.approx(market_yield, abs=1e-10)


def test_quantlib_year_fraction_parity_and_documented_exclusions():
    # Documented convention parity: ACT/360, ACT/365F, ACT/ACT(ISDA), 30E/360
    start, end = date(2023, 1, 31), date(2024, 3, 15)
    for conv in (
        DayCountConvention.ACT_360,
        DayCountConvention.ACT_365F,
        DayCountConvention.ACT_ACT,
        DayCountConvention.THIRTY_E_360,
    ):
        dc = _ql_day_counter(conv)
        assert year_fraction(start, end, conv) == pytest.approx(
            dc.yearFraction(_to_ql_date(start), _to_ql_date(end)), abs=1e-12
        )

    # Documented scope difference: for sub-annual ACT/365F, YUBI pays fixed rate/freq coupons
    # whereas QuantLib FixedRateBond accrues actual_days/365 per coupon period; we explicitly skip
    # blind FixedRateBond price comparison for sub-annual ACT/* schedules.
    frac = year_fraction(date(2023, 1, 1), date(2023, 7, 1), DayCountConvention.ACT_365F)
    assert frac == pytest.approx(181 / 365)


@st.composite
def valid_bonds(draw: st.DrawFn) -> BondInput:
    issue_year = draw(st.integers(min_value=2015, max_value=2030))
    issue_month = draw(st.integers(min_value=1, max_value=12))
    issue_day = draw(st.integers(min_value=1, max_value=28))
    issue = date(issue_year, issue_month, issue_day)
    years = draw(st.integers(min_value=1, max_value=20))
    maturity = date(issue_year + years, issue_month, issue_day)
    max_offset = (maturity - issue).days - 1
    offset = draw(st.integers(min_value=0, max_value=max_offset))
    settlement = issue + timedelta(days=offset)
    face = Decimal(str(draw(st.sampled_from([100, 1000, 5000]))))
    coupon_bps = draw(st.integers(min_value=0, max_value=1200))
    coupon = (Decimal(coupon_bps) / Decimal("10000")).quantize(Decimal("0.0001"))
    frequency = draw(st.sampled_from(list(PaymentFrequency)))
    convention = draw(st.sampled_from(list(DayCountConvention)))
    return BondInput(
        faceValue=face,
        couponRate=coupon,
        issueDate=issue,
        maturityDate=maturity,
        settlementDate=settlement,
        frequency=frequency,
        dayCountConvention=convention,
    )


@given(
    bond=valid_bonds(),
    y1=st.floats(min_value=-0.05, max_value=0.25, allow_nan=False, allow_infinity=False),
    delta=st.floats(min_value=0.0005, max_value=0.10, allow_nan=False, allow_infinity=False),
)
def test_hypothesis_pricing_monotonicity_convexity_and_round_trips(
    bond: BondInput, y1: float, delta: float
):
    y2 = y1 + delta
    flows = generate_cash_flows(bond)
    p1 = calculate_dirty_price(flows, y1)
    p2 = calculate_dirty_price(flows, y2)

    # Strictly decreasing dirty price as yield rises
    assert p2 < p1

    # Dirty == clean + accrued within rounding tolerance (<= 1e-6)
    accrued = calculate_accrued_interest(bond, flows)
    clean = calculate_clean_price(bond, y1, flows=flows)
    assert abs((clean + accrued) - p1) <= PRICE_SCALE

    # PV of all future cash flows matches dirty price
    pv = sum(
        flow.amount / Decimal(str(pow(1 + y1, flow.year_fraction)))
        for flow in flows
        if flow.year_fraction >= 0
    ).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    assert pv == p1

    # Positive convexity
    macaulay, modified, convexity, dv01 = risk_metrics(bond, y1, flows=flows)
    assert macaulay > 0
    assert modified > 0
    assert convexity > 0
    assert dv01 >= Decimal("0")

    # Yield -> price -> yield and price -> yield -> price round trips
    unrounded_pv = float(_present_value(flows, y1))
    recovered_y = calculate_ytm(flows, unrounded_pv)
    assert recovered_y == pytest.approx(y1, abs=1e-10)
    re_priced = float(_present_value(flows, recovered_y))
    assert re_priced == pytest.approx(unrounded_pv, rel=1e-9, abs=1e-9)


@given(
    bond=valid_bonds(),
    y=st.floats(min_value=0.0, max_value=0.20, allow_nan=False, allow_infinity=False),
)
def test_hypothesis_duration_convexity_dv01_match_finite_differences(bond: BondInput, y: float):
    flows = generate_cash_flows(bond)
    macaulay, modified, convexity, dv01 = risk_metrics(bond, y, flows=flows)
    h = 1e-5
    p0 = float(_present_value(flows, y))
    p_up = float(_present_value(flows, y + h))
    p_dn = float(_present_value(flows, y - h))

    fd_modified = -(p_up - p_dn) / (2 * h * p0)
    fd_convexity = (p_up - 2 * p0 + p_dn) / (h * h * p0)
    assert modified == pytest.approx(fd_modified, rel=1e-5, abs=1e-5)
    assert convexity == pytest.approx(fd_convexity, rel=1e-3, abs=1e-3)
    assert macaulay == pytest.approx(modified * (1 + y), rel=1e-9)

    bp = 0.0001
    fd_dv01 = (float(_present_value(flows, y - bp)) - float(_present_value(flows, y + bp))) / 2.0
    assert float(dv01) == pytest.approx(fd_dv01, abs=2e-6)


@given(
    q0=st.decimals(min_value="1", max_value="100000", places=2),
    p0=st.decimals(min_value="10", max_value="1000", places=2),
    p=st.decimals(min_value="10", max_value="1000", places=2),
    e=st.decimals(min_value="0", max_value="5", places=2),
)
def test_hypothesis_demand_elasticity_derivative_and_sign(
    q0: Decimal, p0: Decimal, p: Decimal, e: Decimal
):
    q = calculate_demand(q0, p0, p, e)
    assert q > 0
    dp = Decimal("0.001")
    q_up = calculate_demand(q0, p0, p + dp, e)
    q_dn = calculate_demand(q0, p0, p - dp, e)
    fd_deriv = float(q_up - q_dn) / (2 * float(dp))
    analytic_deriv = -float(e) * float(q) / float(p)
    # Each rounded output has +/- 0.5 * DEMAND_SCALE error, so central-difference
    # rounding resolution is DEMAND_SCALE / (2 * dp) = 5e-10.
    rounding_tol = float(DEMAND_SCALE) / (2 * float(dp))
    assert abs(fd_deriv - analytic_deriv) <= max(abs(analytic_deriv) * 1e-4, rounding_tol * 2)
    if e == 0:
        assert fd_deriv == 0.0
    elif abs(analytic_deriv) > rounding_tol * 4:
        assert fd_deriv < 0
    else:
        assert fd_deriv <= 0.0


def test_mutation_style_directional_perturbations():
    base_bond = BondInput(
        faceValue=Decimal("100"),
        couponRate=Decimal("0.05"),
        issueDate=date(2023, 1, 1),
        maturityDate=date(2028, 1, 1),
        settlementDate=date(2023, 1, 1),
        frequency=PaymentFrequency.SEMI_ANNUAL,
        dayCountConvention=DayCountConvention.THIRTY_360,
    )
    base_flows = generate_cash_flows(base_bond)
    base_price = calculate_dirty_price(base_flows, 0.06)

    # Higher coupon -> higher price
    higher_coupon = base_bond.model_copy(update={"coupon_rate": Decimal("0.06")})
    assert calculate_dirty_price(generate_cash_flows(higher_coupon), 0.06) > base_price

    # Longer maturity on a discount bond -> lower price
    longer_maturity = base_bond.model_copy(update={"maturity_date": date(2033, 1, 1)})
    assert calculate_dirty_price(generate_cash_flows(longer_maturity), 0.06) < base_price

    # Higher yield -> lower price
    assert calculate_dirty_price(base_flows, 0.07) < base_price

    # Higher curve node and higher spread -> lower curve price
    base_curve = [
        YieldCurvePoint(maturityYears=1, zeroRate=0.03),
        YieldCurvePoint(maturityYears=5, zeroRate=0.04),
    ]
    shocked_curve = [
        YieldCurvePoint(maturityYears=1, zeroRate=0.035),
        YieldCurvePoint(maturityYears=5, zeroRate=0.045),
    ]
    c_base, _ = curve_price(base_bond, base_curve, 0.01, flows=base_flows)
    c_spread, _ = curve_price(base_bond, base_curve, 0.02, flows=base_flows)
    c_node, _ = curve_price(base_bond, shocked_curve, 0.01, flows=base_flows)
    assert c_spread < c_base
    assert c_node < c_base
