import json
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from math import pow
from pathlib import Path

import pytest

from app.day_count import year_fraction
from app.pricing import (
    PRICE_SCALE,
    calculate_accrued_interest,
    calculate_clean_price,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import BondInput, DayCountConvention, StubType

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "market_data.json").read_text(encoding="utf-8")
)


def _bond(**overrides: object) -> BondInput:
    payload: dict[str, object] = {
        "faceValue": "100",
        "couponRate": "0.05",
        "issueDate": "2023-01-01",
        "maturityDate": "2025-01-01",
        "settlementDate": "2023-01-01",
        "frequency": "ANNUAL",
        "dayCountConvention": "THIRTY_360",
    }
    payload.update(overrides)
    return BondInput.model_validate(payload)


def test_known_answer_reference_fixture():
    case = FIXTURES["reference_annual_act365"]
    bond = BondInput.model_validate(case["bond"])
    flows = generate_cash_flows(bond)
    dirty = calculate_dirty_price(flows, case["marketYield"])
    accrued = calculate_accrued_interest(bond, flows)
    clean = calculate_clean_price(bond, case["marketYield"], flows=flows)
    assert dirty == Decimal(case["expected"]["dirtyPrice"])
    assert accrued == Decimal(case["expected"]["accruedInterest"])
    assert clean == Decimal(case["expected"]["cleanPrice"])
    assert clean + accrued == dirty


def test_par_bond_on_coupon_date():
    case = FIXTURES["par_bond_on_coupon_date"]
    bond = BondInput.model_validate(case["bond"])
    flows = generate_cash_flows(bond)
    dirty = calculate_dirty_price(flows, case["marketYield"])
    accrued = calculate_accrued_interest(bond, flows)
    clean = calculate_clean_price(bond, case["marketYield"], flows=flows)
    assert dirty == Decimal(case["expected"]["dirtyPrice"])
    assert accrued == Decimal(case["expected"]["accruedInterest"])
    assert clean == Decimal(case["expected"]["cleanPrice"])


def test_zero_coupon_closed_form_pricing():
    case = FIXTURES["zero_coupon_closed_form"]
    bond = BondInput.model_validate(case["bond"])
    y = case["marketYield"]
    flows = generate_cash_flows(bond)
    assert all(flow.amount == Decimal("0") for flow in flows[:-1])
    assert flows[-1].amount == bond.face_value
    t = flows[-1].year_fraction
    expected_closed_form = (bond.face_value / Decimal(str(pow(1 + y, t)))).quantize(
        PRICE_SCALE, rounding=ROUND_HALF_EVEN
    )
    assert calculate_dirty_price(flows, y) == expected_closed_form
    assert calculate_accrued_interest(bond, flows) == Decimal("0.000000")


def test_pv_of_every_future_cash_flow_equals_dirty_price():
    bond = _bond(
        faceValue="1000",
        couponRate="0.065",
        frequency="SEMI_ANNUAL",
        settlementDate="2023-09-15",
        maturityDate="2027-01-01",
        dayCountConvention="ACT_365F",
    )
    y = 0.0525
    flows = generate_cash_flows(bond)
    dirty = calculate_dirty_price(flows, y)
    manual_pv = sum(
        flow.amount / Decimal(str(pow(1 + y, flow.year_fraction)))
        for flow in flows
        if flow.year_fraction >= 0
    ).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    assert dirty == manual_pv
    assert calculate_ytm(flows, float(dirty)) == pytest.approx(y, abs=1e-7)


@pytest.mark.parametrize(
    ("start", "end", "convention", "expected"),
    [
        # ACT/360 money-market basis
        (date(2023, 1, 1), date(2023, 7, 1), DayCountConvention.ACT_360, 181 / 360),
        (date(2024, 1, 1), date(2024, 7, 1), DayCountConvention.ACT_360, 182 / 360),
        # Explicit ACT/365F (Fixed) vs ACT/365
        (date(2024, 1, 1), date(2025, 1, 1), DayCountConvention.ACT_365F, 366 / 365),
        (date(2024, 1, 1), date(2025, 1, 1), DayCountConvention.ACT_365, 366 / 365),
        # 30E/360 European: both 31st days clamp to 30 independently
        (date(2023, 1, 31), date(2023, 3, 31), DayCountConvention.THIRTY_E_360, 60 / 360),
        (date(2023, 2, 28), date(2023, 3, 31), DayCountConvention.THIRTY_E_360, 32 / 360),
        # US 30/360: end day 31 only clamps to 30 when adjusted start day >= 30
        (date(2023, 2, 28), date(2023, 3, 31), DayCountConvention.THIRTY_360, 33 / 360),
        (date(2023, 1, 31), date(2023, 3, 31), DayCountConvention.THIRTY_360, 60 / 360),
        # ACT/ACT across leap-year boundary (2024 leap, 2025 non-leap)
        (
            date(2024, 12, 31),
            date(2025, 1, 2),
            DayCountConvention.ACT_ACT,
            1 / 366 + 1 / 365,
        ),
    ],
)
def test_all_day_count_conventions_and_leap_february_cases(start, end, convention, expected):
    assert year_fraction(start, end, convention) == pytest.approx(expected, rel=1e-12)


def test_short_and_long_final_stubs():
    # 14-month annual bond: 2023-01-01 -> 2024-03-01
    short_stub = _bond(
        issueDate="2023-01-01",
        maturityDate="2024-03-01",
        settlementDate="2023-01-01",
        frequency="ANNUAL",
        dayCountConvention="ACT_360",
        stubType=StubType.SHORT_FINAL,
    )
    short_flows = generate_cash_flows(short_stub)
    assert [f.payment_date for f in short_flows] == [date(2024, 1, 1), date(2024, 3, 1)]
    assert short_flows[0].amount == Decimal("5.00000000")
    expected_short_stub_coupon = Decimal("100") * Decimal("0.05") * Decimal(str(60 / 360))
    assert short_flows[1].amount == expected_short_stub_coupon + Decimal("100")

    long_stub = _bond(
        issueDate="2023-01-01",
        maturityDate="2024-03-01",
        settlementDate="2023-01-01",
        frequency="ANNUAL",
        dayCountConvention="ACT_360",
        stubType=StubType.LONG_FINAL,
    )
    long_flows = generate_cash_flows(long_stub)
    assert [f.payment_date for f in long_flows] == [date(2024, 3, 1)]
    expected_long_stub_coupon = Decimal("100") * Decimal("0.05") * Decimal(str(425 / 360))
    assert long_flows[0].amount == expected_long_stub_coupon + Decimal("100")


def test_end_of_february_leap_year_schedule_and_settlement_boundaries():
    # End-of-February issue on leap day 2024-02-29 preserves month-ends
    leap_bond = _bond(
        issueDate="2024-02-29",
        maturityDate="2026-02-28",
        settlementDate="2024-08-31",  # Exact coupon date
        frequency="SEMI_ANNUAL",
        dayCountConvention="ACT_365F",
    )
    flows = generate_cash_flows(leap_bond)
    assert [f.payment_date for f in flows] == [
        date(2024, 8, 31),
        date(2025, 2, 28),
        date(2025, 8, 31),
        date(2026, 2, 28),
    ]
    # Settlement on coupon date: accrued interest is strictly zero
    assert calculate_accrued_interest(leap_bond, flows) == Decimal("0.000000")

    # Settlement at maturity date (also a coupon date): accrued == 0, cum-coupon dirty == clean
    at_maturity = _bond(
        issueDate="2024-02-29",
        maturityDate="2026-02-28",
        settlementDate="2026-02-28",
        frequency="SEMI_ANNUAL",
        dayCountConvention="ACT_365F",
    )
    mat_flows = generate_cash_flows(at_maturity)
    assert calculate_accrued_interest(at_maturity, mat_flows) == Decimal("0.000000")
    assert calculate_dirty_price(mat_flows, 0.05) == Decimal("102.500000")
    assert calculate_clean_price(at_maturity, 0.05, flows=mat_flows) == Decimal("102.500000")
