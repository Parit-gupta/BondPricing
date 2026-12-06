from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    app,
    bond_risk,
    cash_flows,
    curve_valuation,
    delete_saved_bond,
    demand,
    health,
    list_saved_bonds,
    price_bond,
    root,
    save_bond,
    scenarios,
    valuation_demand,
    value_bond,
    ytm_bond,
)
from app.schemas import (
    BondInput,
    CurveValuationInput,
    DemandInput,
    SavedBondCreate,
    ScenarioInput,
    ValuationDemandInput,
)

BOND = {
    "faceValue": 100,
    "couponRate": 0.05,
    "issueDate": "2023-01-01",
    "maturityDate": "2024-01-01",
    "settlementDate": "2023-04-01",
    "frequency": "ANNUAL",
    "dayCountConvention": "ACT_365",
}

FIVE_YEAR_BOND = {
    "faceValue": 100,
    "couponRate": 0.05,
    "issueDate": "2023-01-01",
    "maturityDate": "2028-01-01",
    "settlementDate": "2023-01-01",
    "frequency": "ANNUAL",
    "dayCountConvention": "THIRTY_360",
}


@pytest.fixture
def db_session(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    test_engine = create_engine(db_url, connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


def test_health_and_registered_routes():
    assert root()["status"] == "ok"
    assert health() == {"status": "ok", "service": "yubi-bond-api"}
    paths = {route.path for route in app.routes}
    assert {
        "/api/v1/health",
        "/api/v1/bonds/price",
        "/api/v1/bonds/ytm",
        "/api/v1/bonds/valuation",
        "/api/v1/bonds/cash-flows",
        "/api/v1/bonds/risk",
        "/api/v1/bonds/curve-valuation",
        "/api/v1/bonds/scenarios",
        "/api/v1/bonds/demand",
        "/api/v1/bonds/valuation-demand",
        "/api/v1/portfolio/bonds",
        "/api/v1/portfolio/bonds/{bond_id}",
    }.issubset(paths)


def test_valuation_matches_reference_project():
    bond = BondInput.model_validate(BOND)
    result = value_bond(bond, 0.05)
    assert result.model_dump(by_alias=True) == {
        "dirtyPrice": Decimal("101.210311"),
        "cleanPrice": Decimal("99.977434"),
        "accruedInterest": Decimal("1.232877"),
        "marketYield": 0.05,
    }
    assert price_bond(bond, 0.05) == Decimal("101.210311")
    assert ytm_bond(bond, float(result.dirty_price)) == pytest.approx(0.05, abs=1e-8)
    assert len(cash_flows(bond)) == 1


def test_invalid_bond_returns_validation_error():
    with pytest.raises(ValidationError):
        BondInput.model_validate({**BOND, "settlementDate": "2022-01-01"})


def test_risk_and_scenarios_endpoints():
    bond = BondInput.model_validate(FIVE_YEAR_BOND)
    risk_data = bond_risk(bond, 0.05)
    assert risk_data.dirty_price == Decimal("100.000000")
    assert risk_data.macaulay_duration > risk_data.modified_duration > 0
    assert risk_data.convexity > 0
    assert risk_data.dv01 > 0

    items = scenarios(
        ScenarioInput.model_validate(
            {
                "bond": FIVE_YEAR_BOND,
                "marketYield": 0.05,
                "shocksBasisPoints": [-50, 0, 50],
            }
        )
    )
    assert [item.shock_basis_points for item in items] == [-50.0, 0.0, 50.0]
    assert items[0].dirty_price > items[1].dirty_price > items[2].dirty_price
    assert items[1].price_change == Decimal("0.000000")
    assert float(items[2].dirty_price) == pytest.approx(
        float(items[2].duration_convexity_estimate), abs=0.01
    )

    with pytest.raises(ValueError):
        bond_risk(bond, -1.0)


def test_curve_valuation_effective_yield_and_discount_factors():
    base_curve = [
        {"maturityYears": 1, "zeroRate": 0.03},
        {"maturityYears": 5, "zeroRate": 0.04},
    ]
    extended_curve = [
        *base_curve,
        {"maturityYears": 30, "zeroRate": 0.09},
    ]
    d1 = curve_valuation(
        CurveValuationInput.model_validate(
            {"bond": FIVE_YEAR_BOND, "curve": base_curve, "creditSpread": 0.01}
        )
    )
    d2 = curve_valuation(
        CurveValuationInput.model_validate(
            {"bond": FIVE_YEAR_BOND, "curve": extended_curve, "creditSpread": 0.01}
        )
    )
    assert d1.dirty_price == d2.dirty_price
    assert d1.clean_price + d1.accrued_interest == d1.dirty_price
    assert d1.effective_yield == pytest.approx(d2.effective_yield, abs=1e-9)
    assert all(0 < df < 1 for df in d1.discount_factors)

    flat = curve_valuation(
        CurveValuationInput.model_validate(
            {
                "bond": FIVE_YEAR_BOND,
                "curve": [
                    {"maturityYears": 1, "zeroRate": 0.05},
                    {"maturityYears": 5, "zeroRate": 0.05},
                ],
                "creditSpread": 0.0,
            }
        )
    )
    assert flat.dirty_price == Decimal("100.000000")
    assert flat.effective_yield == pytest.approx(0.05, abs=1e-8)


def test_demand_and_portfolio_crud(db_session):
    d = demand(
        DemandInput.model_validate(
            {
                "referenceDemand": "100",
                "referencePrice": "100",
                "currentPrice": "120",
                "elasticity": "1",
            }
        )
    )
    assert d.estimated_demand == Decimal("83.333333333333")

    vd = valuation_demand(
        ValuationDemandInput.model_validate(
            {
                "bond": BOND,
                "marketYield": 0.05,
                "referenceDemand": "100",
                "referencePrice": "100",
                "elasticity": "1",
            }
        )
    )
    assert vd.current_price_used_for_demand == vd.clean_price

    created = save_bond(
        SavedBondCreate.model_validate({"name": "5Y Benchmark", "bond": FIVE_YEAR_BOND}),
        db=db_session,
    )
    assert created.name == "5Y Benchmark"
    assert len(list_saved_bonds(db=db_session)) == 1

    delete_saved_bond(created.id, db=db_session)
    assert list_saved_bonds(db=db_session) == []
    with pytest.raises(HTTPException) as exc:
        delete_saved_bond(created.id, db=db_session)
    assert exc.value.status_code == 404
