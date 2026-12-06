# Problem 1 - High-Precision Bond Pricing Engine

**Submission Header:** Problem 1 - High-Precision Bond Pricing Engine  

**Candidate Name:** Parit Gupta  

**Institution & Roll Identifier:** Vellore Institute of Technology & 23BAI1240 

**GitHub Repository Link:** https://github.com/Parit-gupta/BondPricing.git 

**Target Commit Hash:** 341c5a9c048a96a0b46848341398846770bd420b

## 1. Problem Definition

This system prices deterministic fixed-rate bonds from contractual terms, settlement date, yield assumptions, and day-count conventions. It preserves financial invariants under edge cases and exposes reproducible APIs for valuation, risk, curve/scenario analysis, demand estimation, and portfolio persistence.

## 2. Solution Approach with Use Case

Step-by-step analyst flow: (1) submit bond terms (`BondInput`) and market yield, curve, or shock vector; (2) engine validates dates/bounds, generates coupon schedules (EOM + `SHORT_FINAL`/`LONG_FINAL` stubs), and computes dirty/clean price, accrued interest, or YTM; (3) risk endpoints return duration, convexity, and DV01, while demand endpoints estimate $Q = Q_0(P/P_0)^{-e}$ from clean price; (4) optional portfolio endpoints persist JSON definitions in SQLite. Trade-off: deterministic per-bond `Decimal` discounting was chosen over vectorized approximations to guarantee exact cash-flow auditability and reference parity.

## 3. User Interface Design

The delivery exposes `/` and interactive OpenAPI documentation at `/docs`, with `camelCase` JSON payloads and CORS configured for a React client.

## 4. System Architecture & Technical Approach

`src/app/pricing.py` owns schedules, discounting, accrued interest, and safeguarded Newton/bisection YTM. `day_count.py` implements `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT`, `THIRTY_360`, and `THIRTY_E_360` (unadjusted dates; business-day holiday calendars are an explicit scope boundary). `analytics.py` implements duration, convexity, central/forward DV01, and zero-curve pricing with no-arbitrage discount factors $(1 + r)^{-t}$ and implied effective YTM. `main.py` hosts FastAPI endpoints and shares schedules per request. `Decimal` (`prec=20`, `ROUND_HALF_EVEN`) protects monetary accumulation while `float` supports fractional powers.

## 5. Invariants, Concurrency & Edge Conditions

Invalid dates, non-positive face values, coupon rates outside `[0,1]`, non-finite or `<= -1` yields/spreads, unsorted/duplicate curves, and zero/negative demand prices are rejected via Pydantic (`422`) or `ValueError` (`400`). Clean + accrued equals dirty within rounding scale; coupon-date accrued interest is zero; discount factors stay in `(0,1]` for non-negative rates; multi-process and 1/4/16-thread execution produces byte-identical JSON.

## 6. Empirical Benchmarks & Performance Metrics

Measured on Windows (Python 3.13.3, `benchmarks/benchmark.py`, 5 warm-ups, 30 repetitions, quarterly `ACT_365F` bond):

- `1Y_price`: p50 `7.62 us`, p95 `11.25 us`, p99 `13.86 us`, CI95 `+/- 0.78 us`, `121,248 ops/s`, peak `0.85 KiB` (vs naive baseline p50 `27.73 us`)
- `10Y_price`: p50 `69.71 us`, p99 `96.19 us`, `14,172 ops/s` (vs naive `161.35 us`); `10Y_ytm`: p50 `428.62 us`, p99 `564.28 us`
- `30Y_price`: p50 `223.94 us`, p99 `258.53 us`, `4,508 ops/s` (vs naive `409.31 us`); `30Y_ytm`: p50 `1218.47 us`, p99 `1492.62 us`
- Batches (`1Y_price`): `1k` in `7.18 ms` p50, `100k` in `1480.82 ms` p50 (`49,078 ops/s`)
- 96-bond market-tick reprice: p50 `57.69 ms`, deterministic=True

## 7. Trade-Off Analysis & Scalability Limits

Single-bond cash-flow iteration is `O(n)` in payments and keeps `Decimal` precision auditable. At 10x scale, NumPy vectorization, curve caching, worker queues, and PostgreSQL replace per-request loops and SQLite.

## 8. AI Assistance Audit Log

Codex and Antigravity assisted with scaffolding, tests, and evaluation gates. Early FastAPI 0.165.1 telemetry failed with OpenTelemetry and was pinned to 0.115.12. Review also caught inverted `discount_factors` (`(1+r)^t` instead of `(1+r)^-t`), an unweighted mean `effective_yield`, and `OverflowError` on extreme demand exponents—all fixed and covered by regression tests.
