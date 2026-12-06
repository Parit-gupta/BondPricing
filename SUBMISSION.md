# Problem 1 - High-Precision Bond Pricing Engine

**Submission Header:** Problem 1 - High-Precision Bond Pricing Engine  
**Candidate Name:** Parit Gupta  
**Institution & Roll Identifier:** Vellore Institute of Technology | 23BAI1240  
**GitHub Repository Link:** https://github.com/Parit-gupta/BondPricing.git  
**Target Commit Hash:** a261a2567132b3a9cc9118c65e16c9c85f4c3aab

## 1. Problem Definition

This system deterministically prices fixed-rate bullet bonds from contractual term sheets, settlement dates, flat yields or zero curves, and day-count conventions. It guarantees financial invariants under extreme edge cases and exposes reproducible APIs for valuation, risk sensitivity, scenario shocks, demand elasticity, and portfolio persistence.

## 2. Solution Approach with Use Case

Setup and end-to-end execution require only Docker and GNU `make`: running `make run` builds the hash-locked Python 3.13 container and runs `scripts/demo.py` offline (`--network=none`) across fixed conventions, stub bonds, 5 seeded out-of-sample bonds, round-trip YTM checks, DV01 bump-and-reprice, demand, curve scenarios, invariants, and a 96-bond benchmark in `0.87s` runtime. Analyst workflow: (1) send `BondInput` plus yield, zero curve, or bps shock list to `/api/v1/bonds/*`; (2) engine validates inputs, generates schedules (EOM + `SHORT_FINAL`/`LONG_FINAL`), and outputs dirty/clean price, accrued interest, YTM, or risk metrics; (3) `/valuation-demand` anchors $Q = Q_0 (P / P_0)^{-e}$ to `cleanPrice`; (4) `/api/v1/portfolio/bonds` stores/lists/deletes saved bonds in SQLite. Trade-off: `Decimal` cash-flow iteration was chosen over vectorized floats for auditable precision and reference parity.

## 3. User Interface Design

Run `docker run -p 8000:8000 yubi-bond-pricing-engine:local` and open `/docs` (Swagger UI) to search/test all 14 endpoints, or inspect `/` and `/api/v1/health`. Key endpoints: `/api/v1/bonds/{price,ytm,valuation,cash-flows}` (valuation), `/api/v1/bonds/{risk,curve-valuation,scenarios}` (risk), `/api/v1/bonds/{demand,valuation-demand}` (demand), and `/api/v1/portfolio/bonds` (CRUD). Payloads use `camelCase` JSON with CORS enabled for React clients.

## 4. System Architecture & Technical Approach

`src/app/schemas.py` enforces Pydantic v2 bounds and chronological dates at ingress. `day_count.py` implements unadjusted `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT` (leap-year split), `THIRTY_360`, and `THIRTY_E_360` (holiday calendars are an explicit scope boundary). `pricing.py` builds schedules, accumulates prices in `Decimal` (`prec=20`, `ROUND_HALF_EVEN`) while using `float` for fractional powers `(1 + y)^(-t)`, solves YTM via safeguarded Newton-Raphson + bisection (`1e-13` tolerance), and models demand. `analytics.py` computes Macaulay/modified duration, convexity, central/forward DV01, and piecewise-linear zero-curve pricing with no-arbitrage discount factors $(1+r)^{-t}$ and implied effective YTM. `main.py` reuses generated schedules per request.

## 5. Invariants, Concurrency & Edge Conditions

Invalid dates, non-positive face values, coupon rates outside `[0,1]`, `NaN`/`inf` or `<= -1` yields/spreads, unsorted curves, and non-positive demand prices fail fast with HTTP `422` or `400` (`OverflowError` caught as `ValueError`). Verified invariants: `clean + accrued == dirty`; coupon-date accrued is `0`; `0 < df <= 1` for non-negative rates; YTM round-trip residual `<= 1e-10`; multi-process and 1/4/16-thread calls yield byte-identical JSON. Suite (`97` tests) achieves `95.38%` total branch coverage (`pricing.py`: `92.59%`, `analytics.py`: `95.35%`) and QuantLib `1.44` differential parity.

## 6. Empirical Benchmarks & Performance Metrics

Windows Python 3.13.3 (`benchmarks/benchmark.py`, 5 warm-ups, 30 repetitions, quarterly `ACT_365F` bond):

- `1Y_price`: p50 `7.15 us`, p95 `11.32 us`, p99 `12.79 us`, `121,348 ops/s`, `0.85 KiB` (vs naive p50 `17.84 us`)
- `10Y_price`: p50 `64.33 us`, p99 `74.03 us`, `15,589 ops/s` (vs naive `164.14 us`); `10Y_ytm`: p50 `413.88 us`
- `30Y_price`: p50 `226.78 us`, p99 `318.98 us`, `4,258 ops/s` (vs naive `497.01 us`); `30Y_ytm`: p50 `1361.96 us`
- Batches (`1Y_price`): `1k` in `10.75 ms` p50, `100k` in `1342.87 ms` p50 (`74,617 ops/s`)
- 96-bond tick reprice: p50 `17.14 ms` (`15.17 ms` in Linux Docker `make run`), `deterministic=True`

## 7. Trade-Off Analysis & Scalability Limits

Single-bond cash-flow loops are `O(n)` in coupon count, trading microsecond loop overhead for exact `Decimal` auditability and schedule reuse. At 10x throughput, NumPy matrix discounting for batch repricing, per-tick zero-curve caching, async worker queues, and PostgreSQL replace per-request loops and SQLite without changing domain contracts.

## 8. AI Assistance Audit Log

Codex and Antigravity assisted with scaffolding, tests, and evaluation scripts. Early FastAPI `0.165.1` telemetry failed with OpenTelemetry and was pinned to `0.115.12`. Testing also uncovered inverted `discount_factors` (`(1+r)^t` instead of `(1+r)^(-t)`), unweighted mean `effective_yield`, and `OverflowError` on extreme demand exponents—all fixed and covered by regression tests (`100.00 / 100.00` in `scorecard.json`).
