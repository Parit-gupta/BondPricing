"""Non-interactive offline evaluation demo for YUBI Bond Pricing Engine."""

from __future__ import annotations

import json
import os
import platform
import random
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
for path_entry in (str(ROOT), str(SRC_DIR)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

from benchmarks.benchmark import _market_tick_reprice_benchmark  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.analytics import curve_price, risk_metrics  # noqa: E402
from app.main import app  # noqa: E402
from app.pricing import (  # noqa: E402
    PRICE_SCALE,
    calculate_accrued_interest,
    calculate_clean_price,
    calculate_demand,
    calculate_dirty_price,
    calculate_ytm,
    generate_cash_flows,
)
from app.schemas import (  # noqa: E402
    BondInput,
    DayCountConvention,
    PaymentFrequency,
    StubType,
    YieldCurvePoint,
)

FIXTURE_PATH = ROOT / "tests" / "fixtures" / "market_data.json"
SEED = 20261206


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _generate_seeded_bonds(seed: int, count: int = 5) -> list[tuple[str, BondInput, float]]:
    rng = random.Random(seed)
    conventions = list(DayCountConvention)
    frequencies = list(PaymentFrequency)
    stubs = list(StubType)
    samples: list[tuple[str, BondInput, float]] = []
    for idx in range(count):
        face = Decimal(str(rng.choice([100, 500, 1000, 2500])))
        coupon_bps = rng.randint(150, 950)
        coupon = Decimal(coupon_bps) / Decimal("10000")
        issue = date(2021 + rng.randint(0, 3), rng.randint(1, 12), rng.randint(1, 28))
        tenor_days = rng.randint(400, 2500)
        maturity = issue + timedelta(days=tenor_days)
        settle_offset = rng.randint(15, tenor_days - 30)
        settlement = issue + timedelta(days=settle_offset)
        market_yield = round(rng.uniform(0.015, 0.11), 4)
        bond = BondInput(
            faceValue=face,
            couponRate=coupon,
            issueDate=issue,
            maturityDate=maturity,
            settlementDate=settlement,
            frequency=rng.choice(frequencies),
            dayCountConvention=conventions[idx % len(conventions)],
            stubType=stubs[idx % len(stubs)],
        )
        label = (
            f"OOS_{idx + 1}_{bond.day_count_convention.value}_{bond.frequency.value}"
            f"_{bond.stub_type.value}"
        )
        samples.append((label, bond, market_yield))
    return samples


def _section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    start = time.perf_counter()
    warnings.filterwarnings("ignore", category=Warning, module="pydantic")
    fixtures = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    print("YUBI High-Precision Bond Pricing Engine - Automated Offline Run")
    print(
        f"Environment: Python {sys.version.split()[0]} | {platform.system()} "
        f"{platform.machine()} | CPUs={os.cpu_count()} | seed={SEED}"
    )

    # 1. Sample Bond Valuation (fixed conventions + stub + seeded out-of-sample)
    _section("1. Sample Bond Valuation (Fixed + Stub + Seeded Out-of-Sample)")
    ref_case = fixtures["reference_annual_act365"]
    par_case = fixtures["par_bond_on_coupon_date"]
    fixed_samples: list[tuple[str, BondInput, float]] = [
        ("FIX_ACT_365", BondInput.model_validate(ref_case["bond"]), float(ref_case["marketYield"])),
        (
            "FIX_THIRTY_360_PAR",
            BondInput.model_validate(par_case["bond"]),
            float(par_case["marketYield"]),
        ),
        (
            "FIX_ACT_ACT_SEMI",
            BondInput.model_validate(
                {
                    "faceValue": "1000",
                    "couponRate": "0.0625",
                    "issueDate": "2023-01-15",
                    "maturityDate": "2027-01-15",
                    "settlementDate": "2024-05-10",
                    "frequency": "SEMI_ANNUAL",
                    "dayCountConvention": "ACT_ACT",
                }
            ),
            0.055,
        ),
        (
            "FIX_30E_360_LONG_STUB",
            BondInput.model_validate(
                {
                    "faceValue": "1000",
                    "couponRate": "0.055",
                    "issueDate": "2023-01-01",
                    "maturityDate": "2025-04-15",
                    "settlementDate": "2023-07-01",
                    "frequency": "SEMI_ANNUAL",
                    "dayCountConvention": "THIRTY_E_360",
                    "stubType": "LONG_FINAL",
                }
            ),
            0.05,
        ),
    ]
    oos_samples = _generate_seeded_bonds(SEED, count=5)
    all_samples = fixed_samples + oos_samples

    round_trip_records: list[tuple[str, BondInput, float, Decimal]] = []
    for label, bond, market_yield in all_samples:
        flows = generate_cash_flows(bond)
        dirty = calculate_dirty_price(flows, market_yield)
        accrued = calculate_accrued_interest(bond, flows)
        clean = calculate_clean_price(
            bond, market_yield, flows=flows, dirty_price=dirty, accrued_interest=accrued
        )
        solved_ytm = calculate_ytm(flows, float(dirty))
        _require(clean + accrued == dirty, f"{label}: clean + accrued != dirty")
        round_trip_records.append((label, bond, market_yield, dirty))
        print(
            f"  {label:32s} y={market_yield:.4f} dirty={dirty} clean={clean} "
            f"accrued={accrued} ytm={solved_ytm:.8f}"
        )

    # 2. Round-Trip Verification (price -> yield -> price)
    _section("2. Round-Trip Check (Price -> YTM -> Price)")
    max_price_err = Decimal("0")
    max_yield_err = 0.0
    for label, bond, market_yield, dirty in round_trip_records:
        flows = generate_cash_flows(bond)
        solved_ytm = calculate_ytm(flows, float(dirty))
        repriced = calculate_dirty_price(flows, solved_ytm)
        p_err = abs(repriced - dirty)
        y_err = abs(solved_ytm - market_yield)
        if p_err > max_price_err:
            max_price_err = p_err
        if y_err > max_yield_err:
            max_yield_err = y_err
        _require(p_err <= Decimal("0.000010"), f"{label}: round-trip price err {p_err}")
        _require(y_err <= 1e-6, f"{label}: round-trip yield err {y_err}")
    print(
        f"  Tested {len(round_trip_records)} bonds (fixed + seeded OOS): "
        f"max |P_reprice - P_dirty| = {max_price_err}, max |YTM_solved - y| = {max_yield_err:.2e}"
    )

    # 3. Risk Metrics + Bump-and-Reprice Check
    _section("3. Risk Metrics & Bump-and-Reprice Comparison")
    risk_bond = fixed_samples[0][1]
    risk_yield = fixed_samples[0][2]
    risk_flows = generate_cash_flows(risk_bond)
    risk_p0 = calculate_dirty_price(risk_flows, risk_yield)
    mac_dur, mod_dur, conv, dv01 = risk_metrics(risk_bond, risk_yield, flows=risk_flows)
    p_up = calculate_dirty_price(risk_flows, risk_yield + 0.0001)
    p_dn = calculate_dirty_price(risk_flows, risk_yield - 0.0001)
    bump_dv01 = ((p_dn - p_up) / Decimal("2")).quantize(PRICE_SCALE, rounding=ROUND_HALF_EVEN)
    taylor_dv01 = float(risk_p0) * mod_dur * 0.0001
    _require(dv01 == bump_dv01 and dv01 > Decimal("0"), "DV01 bump-and-reprice mismatch")
    print(
        f"  Macaulay={mac_dur:.6f} Modified={mod_dur:.6f} Convexity={conv:.6f} "
        f"DV01(exact)={dv01} vs 1st-order Taylor={taylor_dv01:.6f}"
    )

    # 4. Price Elasticity of Demand
    _section("4. Price Elasticity of Demand")
    dem = fixtures["demand_baseline"]
    est_demand = calculate_demand(
        Decimal(dem["referenceDemand"]),
        Decimal(dem["referencePrice"]),
        Decimal(dem["currentPrice"]),
        Decimal(dem["elasticity"]),
    )
    _require(est_demand < Decimal(dem["referenceDemand"]), "Demand must decrease as price rises")
    print(
        "  Assumption: constant-elasticity Q = Q0 * (P / P0)^(-e) anchored to clean price"
    )
    print(
        f"  Q0={dem['referenceDemand']}, P0={dem['referencePrice']}, P={dem['currentPrice']}, "
        f"e={dem['elasticity']} -> Estimated Q = {est_demand}"
    )

    # 5. Curve Valuation & Scenario Shifts
    _section("5. Curve Valuation & Parallel Scenario Shifts")
    curve_points = [YieldCurvePoint.model_validate(pt) for pt in fixtures["sample_zero_curve"]]
    curve_bond = BondInput.model_validate(par_case["bond"])
    curve_flows = generate_cash_flows(curve_bond)
    c_dirty, dfs = curve_price(curve_bond, curve_points, 0.005, flows=curve_flows)
    c_accrued = calculate_accrued_interest(curve_bond, curve_flows)
    c_clean = calculate_clean_price(
        curve_bond, 0.0, flows=curve_flows, dirty_price=c_dirty, accrued_interest=c_accrued
    )
    c_eff_y = calculate_ytm(curve_flows, float(c_dirty))
    _require(all(0.0 < df <= 1.0 for df in dfs), "Discount factor violated (0, 1] invariant")
    print(
        f"  Curve Valuation (+50bps): dirty={c_dirty}, clean={c_clean}, "
        f"effectiveYield={c_eff_y:.6f}, dfs={len(dfs)} in (0, 1]"
    )
    for shock_bps in (-100, -50, 0, 50, 100):
        dy = shock_bps / 10_000.0
        shocked_p = calculate_dirty_price(risk_flows, risk_yield + dy)
        approx_p = (risk_p0 * Decimal(str(1.0 - mod_dur * dy + 0.5 * conv * dy * dy))).quantize(
            PRICE_SCALE, rounding=ROUND_HALF_EVEN
        )
        print(
            f"    Shock {shock_bps:+4d} bps: exact={shocked_p}, "
            f"Taylor={approx_p}, diff={abs(shocked_p - approx_p)}"
        )

    # 6. Core Invariant Summary + In-Container ASGI API Check
    _section("6. Core Invariant Summary & API Contract Check")
    invariants: list[tuple[str, bool]] = []

    par_flows = generate_cash_flows(curve_bond)
    par_dirty = calculate_dirty_price(par_flows, float(par_case["marketYield"]))
    par_accrued = calculate_accrued_interest(curve_bond, par_flows)
    par_clean = calculate_clean_price(
        curve_bond,
        float(par_case["marketYield"]),
        flows=par_flows,
        dirty_price=par_dirty,
        accrued_interest=par_accrued,
    )
    invariants.append(
        (
            "Par bond on coupon date (clean==face, accrued==0)",
            par_clean == Decimal("1000.000000") and par_accrued == Decimal("0.000000"),
        )
    )

    yields = [0.01 * idx for idx in range(1, 11)]
    mono_prices = [calculate_dirty_price(risk_flows, y) for y in yields]
    invariants.append(
        (
            "Strict price-yield monotonicity (1%..10%)",
            all(left > right for left, right in zip(mono_prices, mono_prices[1:])),
        )
    )

    def _serialize_one(_: int) -> str:
        return str(calculate_dirty_price(curve_flows, 0.0525))

    with ThreadPoolExecutor(max_workers=8) as pool:
        threaded = list(pool.map(_serialize_one, range(32)))
    invariants.append(("Thread-pool determinism (32 calls, 8 workers)", len(set(threaded)) == 1))

    with TestClient(app) as client:
        h = client.get("/api/v1/health")
        v = client.post(
            f"/api/v1/bonds/valuation?marketYield={ref_case['marketYield']}",
            json=ref_case["bond"],
        )
        r = client.post(
            f"/api/v1/bonds/risk?marketYield={ref_case['marketYield']}",
            json=ref_case["bond"],
        )
        cv = client.post(
            "/api/v1/bonds/curve-valuation",
            json={
                "bond": par_case["bond"],
                "curve": fixtures["sample_zero_curve"],
                "creditSpread": 0.005,
            },
        )
        sc = client.post(
            "/api/v1/bonds/scenarios",
            json={"bond": ref_case["bond"], "marketYield": 0.05, "shocksBasisPoints": [-50, 50]},
        )
        vd = client.post(
            "/api/v1/bonds/valuation-demand",
            json={
                "bond": par_case["bond"],
                "marketYield": 0.06,
                "referenceDemand": 1000,
                "referencePrice": 1000,
                "elasticity": 1.2,
            },
        )
        api_ok = all(resp.status_code == 200 for resp in (h, v, r, cv, sc, vd))
        invariants.append(
            ("FastAPI endpoint contract (health + 5 pricing endpoints HTTP 200)", api_ok)
        )

    passed_count = 0
    for name, ok in invariants:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name}")
        if ok:
            passed_count += 1
    _require(passed_count == len(invariants), "One or more core invariants failed")
    print(f"  Invariants summary: {passed_count}/{len(invariants)} passed")

    # 7. Benchmark Snippet (96-bond market-tick reprice)
    _section("7. Benchmark Snippet (96-Bond Market-Tick Reprice)")
    tick = _market_tick_reprice_benchmark()
    _require(bool(tick["deterministic_byte_identical"]), "96-bond reprice was not deterministic")
    print(
        f"  96-bond tick reprice: p50={tick['p50_us']:.2f}us ({tick['p50_us'] / 1000:.2f}ms) | "
        f"p99={tick['p99_us']:.2f}us ({tick['p99_us'] / 1000:.2f}ms) | "
        f"throughput={tick['throughput_ops_s']:.1f} bonds/s | "
        f"deterministic={tick['deterministic_byte_identical']}"
    )

    elapsed = time.perf_counter() - start
    _require(elapsed < 180.0, f"Execution exceeded 180s limit ({elapsed:.2f}s)")
    print(f"\nCompleted in {elapsed:.2f}s (limit 180.00s).")
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"\nCHECKS FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
