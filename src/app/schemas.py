from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


def camel_case(value: str) -> str:
    head, *tail = value.split("_")
    return head + "".join(word.title() for word in tail)


class APIModel(BaseModel):
    model_config = ConfigDict(alias_generator=camel_case, populate_by_name=True)


class DayCountConvention(StrEnum):
    THIRTY_360 = "THIRTY_360"
    THIRTY_E_360 = "THIRTY_E_360"
    ACT_360 = "ACT_360"
    ACT_365 = "ACT_365"
    ACT_365F = "ACT_365F"
    ACT_ACT = "ACT_ACT"


class StubType(StrEnum):
    SHORT_FINAL = "SHORT_FINAL"
    LONG_FINAL = "LONG_FINAL"


class PaymentFrequency(StrEnum):
    ANNUAL = "ANNUAL"
    SEMI_ANNUAL = "SEMI_ANNUAL"
    QUARTERLY = "QUARTERLY"

    @property
    def payments_per_year(self) -> int:
        return {self.ANNUAL: 1, self.SEMI_ANNUAL: 2, self.QUARTERLY: 4}[self]


class BondInput(APIModel):
    face_value: Decimal = Field(gt=0, max_digits=20, decimal_places=8)
    coupon_rate: Decimal = Field(ge=0, le=1, max_digits=12, decimal_places=10)
    issue_date: date
    maturity_date: date
    settlement_date: date
    frequency: PaymentFrequency
    day_count_convention: DayCountConvention
    stub_type: StubType = StubType.SHORT_FINAL

    @model_validator(mode="after")
    def validate_dates(self) -> "BondInput":
        if self.issue_date >= self.maturity_date:
            raise ValueError("issueDate must be before maturityDate")
        if not self.issue_date <= self.settlement_date <= self.maturity_date:
            raise ValueError("settlementDate must be between issueDate and maturityDate")
        return self


class CashFlow(APIModel):
    payment_date: date
    amount: Decimal
    year_fraction: float


class PricingOutput(APIModel):
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    market_yield: float


class RiskOutput(PricingOutput):
    macaulay_duration: float
    modified_duration: float
    convexity: float
    dv01: Decimal


class YieldCurvePoint(APIModel):
    maturity_years: float = Field(gt=0)
    zero_rate: float = Field(gt=-1)


class CurveValuationInput(APIModel):
    bond: BondInput
    curve: list[YieldCurvePoint] = Field(min_length=2)
    credit_spread: float = Field(default=0, gt=-1)

    @model_validator(mode="after")
    def validate_curve(self) -> "CurveValuationInput":
        maturities = [point.maturity_years for point in self.curve]
        if maturities != sorted(maturities) or len(set(maturities)) != len(maturities):
            raise ValueError("curve maturities must be strictly increasing")
        return self


class CurveValuationOutput(APIModel):
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    credit_spread: float
    effective_yield: float
    discount_factors: list[float]


class ScenarioInput(APIModel):
    bond: BondInput
    market_yield: float = Field(gt=-1)
    shocks_basis_points: list[float] = Field(min_length=1, max_length=20)


class ScenarioResult(APIModel):
    shock_basis_points: float
    market_yield: float
    dirty_price: Decimal
    price_change: Decimal
    duration_convexity_estimate: Decimal


class DemandInput(APIModel):
    reference_demand: Decimal = Field(gt=0)
    reference_price: Decimal = Field(gt=0)
    current_price: Decimal = Field(gt=0)
    elasticity: Decimal = Field(ge=0)


class DemandOutput(DemandInput):
    estimated_demand: Decimal


class ValuationDemandInput(APIModel):
    bond: BondInput
    market_yield: float = Field(gt=-1)
    reference_demand: Decimal = Field(gt=0)
    reference_price: Decimal = Field(gt=0)
    elasticity: Decimal = Field(ge=0)


class ValuationDemandOutput(PricingOutput):
    reference_demand: Decimal
    reference_price: Decimal
    current_price_used_for_demand: Decimal
    elasticity: Decimal
    estimated_demand: Decimal


class SavedBondCreate(APIModel):
    name: str = Field(min_length=1, max_length=100)
    bond: BondInput


class SavedBondResponse(SavedBondCreate):
    id: int
    created_at: str
