<<<<<<< HEAD
# YUBI High-Precision Bond Pricing Engine

Assignment solution for Problem 1: deterministic fixed-income valuation with term-sheet conventions, risk metrics, yield-curve valuation, credit-spread scenarios, and demand elasticity.

## One-command execution (Primary Demo)

Prerequisites (no pre-created `venv` or manual variable overrides required on a fresh clone):
- Docker Desktop (or Docker daemon) running (runs the actual Python 3.13 application container)
- GNU `make`
- Host Python (`py` on Windows, `python3` on Linux/macOS; only launches the standard-library `scripts/demo.py` script, with `DEMO_PYTHON=...` available as an optional override)

Run the end-to-end demo (`make demo`), which builds the hash-locked container, starts the API, submits sample fixtures from `tests/fixtures/market_data.json` to `/api/v1/bonds/valuation`, `/api/v1/bonds/risk`, and `/api/v1/bonds/curve-valuation`, prints live JSON results, and cleans up within 3 minutes:

```powershell
make demo
```

Clean-room manual Docker commands:

```powershell
docker build --no-cache -t yubi-bond-pricing-engine:local .
docker run --rm -d -p 8000:8000 --name yubi-bond-api yubi-bond-pricing-engine:local
curl.exe http://127.0.0.1:8000/api/v1/health
docker rm -f yubi-bond-api
```

Local Windows development (from repo root):

```powershell
.\venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --app-dir src --reload --port 8000
```

Endpoints: `/` (service summary), `/docs` (OpenAPI UI), `/api/v1/health`, `/api/v1/bonds/*`, `/api/v1/portfolio/bonds`.

## Core capabilities & deliberate scope boundaries

- Fixed-rate bullet bonds with annual, semi-annual, and quarterly schedules, end-of-month preservation, and `SHORT_FINAL` / `LONG_FINAL` stubs.
- Day-count conventions: `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT`, `THIRTY_360` (US), and `THIRTY_E_360` (European).
- **Scope limitation:** Contractual dates are unadjusted (business-day holiday calendars such as Following / Modified-Following / Preceding are not implemented; see [DEFENSE.md](docs/DEFENSE.md)).
- Dirty price, clean price, accrued interest, safeguarded Newton/bisection YTM, Macaulay/modified duration, convexity, DV01, zero-curve interpolation, credit spread, parallel bps shocks, and constant-elasticity demand `Q = Q0 * (P/P0)^(-e)`.
- SQLite-backed saved-bond portfolio CRUD.

## Automated evaluation, stability & verification gates

Full weighted scorecard (`35 / 25 / 20 / 20`, writes `scorecard.json`):

```powershell
make evaluate
```

Repeated stability (10 consecutive pytest runs) & exhaustive 10,000-example Hypothesis property suite:

```powershell
make stability
make test-full
```

Individual gates:

```powershell
.\venv\Scripts\python.exe -m pytest -q --cov=src/app --cov-branch
.\venv\Scripts\python.exe -m ruff check src tests scripts benchmarks
.\venv\Scripts\python.exe -m mypy src
.\venv\Scripts\python.exe scripts\check_structure.py
.\venv\Scripts\python.exe scripts\check_dependencies.py
.\venv\Scripts\python.exe scripts\check_hardcoding.py
.\venv\Scripts\python.exe scripts\check_submission.py
.\venv\Scripts\python.exe benchmarks\benchmark.py
```

Note on mutation testing: `mutmut` requires POSIX `fork()`/`resource` and is not supported natively on Windows; directional perturbation tests live in [test_quantlib_and_properties.py](tests/test_quantlib_and_properties.py).

## Layout

```text
src/app/               modular FastAPI pricing, analytics, and SQLite code
tests/                 unit, Java-parity, QuantLib, Hypothesis, and determinism tests
scripts/               demo, 10x stability, gates, and scorecard generator
benchmarks/            reproducible statistical benchmark runner and baseline.json
docs/DEFENSE.md        architecture diagram, trade-offs, and 8 constraint drills
requirements.lock.txt  hash-locked Linux dependencies for Docker (--require-hashes)
data/                  local SQLite storage
```
=======
# BondPricing
>>>>>>> origin/main
