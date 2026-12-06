# Technical Defense & Architecture Guide

## 1. Architecture Diagram

```text
HTTP Client (JSON + Query Params)
        │
        ▼
┌────────────────────────────────────────────────────────────────┐
│  src/app/main.py (FastAPI + Pydantic v2 camelCase I/O)         │
│  Routes: /, /docs, /api/v1/health, /bonds/*, /portfolio/bonds  │
│  Handlers: ValueError -> 400 | RequestValidationError -> 422   │
└───────┬──────────────────────────┬───────────────────────┬─────┘
        │                          │                       │
        ▼                          ▼                       ▼
┌───────────────────┐   ┌─────────────────────┐   ┌──────────────┐
│ src/app/pricing.py│   │ src/app/analytics.py│   │ database.py  │
│ - Schedules/Stubs │   │ - Macaulay/Modified │   │ models.py    │
│ - Dirty/Clean/AI  │   │ - Convexity & DV01  │   │ (SQLite      │
│ - Newton/Bisect   │   │ - Curve & Spread    │   │  saved_bonds)│
│ - Demand Q(P)     │   └──────────┬──────────┘   └──────────────┘
└─────────┬─────────┘              │
          │                        │
          ▼                        ▼
┌─────────────────────────────────────────────┐
│ src/app/day_count.py                        │
│ ACT/360, ACT/365, ACT/365F, ACT/ACT,        │
│ US 30/360, 30E/360                          │
└─────────────────────────────────────────────┘
          │
          ▼
┌─────────────────────────────────────────────┐
│ src/app/schemas.py                          │
│ Fail-fast domain & curve invariants         │
└─────────────────────────────────────────────┘
```

## 2. Design Decisions & Trade-Offs

- **Hybrid `Decimal` + `float` arithmetic:** Monetary amounts, coupons, accrued interest, and final prices accumulate in `Decimal` (`prec=20`, `ROUND_HALF_EVEN`) to eliminate binary rounding drift, while `float` + `math.pow` handle fractional exponents `(1 + y)^t` and Newton-Raphson iterations where `Decimal` lacks native fractional powers.
- **Annual effective compounding `(1 + y)^(-t)`:** Matches the Java reference parity contract across all conventions (`THIRTY_360`, `THIRTY_E_360`, `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT`). Sub-annual street convention compounding is explicitly isolated to discounting rather than scattered across schedule logic.
- **Unadjusted contractual schedule dates:** Business-day calendars (`FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING`) are deliberately out of scope for the fixed-rate bullet engine and documented in QuantLib differential tests (`ql.NullCalendar()`, `ql.Unadjusted`).
- **Single-pass schedule generation per request:** Route handlers in `main.py` compute `generate_cash_flows(bond)` once and pass `flows` into pricing, accrued interest, clean price, risk, and scenario calculations.
- **Stateless valuation + scoped SQLite persistence:** Valuation endpoints hold zero shared mutable state (verified across processes and 1/4/16-thread pools). SQLite stores only `saved_bonds` via request-scoped `Session`s.
- **Reproducible container build:** `Dockerfile` pins `python:3.13-slim` to an immutable `@sha256` digest and installs from `requirements.lock.txt` with `--require-hashes` (while `requirements.txt` and `requirements-dev.txt` preserve Windows local development).

## 3. Why Modular Boundaries Keep Changes Local

Each financial responsibility sits behind a narrow, typed interface:
- **Conventions (`day_count.py`)** depend only on `(start, end, DayCountConvention)` — schedules and discounting never inspect date-arithmetic branches.
- **Pricing (`pricing.py`)** accepts `BondInput` and produces `list[CashFlow]` + `Decimal` outputs — API schemas and SQLite models remain untouched when solver or rounding rules change.
- **Analytics (`analytics.py`)** consumes `list[CashFlow]` and `YieldCurvePoint` lists — curve interpolation or risk metrics never duplicate schedule generation.
- **Schemas (`schemas.py`)** enforce invariants once at ingress so core engines assume valid dates, positive face values, and strictly increasing curve maturities.

## 4. Modified-Constraint Drills (Live Defense Playbook)

| # | Modified Constraint | Strategy | Files Changed | Tests to Run |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Add a day count** (e.g., `ACT/ACT ICMA`) | Add enum value in `schemas.py`; add `year_fraction` branch (with optional `frequency` period parameter) in `day_count.py`; map in QuantLib test helper. | `src/app/schemas.py`, `src/app/day_count.py`, `tests/test_conventions_and_known_answers.py`, `tests/test_quantlib_and_properties.py` | `pytest tests/test_conventions_and_known_answers.py tests/test_quantlib_and_properties.py` |
| 2 | **Modify rounding** (e.g., 4 decimals or `ROUND_HALF_UP`) | Update `PRICE_SCALE` / `DEMAND_SCALE` and rounding mode constant in `pricing.py`; `analytics.py` and `main.py` already import `PRICE_SCALE`. | `src/app/pricing.py`, `tests/test_pricing.py`, `tests/test_reference_parity.py` | `pytest tests/test_pricing.py tests/test_reference_parity.py` |
| 3 | **Quarterly / semiannual compounding change** | Switch `(1 + y)^t` to `(1 + y / k)^(k * t)` in `_present_value`, `_derivative_at_yield`, and `risk_metrics` modified duration/convexity formulas (`k = payments_per_year`). | `src/app/pricing.py`, `src/app/analytics.py`, `tests/test_analytics.py`, `tests/test_quantlib_and_properties.py` | `pytest tests/test_analytics.py tests/test_quantlib_and_properties.py` |
| 4 | **Floating-rate / callable extension** | Extend `BondInput` via discriminated union (`InstrumentType`: `FIXED`, `FRN`, `CALLABLE`), project forward coupons from zero curve in `pricing.py`, and use OAS/binomial lattice or Monte Carlo in a new `models/` module behind `analytics.py`. | `src/app/schemas.py`, `src/app/pricing.py`, `src/app/analytics.py`, `src/app/main.py` | `pytest tests/test_analytics.py tests/test_api.py` |
| 5 | **Calendar swap** (`FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING`) | Add `BusinessDayConvention` and `Calendar` enums in `schemas.py`; add a `src/app/calendar.py` module adjusting `coupon_dates` in `generate_cash_flows` and `ql.Schedule` in QuantLib parity tests. | `src/app/schemas.py`, `src/app/calendar.py` (new), `src/app/pricing.py`, `tests/test_quantlib_and_properties.py` | `pytest tests/test_conventions_and_known_answers.py tests/test_quantlib_and_properties.py` |
| 6 | **Ex-coupon support** (`ex_coupon_days`) | Add `ex_coupon_days: int = 0` to `BondInput`; in `calculate_accrued_interest`, return negative accrued interest when `settlement` is inside the ex-dividend window, and exclude `next_coupon` from `_present_value`. | `src/app/schemas.py`, `src/app/pricing.py`, `tests/test_conventions_and_known_answers.py` | `pytest tests/test_conventions_and_known_answers.py tests/test_pricing.py` |
| 7 | **Elasticity-model replacement** (e.g., linear or logistic demand) | Add `DemandModel` enum or swap formula inside `calculate_demand` in `pricing.py`; `main.py` `/demand` and `/valuation-demand` stay unchanged. | `src/app/pricing.py`, `src/app/schemas.py`, `tests/test_reference_parity.py`, `tests/test_quantlib_and_properties.py` | `pytest tests/test_reference_parity.py tests/test_quantlib_and_properties.py -k demand` |
| 8 | **10x scale strategy** | Replace per-bond Python loop with NumPy vectorized cash-flow matrix pricing for batch endpoints, cache interpolated zero curves per tick, offload heavy batches to worker queues, and migrate SQLite to PostgreSQL with connection pooling. | `src/app/analytics.py`, `src/app/main.py`, `src/app/database.py`, `benchmarks/benchmark.py` | `pytest -q` and `python benchmarks/benchmark.py` |

## 5. Branch Coverage Audit & Plan

- **Enforcement threshold:** `pyproject.toml` enforces `85%` total branch coverage (`[tool.coverage.report] fail_under = 85`). Measured coverage in `scorecard.json` is `95.38%` total (`pricing.py`: `92.59%`, `analytics.py`: `95.35%`).
- **Meaningful boundary branches targeted by focused tests:**
  - `analytics.py`: invalid yield guard in `risk_metrics` (`line 14`), skipping past cash flows in `curve_price` when `settlementDate` follows earlier coupon dates (`line 56`), and multi-segment curve interpolation (`lines 73-74`).
  - `pricing.py`: `OverflowError` handling in `_present_value` for extreme yields (`lines 180-182`).
- **Remaining defensive/unreachable branches (kept for safety, not artificially faked):**
  - `pricing.py`: `82->87` loop fallthrough (`next_coupon` is always in `flows`), `149-152` 100-iteration bisection non-convergence fallback, `163` post-`OverflowError` `isfinite` guard, and `184` post-`OverflowError` discount sanity guard.
  - `analytics.py`: `62` post-`pow` compounding sanity guard and `77` unsorted-curve fallback (blocked at ingress by `CurveValuationInput`).

## 6. 5-Minute Live Defense Walkthrough

1. **One price calculation by hand (60s):** Take `face=100`, `couponRate=0.05` (annual), `issue=2023-01-01`, `maturity=2025-01-01`, `settlement=2023-07-03` (`183/365` elapsed under `ACT_365`), `yield=0.06`:
   - Remaining cash flows (including 2024 leap day under `ACT_365`, 548 days to maturity): `C1 = 5.0` at $t_1 = 182/365 \approx 0.498630$, `C2 = 105.0` at $t_2 = 548/365 \approx 1.501370$.
   - Discount in `Decimal` via annual effective compounding $(1 + 0.06)^{-t}$: $PV_1 = 5 / 1.06^{0.498630} \approx 4.856817$, $PV_2 = 105 / 1.06^{1.501370} \approx 96.204599$ $\rightarrow$ `dirty_price = 101.061416`.
   - Accrued interest $= 5 \times (183 / 365) = 2.506849$, so `clean_price = 101.061416 - 2.506849 = 98.554567`.
2. **One invariant test that catches real bugs (90s):**
   - **No-arbitrage discount factors + YTM round-trip:** `discount_factors` must lie strictly in `(0, 1]` for non-negative rates and decrease with maturity; concurrently, `calculate_dirty_price(flows, calculate_ytm(flows, P))` must match `P` within `1e-10` even for 3-day short stubs.
   - **Real bug story (Section 8 Audit Log):** An earlier version of `curve_price` returned compounding factors $(1 + r)^t > 1$ instead of $(1 + r)^{-t}$, while `effective_yield` took an unweighted arithmetic mean of all curve knots (meaning unused 30Y knots warped a 5Y bond's yield). Invariant tests (`all(0 < df <= 1)` + outer-knot invariance + YTM parity) caught both immediately.
3. **Modified constraint ("What if we change day-count conventions or add holiday calendars?") (90s):**
   - **New day-count convention:** Localized strictly to `DayCountConvention` in `schemas.py` and one branch in `year_fraction()` inside `day_count.py`; schedules, YTM, DV01, and curve pricing require zero changes.
   - **Business-day holiday calendars (`FOLLOWING`, `MODIFIED_FOLLOWING`, `PRECEDING`):** Add a pure `calendar.py` module + `BusinessDayConvention`/`Calendar` fields on `BondInput`, apply adjustment once inside `generate_cash_flows()` to payment dates (while keeping schedule EOM anchor generation separate from payment adjustment), and pass the matching `ql.Schedule` into our QuantLib parity suite.
