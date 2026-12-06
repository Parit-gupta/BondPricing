# YUBI High-Precision Bond Pricing Engine

Solution for **Problem 1 - High-Precision Bond Pricing Engine**: a deterministic, containerized Python 3.13 + FastAPI fixed-income valuation engine supporting term-sheet day-count conventions, stub periods, YTM root-finding, duration/convexity/DV01, zero-curve discounting, scenario shocks, constant-elasticity demand modeling, and SQLite portfolio persistence.

---

## 1. Prerequisites & Quickstart (One-Command Offline Run)

You do **not** need a pre-created `venv`, host Python libraries, or manual environment overrides on a fresh clone. You only need:
- **Docker** (Docker Desktop on Windows/macOS, or Docker Engine on Linux) running
- **GNU `make`** (optional — you can run the two `docker` commands directly if `make` is unavailable)

Run the single automated end-to-end verification command:

```bash
make run
```

*(Equivalent manual Docker commands without `make`: `docker build -t yubi-bond-pricing-engine:local .` followed by `docker run --rm --network=none yubi-bond-pricing-engine:local python scripts/demo.py`. `make demo` is an alias for `make run`.)*

### What `make run` Does Step-by-Step
1. Builds the hash-locked `python:3.13-slim@sha256:...` container image installing pinned runtime packages from [requirements.lock.txt](requirements.lock.txt) via `pip install --require-hashes`.
2. Launches [scripts/demo.py](scripts/demo.py) inside an isolated `--network=none` Linux container (no internet required, no host port conflicts) and runs 7 deterministic checks under the 180-second limit:
   - **Step 1 — Sample & Out-of-Sample Valuation:** Prices fixed bonds (`ACT_365`, `THIRTY_360` par, `ACT_ACT`, `THIRTY_E_360` with `LONG_FINAL` stub) plus **5 seeded (`seed=20261206`) out-of-sample random bonds** (proving zero hardcoded tables).
   - **Step 2 — Round-Trip Parity:** Verifies `price -> yield -> price` across all 9 bonds (`max |P_reprice - P_dirty| = 0`).
   - **Step 3 — Risk & Bump-and-Reprice:** Computes Macaulay/modified duration, convexity, and central DV01, cross-checking exact DV01 against 1st-order Taylor approximation.
   - **Step 4 — Price Elasticity of Demand:** Computes $Q = Q_0 (P / P_0)^{-e}$ with explicit clean-price anchor assumptions printed.
   - **Step 5 — Zero-Curve & Scenario Shocks:** Prices along a piecewise-linear zero curve (`+50 bps` credit spread), enforces no-arbitrage discount factors in `(0, 1]`, solves implied `effectiveYield`, and runs `-100` to `+100 bps` parallel yield shocks.
   - **Step 6 — Invariants & API Contract:** Verifies par-bond parity, strict yield-price monotonicity, 8-worker thread-pool determinism, and FastAPI `TestClient` `HTTP 200` responses across health + 5 pricing routes.
   - **Step 7 — 96-Bond Tick Reprice Benchmark:** Reports `p50`, `p99`, `bonds/s`, environment details, and ends with `ALL CHECKS PASSED` (exiting non-zero on any failure).

---

## 2. How to Start & Explore the Live API Server

### Option A: Run the API Container (Recommended)
```bash
docker build -t yubi-bond-pricing-engine:local .
docker run --rm -d -p 8000:8000 --name yubi-bond-api yubi-bond-pricing-engine:local
```
- **Swagger UI (Search & Test All Endpoints in Browser):** Open `http://127.0.0.1:8000/docs`
- **Service Info:** `GET http://127.0.0.1:8000/`
- **Health Check:** `GET http://127.0.0.1:8000/api/v1/health`
- **Stop Container:** `docker rm -f yubi-bond-api`

### Option B: Local Python Virtual Environment Setup (Development & Full Dev Gates)
On **Windows (PowerShell)**:
```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --app-dir src --reload --port 8000
```
On **Linux / macOS**:
```bash
python3.13 -m venv venv
source venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --app-dir src --reload --port 8000
```

---

## 3. API Endpoint Guide (What to Search & What Each Endpoint Does)

All JSON request/response keys use `camelCase`. Validation errors return `HTTP 422`; financial domain errors (e.g., `yield <= -1`, `NaN`/`inf`, malformed curves, `YTM` convergence failures) return `HTTP 400`.

| Method & Path | Required Query / Path Params | Request JSON Body | What It Computes & Returns |
| :--- | :--- | :--- | :--- |
| `GET /` | — | — | Service metadata, status, and links to `/docs` and `/api/v1/health` |
| `GET /api/v1/health` | — | — | Readiness health probe (`{"status": "ok"}`) |
| `POST /api/v1/bonds/price` | `?yield=0.05` | `BondInput` | Dirty present value (`Decimal`, 6 dp) |
| `POST /api/v1/bonds/ytm` | `?targetPrice=101.21` | `BondInput` | Yield to maturity solved via safeguarded Newton-Raphson + bisection |
| `POST /api/v1/bonds/valuation` | `?marketYield=0.05` | `BondInput` | `dirtyPrice`, `cleanPrice`, `accruedInterest`, `marketYield` |
| `POST /api/v1/bonds/cash-flows` | — | `BondInput` | Coupon + principal schedule (`paymentDate`, `amount`, `yearFraction`) |
| `POST /api/v1/bonds/risk` | `?marketYield=0.05` | `BondInput` | Valuation + `macaulayDuration`, `modifiedDuration`, `convexity`, `dv01` |
| `POST /api/v1/bonds/curve-valuation` | — | `CurveValuationInput` | Zero-curve `dirtyPrice`, `cleanPrice`, `accruedInterest`, `effectiveYield`, `discountFactors` |
| `POST /api/v1/bonds/scenarios` | — | `ScenarioInput` | Shocked dirty price, `priceChange`, and 2nd-order `durationConvexityEstimate` per bps shock |
| `POST /api/v1/bonds/demand` | — | `DemandInput` | Constant-elasticity demand $Q = Q_0 (P / P_0)^{-e}$ |
| `POST /api/v1/bonds/valuation-demand` | — | `ValuationDemandInput` | Combines `/valuation` (`cleanPrice`) with demand estimation in one call |
| `GET /api/v1/portfolio/bonds` | — | — | Lists all bonds persisted in SQLite (`data/bonds.db`) |
| `POST /api/v1/portfolio/bonds` | — | `SavedBondCreate` | Saves a named `BondInput` record to SQLite (`HTTP 201`) |
| `DELETE /api/v1/portfolio/bonds/{bond_id}` | `bond_id` (int) | — | Deletes saved bond by ID (`HTTP 204`, or `404` if missing) |

### Quick API Test Examples (`curl` / PowerShell)

**1. Value a bond (`POST /api/v1/bonds/valuation?marketYield=0.05`):**
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/bonds/valuation?marketYield=0.05" \
  -H "Content-Type: application/json" \
  -d '{
    "faceValue": 100,
    "couponRate": 0.05,
    "issueDate": "2023-01-01",
    "maturityDate": "2024-01-01",
    "settlementDate": "2023-04-01",
    "frequency": "ANNUAL",
    "dayCountConvention": "ACT_365",
    "stubType": "SHORT_FINAL"
  }'
```

**2. Zero-curve valuation with credit spread (`POST /api/v1/bonds/curve-valuation`):**
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/bonds/curve-valuation" \
  -H "Content-Type: application/json" \
  -d '{
    "bond": {
      "faceValue": 1000,
      "couponRate": 0.06,
      "issueDate": "2023-01-01",
      "maturityDate": "2028-01-01",
      "settlementDate": "2023-01-01",
      "frequency": "ANNUAL",
      "dayCountConvention": "THIRTY_360"
    },
    "curve": [
      {"maturityYears": 1.0, "zeroRate": 0.035},
      {"maturityYears": 5.0, "zeroRate": 0.044},
      {"maturityYears": 10.0, "zeroRate": 0.048}
    ],
    "creditSpread": 0.005
  }'
```

---

## 4. Core Capabilities & Deliberate Scope Boundaries

- **Schedules & Stubs:** `ANNUAL`, `SEMI_ANNUAL`, `QUARTERLY` coupon schedules, end-of-month preservation, and `SHORT_FINAL` / `LONG_FINAL` stub periods.
- **Day-Count Conventions:** `ACT_360`, `ACT_365`, `ACT_365F`, `ACT_ACT` (leap-year splitting), `THIRTY_360` (US), and `THIRTY_E_360` (Eurobond).
- **Arithmetic & Yield Convention:** Monetary accumulation uses `Decimal` (`prec=20`, `ROUND_HALF_EVEN`) while discounting uses annual effective compounding $(1 + y)^{-t}$.
- **Scope Boundary:** Contractual schedule dates are unadjusted calendar dates (business-day holiday calendars such as Following / Modified-Following / Preceding are out of scope; see [docs/DEFENSE.md](docs/DEFENSE.md)).

---

## 5. Verification, Testing & Benchmarking Commands

After setting up `venv` with `requirements-dev.txt`, you can run all automated engineering checks:

| Command | What It Runs & Checks |
| :--- | :--- |
| `make test` | Full `pytest` suite (`97` unit, Java-parity, QuantLib 1.44 differential, Hypothesis 200-example property, determinism, and error tests) |
| `make test-full` | Exhaustive `10,000`-example Hypothesis property suite (`YUBI_HYPOTHESIS_PROFILE=full`) |
| `make stability` | Runs `pytest -q` `10` consecutive times via [scripts/check_stability.py](scripts/check_stability.py) to catch flakiness |
| `make lint` | Runs `ruff check src tests scripts benchmarks` |
| `make typecheck` | Runs `mypy src` in `strict = true` mode across all `9` source files |
| `make benchmark` | Microbenchmarks (`1Y`, `10Y`, `30Y`), `1k`/`100k` batches, and 96-bond tick reprice vs. [benchmarks/baseline.json](benchmarks/baseline.json) |
| `make evaluate` | Runs all 4 weighted pillars (`35 / 25 / 20 / 20`), Docker & Uvicorn HTTP gates, and writes `scorecard.json` |

Individual standalone gate scripts:
- `python scripts/check_structure.py` — verifies required folders, `Dockerfile` `@sha256` pin, and `--require-hashes`
- `python scripts/check_dependencies.py` — verifies `==` pinning in `requirements*.txt` and SHA-256 hashes in `requirements.lock.txt`
- `python scripts/check_hardcoding.py` — scans `src/` for hardcoded lookup tables or ISIN constants
- `python scripts/check_submission.py` — validates [SUBMISSION.md](SUBMISSION.md) word limit (`<= 800`), required headers, 8 sections, and commit SHA

*Note on mutation testing:* `mutmut` requires POSIX `fork()`/`resource` APIs and is not supported natively on Windows; directional perturbation tests run in [tests/test_quantlib_and_properties.py](tests/test_quantlib_and_properties.py).

---

## 6. Repository Layout

```text
src/app/               FastAPI app, schemas, day-count, pricing, analytics, SQLite models
tests/                 Unit, reference-parity, QuantLib, Hypothesis, error, and concurrency tests
scripts/               Offline Docker demo, 10x stability, static gates, and evaluation harness
benchmarks/            Statistical p50/p95/p99 benchmark runner and baseline.json
docs/DEFENSE.md        Architecture diagram, trade-offs, 8 constraint drills, 5-min defense script
Dockerfile             Immutable @sha256 base image with --require-hashes lockfile install
requirements*.txt      Runtime, dev, and hash-locked Linux dependency specifications
SUBMISSION.md          Concise 8-section engineering report (<= 800 words)
```
