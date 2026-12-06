import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.requests import Request

from app.analytics import curve_price
from app.main import (
    curve_valuation,
    scenarios,
    validation_error_handler,
    value_bond,
    value_error_handler,
)
from app.pricing import (
    calculate_accrued_interest,
    calculate_demand,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import (
    BondInput,
    CashFlow,
    CurveValuationInput,
    DemandInput,
    ScenarioInput,
    YieldCurvePoint,
)

SAMPLE_BOND = {
    "faceValue": "100",
    "couponRate": "0.05",
    "issueDate": "2023-01-01",
    "maturityDate": "2028-01-01",
    "settlementDate": "2023-04-01",
    "frequency": "SEMI_ANNUAL",
    "dayCountConvention": "ACT_365F",
}

SAMPLE_CURVE = [
    {"maturityYears": 1.0, "zeroRate": 0.03},
    {"maturityYears": 5.0, "zeroRate": 0.045},
]


def _deterministic_payload(_: int) -> bytes:
    bond = BondInput.model_validate(SAMPLE_BOND)
    val = value_bond(bond, 0.0525)
    curve_out = curve_valuation(
        CurveValuationInput.model_validate(
            {"bond": SAMPLE_BOND, "curve": SAMPLE_CURVE, "creditSpread": 0.0075}
        )
    )
    payload = {
        "valuation": val.model_dump(mode="json", by_alias=True),
        "curve": curve_out.model_dump(mode="json", by_alias=True),
    }
    return json.dumps(payload, sort_keys=True).encode("utf-8")


def test_separate_process_determinism():
    with ProcessPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(_deterministic_payload, range(4)))
    assert len(set(outputs)) == 1


@pytest.mark.parametrize("workers", [1, 4, 16])
def test_thread_pool_determinism(workers: int):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = list(pool.map(_deterministic_payload, range(workers * 2)))
    assert len(set(outputs)) == 1


@pytest.mark.parametrize("bad_yield", [float("nan"), float("inf"), float("-inf"), -1.0, -1.5])
def test_rejects_non_finite_and_out_of_range_yields(bad_yield: float):
    bond = BondInput.model_validate(SAMPLE_BOND)
    flows = generate_cash_flows(bond)
    with pytest.raises(ValueError):
        calculate_dirty_price(flows, bad_yield)
    with pytest.raises(ValueError):
        value_bond(bond, bad_yield)


def test_rejects_malformed_curves_dates_demand_and_shocks():
    # Empty curve and single-point curve
    with pytest.raises(ValidationError):
        CurveValuationInput.model_validate({"bond": SAMPLE_BOND, "curve": []})
    with pytest.raises(ValidationError):
        CurveValuationInput.model_validate(
            {"bond": SAMPLE_BOND, "curve": [{"maturityYears": 1, "zeroRate": 0.03}]}
        )
    # Unsorted / duplicate curve nodes
    with pytest.raises(ValidationError):
        CurveValuationInput.model_validate(
            {
                "bond": SAMPLE_BOND,
                "curve": [
                    {"maturityYears": 5, "zeroRate": 0.04},
                    {"maturityYears": 1, "zeroRate": 0.03},
                ],
            }
        )
    with pytest.raises(ValidationError):
        CurveValuationInput.model_validate(
            {
                "bond": SAMPLE_BOND,
                "curve": [
                    {"maturityYears": 2, "zeroRate": 0.03},
                    {"maturityYears": 2, "zeroRate": 0.04},
                ],
            }
        )

    # Zero / negative demand prices
    for bad_price in ("0", "-10"):
        with pytest.raises(ValidationError):
            DemandInput.model_validate(
                {
                    "referenceDemand": "100",
                    "referencePrice": "100",
                    "currentPrice": bad_price,
                    "elasticity": "1",
                }
            )
    with pytest.raises(ValueError):
        calculate_demand(
            Decimal("100"),
            Decimal("100"),
            Decimal("10"),
            Decimal("10000"),
        )

    # Non-finite scenario shock
    with pytest.raises(ValueError):
        scenarios(
            ScenarioInput.model_validate(
                {
                    "bond": SAMPLE_BOND,
                    "marketYield": 0.05,
                    "shocksBasisPoints": [float("nan")],
                }
            )
        )

    # Non-finite credit spread in curve_price
    with pytest.raises(ValueError):
        curve_price(
            BondInput.model_validate(SAMPLE_BOND),
            [YieldCurvePoint(maturityYears=1, zeroRate=0.03)],
            float("nan"),
        )

    # Empty / unsolvable / non-finite edge guards in pricing.py
    bond = BondInput.model_validate(SAMPLE_BOND)
    flows = generate_cash_flows(bond)
    with pytest.raises(ValueError):
        calculate_dirty_price([], 0.05)
    with pytest.raises(ValueError):
        calculate_accrued_interest(bond, flows=[])
    with pytest.raises(ValueError):
        calculate_ytm(flows, 0.0)
    with pytest.raises(ValueError):
        calculate_ytm([], 100.0)
    with pytest.raises(ValueError):
        calculate_ytm(flows, 1e60)
    with pytest.raises(ValueError):
        calculate_ytm(
            [CashFlow(paymentDate=bond.maturity_date, amount=Decimal("100"), yearFraction=0.1)],
            1e-6,
        )
    with pytest.raises(ValueError):
        calculate_dirty_price(
            [
                CashFlow(
                    paymentDate=bond.maturity_date,
                    amount=Decimal("100"),
                    yearFraction=float("nan"),
                )
            ],
            0.05,
        )
    with pytest.raises(ValueError):
        calculate_dirty_price(flows, 1e100)


def test_http_4xx_error_handlers_and_malformed_json():
    dummy_request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})

    async def _run() -> tuple[int, dict, int, dict]:
        r400 = await value_error_handler(dummy_request, ValueError("bad yield"))
        try:
            BondInput.model_validate_json("{malformed-json")
        except ValidationError as exc:
            r422 = await validation_error_handler(
                dummy_request, RequestValidationError(exc.errors())
            )
        return (
            r400.status_code,
            json.loads(r400.body),
            r422.status_code,
            json.loads(r422.body),
        )

    coro = _run()
    try:
        coro.send(None)
    except StopIteration as done:
        code400, body400, code422, body422 = done.value
    else:
        raise AssertionError("Coroutine did not complete synchronously")
    assert code400 == 400
    assert body400 == {"error": "bad yield"}
    assert code422 == 422
    assert "error" in body422 and "field" in body422
