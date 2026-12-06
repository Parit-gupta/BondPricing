from datetime import date
from decimal import Decimal

import pytest

from app.pricing import (
    calculate_accrued_interest,
    calculate_clean_price,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import BondInput, DayCountConvention, PaymentFrequency


@pytest.fixture
def annual_bond() -> BondInput:
    return BondInput(
        faceValue="100",
        couponRate="0.05",
        issueDate=date(2023, 1, 1),
        maturityDate=date(2024, 1, 1),
        settlementDate=date(2023, 4, 1),
        frequency=PaymentFrequency.ANNUAL,
        dayCountConvention=DayCountConvention.ACT_365,
    )


def test_reference_valuation(annual_bond: BondInput):
    flows = generate_cash_flows(annual_bond)
    assert calculate_dirty_price(flows, 0.05) == Decimal("101.210311")
    assert calculate_accrued_interest(annual_bond) == Decimal("1.232877")
    assert calculate_clean_price(annual_bond, 0.05) == Decimal("99.977434")


def test_ytm_round_trip(annual_bond: BondInput):
    flows = generate_cash_flows(annual_bond)
    price = calculate_dirty_price(flows, 0.05)
    assert calculate_ytm(flows, float(price)) == pytest.approx(0.05, abs=1e-8)


def test_end_of_month_schedule_is_preserved():
    bond = BondInput(
        faceValue="100",
        couponRate="0.04",
        issueDate="2024-01-31",
        maturityDate="2025-01-31",
        settlementDate="2024-02-01",
        frequency="QUARTERLY",
        dayCountConvention="ACT_365",
    )
    assert [flow.payment_date.isoformat() for flow in generate_cash_flows(bond)] == [
        "2024-04-30",
        "2024-07-31",
        "2024-10-31",
        "2025-01-31",
    ]
