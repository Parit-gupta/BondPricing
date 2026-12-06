import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import ROUND_HALF_EVEN, Decimal
from math import isfinite

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import curve_price, risk_metrics
from app.config import get_settings
from app.database import Base, engine, get_db
from app.models import SavedBond
from app.pricing import (
    PRICE_SCALE,
    calculate_accrued_interest,
    calculate_clean_price,
    calculate_demand,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import (
    BondInput,
    CashFlow,
    CurveValuationInput,
    CurveValuationOutput,
    DemandInput,
    DemandOutput,
    PricingOutput,
    RiskOutput,
    SavedBondCreate,
    SavedBondResponse,
    ScenarioInput,
    ScenarioResult,
    ValuationDemandInput,
    ValuationDemandOutput,
)

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "High-precision fixed-rate bond valuation, demand modelling, and portfolio storage."
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ValueError)
async def value_error_handler(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"error": str(exc)})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    detail = exc.errors()[0]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"error": detail["msg"], "field": ".".join(str(part) for part in detail["loc"])},
    )


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    return {
        "service": "yubi-high-precision-bond-pricing-engine",
        "status": "ok",
        "documentation": "/docs",
        "health": "/api/v1/health",
    }


@app.get("/api/v1/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "yubi-bond-api"}


@app.post("/api/v1/bonds/price", response_model=Decimal, tags=["valuation"])
def price_bond(bond: BondInput, yield_rate: float = Query(alias="yield")) -> Decimal:
    return calculate_dirty_price(generate_cash_flows(bond), yield_rate)


@app.post("/api/v1/bonds/ytm", response_model=float, tags=["valuation"])
def ytm_bond(bond: BondInput, target_price: float = Query(alias="targetPrice")) -> float:
    return calculate_ytm(generate_cash_flows(bond), target_price)


@app.post("/api/v1/bonds/valuation", response_model=PricingOutput, tags=["valuation"])
def value_bond(bond: BondInput, market_yield: float = Query(alias="marketYield")) -> PricingOutput:
    if not isfinite(market_yield) or market_yield <= -1:
        raise ValueError("marketYield must be finite and greater than -1")
    flows = generate_cash_flows(bond)
    dirty_price = calculate_dirty_price(flows, market_yield)
    accrued_interest = calculate_accrued_interest(bond, flows)
    clean_price = calculate_clean_price(
        bond,
        market_yield,
        flows=flows,
        dirty_price=dirty_price,
        accrued_interest=accrued_interest,
    )
    return PricingOutput(
        dirty_price=dirty_price,
        clean_price=clean_price,
        accrued_interest=accrued_interest,
        market_yield=market_yield,
    )


@app.post("/api/v1/bonds/cash-flows", response_model=list[CashFlow], tags=["valuation"])
def cash_flows(bond: BondInput) -> list[CashFlow]:
    return generate_cash_flows(bond)


@app.post("/api/v1/bonds/risk", response_model=RiskOutput, tags=["risk"])
def bond_risk(bond: BondInput, market_yield: float = Query(alias="marketYield")) -> RiskOutput:
    if not isfinite(market_yield) or market_yield <= -1:
        raise ValueError("marketYield must be finite and greater than -1")
    flows = generate_cash_flows(bond)
    dirty_price = calculate_dirty_price(flows, market_yield)
    accrued_interest = calculate_accrued_interest(bond, flows)
    clean_price = calculate_clean_price(
        bond,
        market_yield,
        flows=flows,
        dirty_price=dirty_price,
        accrued_interest=accrued_interest,
    )
    macaulay, modified, convexity, dv01 = risk_metrics(bond, market_yield, flows=flows)
    return RiskOutput(
        dirty_price=dirty_price,
        clean_price=clean_price,
        accrued_interest=accrued_interest,
        market_yield=market_yield,
        macaulay_duration=macaulay,
        modified_duration=modified,
        convexity=convexity,
        dv01=dv01,
    )


@app.post("/api/v1/bonds/curve-valuation", response_model=CurveValuationOutput, tags=["risk"])
def curve_valuation(input_data: CurveValuationInput) -> CurveValuationOutput:
    flows = generate_cash_flows(input_data.bond)
    dirty_price, discount_factors = curve_price(
        input_data.bond, input_data.curve, input_data.credit_spread, flows=flows
    )
    accrued_interest = calculate_accrued_interest(input_data.bond, flows)
    clean_price = calculate_clean_price(
        input_data.bond,
        0.0,
        flows=flows,
        dirty_price=dirty_price,
        accrued_interest=accrued_interest,
    )
    effective_yield = calculate_ytm(flows, float(dirty_price))
    return CurveValuationOutput(
        dirty_price=dirty_price,
        clean_price=clean_price,
        accrued_interest=accrued_interest,
        credit_spread=input_data.credit_spread,
        effective_yield=effective_yield,
        discount_factors=discount_factors,
    )


@app.post("/api/v1/bonds/scenarios", response_model=list[ScenarioResult], tags=["risk"])
def scenarios(input_data: ScenarioInput) -> list[ScenarioResult]:
    if not isfinite(input_data.market_yield) or input_data.market_yield <= -1:
        raise ValueError("marketYield must be finite and greater than -1")
    flows = generate_cash_flows(input_data.bond)
    base_dirty = calculate_dirty_price(flows, input_data.market_yield)
    _, modified, convexity, _ = risk_metrics(input_data.bond, input_data.market_yield, flows=flows)
    results: list[ScenarioResult] = []
    for shock in input_data.shocks_basis_points:
        if not isfinite(shock):
            raise ValueError("Scenario shock must be finite")
        dy = shock / 10_000
        shocked_yield = input_data.market_yield + dy
        if shocked_yield <= -1:
            raise ValueError("Scenario yield must be greater than -1")
        shocked_dirty = calculate_dirty_price(flows, shocked_yield)
        price_change = (shocked_dirty - base_dirty).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
        approx_factor = Decimal(str(1 - modified * dy + 0.5 * convexity * dy * dy))
        approx_price = (base_dirty * approx_factor).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
        results.append(
            ScenarioResult(
                shock_basis_points=shock,
                market_yield=shocked_yield,
                dirty_price=shocked_dirty,
                price_change=price_change,
                duration_convexity_estimate=approx_price,
            )
        )
    return results


@app.post("/api/v1/bonds/demand", response_model=DemandOutput, tags=["demand"])
def demand(input_data: DemandInput) -> DemandOutput:
    return DemandOutput(
        **input_data.model_dump(), estimated_demand=calculate_demand(**input_data.model_dump())
    )


@app.post("/api/v1/bonds/valuation-demand", response_model=ValuationDemandOutput, tags=["demand"])
def valuation_demand(input_data: ValuationDemandInput) -> ValuationDemandOutput:
    valuation = value_bond(input_data.bond, input_data.market_yield)
    estimated_demand = calculate_demand(
        input_data.reference_demand,
        input_data.reference_price,
        valuation.clean_price,
        input_data.elasticity,
    )
    return ValuationDemandOutput(
        **valuation.model_dump(),
        reference_demand=input_data.reference_demand,
        reference_price=input_data.reference_price,
        current_price_used_for_demand=valuation.clean_price,
        elasticity=input_data.elasticity,
        estimated_demand=estimated_demand,
    )


@app.get("/api/v1/portfolio/bonds", response_model=list[SavedBondResponse], tags=["portfolio"])
def list_saved_bonds(db: Session = Depends(get_db)) -> list[SavedBondResponse]:
    records = db.scalars(select(SavedBond).order_by(SavedBond.created_at.desc())).all()
    return [_to_saved_bond_response(record) for record in records]


@app.post(
    "/api/v1/portfolio/bonds",
    response_model=SavedBondResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["portfolio"],
)
def save_bond(payload: SavedBondCreate, db: Session = Depends(get_db)) -> SavedBondResponse:
    record = SavedBond(name=payload.name, bond_json=payload.bond.model_dump_json(by_alias=True))
    db.add(record)
    db.commit()
    db.refresh(record)
    return _to_saved_bond_response(record)


@app.delete(
    "/api/v1/portfolio/bonds/{bond_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["portfolio"]
)
def delete_saved_bond(bond_id: int, db: Session = Depends(get_db)) -> None:
    record = db.get(SavedBond, bond_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved bond not found")
    db.delete(record)
    db.commit()


def _to_saved_bond_response(record: SavedBond) -> SavedBondResponse:
    return SavedBondResponse(
        id=record.id,
        name=record.name,
        bond=BondInput.model_validate(json.loads(record.bond_json)),
        created_at=record.created_at.isoformat(),
    )
