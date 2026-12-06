from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.day_count import year_fraction
from app.main import valuation_demand
from app.pricing import (
    calculate_demand,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import (
    BondInput,
    DayCountConvention,
    ValuationDemandInput,
)


def bond(**overrides) -> BondInput:
    values = {
        "faceValue": "100",
        "couponRate": "0.05",
        "issueDate": "2023-01-01",
        "maturityDate": "2028-01-01",
        "settlementDate": "2023-01-01",
        "frequency": "ANNUAL",
        "dayCountConvention": "THIRTY_360",
    }
    values.update(overrides)
    return BondInput.model_validate(values)


@pytest.mark.parametrize(
    ("start", "end", "convention", "expected"),
    [
        (date(2023, 1, 1), date(2023, 1, 1), "ACT_365", 0.0),
        (date(2023, 1, 1), date(2024, 1, 1), "ACT_365", 1.0),
        (date(2020, 1, 1), date(2021, 1, 1), "ACT_365", 366 / 365),
        (date(2020, 1, 1), date(2020, 1, 2), "ACT_ACT", 1 / 366),
        (date(2021, 1, 1), date(2021, 1, 2), "ACT_ACT", 1 / 365),
        (date(2023, 1, 31), date(2023, 3, 1), "THIRTY_360", 31 / 360),
        (date(2023, 2, 28), date(2023, 3, 31), "THIRTY_360", 33 / 360),
        (date(2023, 1, 31), date(2023, 2, 28), "THIRTY_360", 28 / 360),
    ],
)
def test_day_count_reference_boundaries(start, end, convention, expected):
    assert year_fraction(start, end, DayCountConvention(convention)) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("frequency", "maturity", "expected_count"),
    [
        ("ANNUAL", "2024-01-01", 1),
        ("SEMI_ANNUAL", "2024-01-01", 2),
        ("QUARTERLY", "2024-01-01", 4),
        ("ANNUAL", "2028-01-01", 5),
        ("SEMI_ANNUAL", "2028-01-01", 10),
        ("QUARTERLY", "2028-01-01", 20),
    ],
)
def test_cash_flow_counts_by_frequency(frequency, maturity, expected_count):
    assert (
        len(generate_cash_flows(bond(frequency=frequency, maturityDate=maturity))) == expected_count
    )


@pytest.mark.parametrize(
    ("coupon_rate", "market_yield", "relation"),
    [
        ("0.06", 0.04, "premium"),
        ("0.06", 0.08, "discount"),
        ("0.05", 0.05, "par"),
        ("0.00", 0.10, "discount"),
        ("0.08", 0.03, "premium"),
        ("0.02", 0.07, "discount"),
        ("0.05", -0.01, "premium"),
        ("0.00", -0.10, "premium"),
    ],
)
def test_price_follows_coupon_and_yield_direction(coupon_rate, market_yield, relation):
    price = calculate_dirty_price(generate_cash_flows(bond(couponRate=coupon_rate)), market_yield)
    if relation == "premium":
        assert price > Decimal("100")
    elif relation == "discount":
        assert price < Decimal("100")
    else:
        assert price == Decimal("100.000000")


@pytest.mark.parametrize("market_yield", [1.5, 0.05, -0.10, 0.0])
def test_ytm_round_trip(market_yield):
    zero_coupon = bond(couponRate="0", maturityDate="2024-01-01", dayCountConvention="ACT_365")
    flows = generate_cash_flows(zero_coupon)
    price = calculate_dirty_price(flows, market_yield)
    assert calculate_ytm(flows, float(price)) == pytest.approx(market_yield, abs=1e-8)


@pytest.mark.parametrize("market_yield", [-1.0, -1.01, float("nan")])
def test_rejects_invalid_yields(market_yield):
    with pytest.raises(ValueError):
        calculate_dirty_price(generate_cash_flows(bond()), market_yield)


@pytest.mark.parametrize(
    ("current_price", "elasticity", "expected"),
    [
        ("100", "1.5", "100.000000000000"),
        ("120", "1", "83.333333333333"),
        ("80", "1", "125.000000000000"),
        ("250", "0", "100.000000000000"),
    ],
)
def test_demand_reference_scenarios(current_price, elasticity, expected):
    result = calculate_demand(
        Decimal("100"), Decimal("100"), Decimal(current_price), Decimal(elasticity)
    )
    assert result == Decimal(expected)


@pytest.mark.parametrize(
    "changes",
    [
        {"faceValue": "0"},
        {"couponRate": "1.01"},
        {"couponRate": "-0.01"},
        {"issueDate": "2024-01-01", "maturityDate": "2023-01-01"},
        {"settlementDate": "2022-12-31"},
        {"settlementDate": "2028-01-02"},
    ],
)
def test_rejects_invalid_bond_relationships(changes):
    with pytest.raises(ValidationError):
        bond(**changes)


@pytest.mark.parametrize(
    ("issue", "frequency", "expected_dates"),
    [
        ("2023-01-31", "QUARTERLY", ["2023-04-30", "2023-07-31", "2023-10-31", "2024-01-31"]),
        ("2024-01-31", "QUARTERLY", ["2024-04-30", "2024-07-31", "2024-10-31", "2025-01-31"]),
        ("2023-01-31", "SEMI_ANNUAL", ["2023-07-31", "2024-01-31"]),
        ("2023-02-28", "SEMI_ANNUAL", ["2023-08-31", "2024-02-29"]),
    ],
)
def test_end_of_month_schedule_is_preserved(issue, frequency, expected_dates):
    result = generate_cash_flows(
        bond(
            issueDate=issue,
            maturityDate=expected_dates[-1],
            frequency=frequency,
            settlementDate=issue,
        )
    )
    assert [flow.payment_date.isoformat() for flow in result] == expected_dates


@pytest.mark.parametrize("market_yield", [0.04, 0.05])
def test_combined_workflow_uses_clean_price_for_demand(market_yield):
    result = valuation_demand(
        ValuationDemandInput(
            bond=bond(
                dayCountConvention="ACT_365", maturityDate="2024-01-01", settlementDate="2023-04-01"
            ),
            marketYield=market_yield,
            referenceDemand="100",
            referencePrice="100",
            elasticity="1",
        )
    )
    assert result.current_price_used_for_demand == result.clean_price
    assert result.clean_price + result.accrued_interest == result.dirty_price
