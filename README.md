# YUBI High-Precision Bond Pricing Engine

Assignment solution for **Problem 1 - High-Precision Bond Pricing Engine**: deterministic fixed-income valuation with term-sheet conventions, risk metrics, zero-curve valuation, parallel credit/rate scenario shocks, demand elasticity, and SQLite portfolio persistence.

## One-Command End-to-End Run

Prerequisites (no local `venv`, host Python dependencies, or manual variable overrides required on a fresh clone):
- Docker Desktop / Docker Engine running
- GNU `make`

Run the single automated end-to-end command (works identically on Linux, macOS, and Windows, offline once built, and completes within 3 minutes):

```bash
make run
```

(`make demo` is kept as an alias for `make run`.) It builds the hash-locked `python:3.13-slim` image and runs [scripts/demo.py](scripts/demo.py) inside an isolated `--network=none` container, printing:
1. Multi-convention valuations (`ACT_365`, `THIRTY_360`, `ACT_ACT`, `THIRTY_E_360`), a `LONG_FINAL` stub bond, and 5 seeded out-of-sample random bonds
2. `price -> yield -> price` round-trip error verification
3. Duration, convexity, and central DV01 vs. bump-and-reprice comparison
4. Constant-elasticity demand $Q = Q_0 (P / P_0)^{-e}$ with stated clean-price anchor assumptions
5. Zero-curve valuation (`(1 + r)^(-t)` discount factors + implied effective YTM) and parallel scenario shocks
6. Core invariants (par bond = face value, monotonicity, multi-thread determinism, FastAPI endpoint checks)
7. 96-bond market-tick reprice latency (`p50`, `p99`, bonds/sec) and `ALL CHECKS PASSED`

## Running the Live API Server (Docker)

```bash
docker build --no-cache -t yubi-bond-pricing-engine:local .
docker run --rm -d -p 8000:8000 --name yubi-bond-api yubi-bond-pricing-engine:local
curl http://127.0.0.1:8000/api/v1/health
docker rm -f yubi-bond-api
```

Local Windows development (from repo root):

```powershell
.\venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --app-dir src --reload --port 8000
```

Endpoints: `/` (service summary), `/docs` (OpenAPI UI), `/api/v1/health`, `/api/v1/bonds/*`, `/api/v1/portfolio/bonds`.

## Core Capabilities & Scope Boundaries

- Fixed-rate bullet bonds with annual, semi-annual, and quarterly schedules, end-of-month preservation, and `SHORT_FINAL` / `LONG_FINAL` stubs.
- Day-count conventions: `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT`, `THIRTY_360` (US), and `THIRTY_E_360` (European).
- **Scope limitation:** Contractual dates are unadjusted (business-day holiday calendars such as Following / Modified-Following / Preceding are not implemented; see [DEFENSE.md](docs/DEFENSE.md)).
- Dirty price, clean price, accrued interest, safeguarded Newton/bisection YTM, Macaulay/modified duration, convexity, DV01, zero-curve interpolation, credit spread, parallel bps shocks, and constant-elasticity demand `Q = Q0 * (P/P0)^(-e)`.
- SQLite-backed saved-bond portfolio CRUD.

## Automated Evaluation, Stability & Verification Gates

Full weighted scorecard (`35 / 25 / 20 / 20`, writes `scorecard.json`):

```powershell
make evaluate
```

Repeated stability (10 consecutive pytest runs) & exhaustive 10,000-example Hypothesis property suite:

```powershell
make stability
make test-full
```

Note on mutation testing: `mutmut` requires POSIX `fork()`/`resource` and is not supported natively on Windows; directional perturbation tests live in [test_quantlib_and_properties.py](tests/test_quantlib_and_properties.py).

## Layout

```text
src/app/               modular FastAPI pricing, analytics, and SQLite code
tests/                 unit, Java-parity, QuantLib, Hypothesis, and determinism tests
scripts/               container demo, 10x stability, gates, and scorecard generator
benchmarks/            reproducible statistical benchmark runner and baseline.json
docs/DEFENSE.md        architecture diagram, trade-offs, and 5-min defense walkthrough
requirements.lock.txt  hash-locked Linux dependencies for Docker (--require-hashes)
data/                  local SQLite storage
```
