"""Reproducible microbenchmark, batch throughput, and market-tick regression runner."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import tracemalloc
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from app.analytics import curve_price  # noqa: E402
from app.pricing import calculate_dirty_price, calculate_ytm, generate_cash_flows  # noqa: E402
from app.schemas import BondInput, CashFlow, YieldCurvePoint  # noqa: E402

BASELINE_PATH = ROOT / "benchmarks" / "baseline.json"


def _make_bond(years: int, convention: str = "ACT_365F") -> BondInput:
    return BondInput.model_validate(
        {
            "faceValue": 100,
            "couponRate": 0.05,
            "issueDate": "2024-01-01",
            "maturityDate": f"{2024 + years}-01-01",
            "settlementDate": "2024-04-01",
            "frequency": "QUARTERLY",
            "dayCountConvention": convention,
        }
    )


def _naive_dirty_price(bond: BondInput, market_yield: float) -> float:
    """Naive uncached baseline: rebuilds schedule and discounts in pure float per call."""
    flows = generate_cash_flows(bond)
    return sum(
        float(flow.amount) / math.pow(1.0 + market_yield, flow.year_fraction)
        for flow in flows
        if flow.year_fraction >= 0
    )


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = (len(sorted_values) - 1) * pct
    low = math.floor(idx)
    high = math.ceil(idx)
    if low == high:
        return sorted_values[low]
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (idx - low)


def _measure(
    label: str,
    fn,
    *,
    warmup: int = 5,
    repetitions: int = 30,
    ops_per_rep: int = 1,
    inner_loops: int = 1,
) -> dict[str, float]:
    for _ in range(warmup):
        fn()

    tracemalloc.start()
    fn()
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    samples_us: list[float] = []
    total_ops_per_rep = ops_per_rep * inner_loops
    for _ in range(repetitions):
        start = time.perf_counter_ns()
        for _ in range(inner_loops):
            fn()
        elapsed_us = (time.perf_counter_ns() - start) / 1_000.0
        samples_us.append(elapsed_us / inner_loops)

    sorted_samples = sorted(samples_us)
    mean_us = statistics.fmean(sorted_samples)
    stdev_us = statistics.stdev(sorted_samples) if len(sorted_samples) > 1 else 0.0
    ci95_us = 1.96 * stdev_us / math.sqrt(len(sorted_samples))
    p50 = _percentile(sorted_samples, 0.50)
    p95 = _percentile(sorted_samples, 0.95)
    p99 = _percentile(sorted_samples, 0.99)
    total_sec = (sum(sorted_samples) * inner_loops) / 1_000_000.0
    throughput = (repetitions * total_ops_per_rep) / total_sec if total_sec > 0 else 0.0
    return {
        "label": label,
        "repetitions": repetitions,
        "ops_per_rep": total_ops_per_rep,
        "median_us": round(p50, 3),
        "p50_us": round(p50, 3),
        "p95_us": round(p95, 3),
        "p99_us": round(p99, 3),
        "mean_us": round(mean_us, 3),
        "ci95_half_width_us": round(ci95_us, 3),
        "throughput_ops_s": round(throughput, 2),
        "peak_memory_kib": round(peak_bytes / 1024.0, 2),
    }


def _run_batch(flows: list[CashFlow], count: int) -> Decimal:
    total = Decimal("0")
    for idx in range(count):
        y = 0.04 + (idx % 20) * 0.001
        total += calculate_dirty_price(flows, y)
    return total


def _quantlib_cross_check() -> dict[str, float] | None:
    try:
        import QuantLib as ql
    except ImportError:
        return None

    bond = BondInput(
        faceValue=Decimal("100"),
        couponRate=Decimal("0.05"),
        issueDate=date(2024, 1, 1),
        maturityDate=date(2034, 1, 1),
        settlementDate=date(2024, 4, 1),
        frequency="QUARTERLY",
        dayCountConvention="THIRTY_E_360",
    )
    flows = generate_cash_flows(bond)
    ql.Settings.instance().evaluationDate = ql.Date(1, 4, 2024)
    dc = ql.Thirty360(ql.Thirty360.European)
    sched = ql.Schedule(
        ql.Date(1, 1, 2024),
        ql.Date(1, 1, 2034),
        ql.Period(ql.Quarterly),
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Forward,
        False,
    )
    ql_bond = ql.FixedRateBond(0, 100.0, sched, [0.05], dc)
    yubi_stat = _measure("10Y_30E360_yubi_price", lambda: calculate_dirty_price(flows, 0.05))
    ql_stat = _measure(
        "10Y_30E360_quantlib_price_ref",
        lambda: ql_bond.dirtyPrice(0.05, dc, ql.Compounded, ql.Annual),
    )
    return {
        "yubi_p50_us": yubi_stat["p50_us"],
        "quantlib_p50_us": ql_stat["p50_us"],
        "note": "Cross-library reference comparison only (different precision/object models).",
    }


def _market_tick_reprice_benchmark() -> dict[str, object]:
    portfolio = [_make_bond(years) for years in (1, 2, 5, 10, 20, 30) for _ in range(16)]
    precomputed = [(b, generate_cash_flows(b)) for b in portfolio]
    base_curve = [
        YieldCurvePoint(maturityYears=1.0, zeroRate=0.032),
        YieldCurvePoint(maturityYears=5.0, zeroRate=0.041),
        YieldCurvePoint(maturityYears=30.0, zeroRate=0.049),
    ]
    ticked_curve = [
        YieldCurvePoint(maturityYears=p.maturity_years, zeroRate=p.zero_rate + 0.0015)
        for p in base_curve
    ]

    def _reprice_once(curve: list[YieldCurvePoint], spread: float) -> bytes:
        results = [str(curve_price(b, curve, spread, flows=flows)[0]) for b, flows in precomputed]
        return json.dumps(results).encode("utf-8")

    snap1 = _reprice_once(ticked_curve, 0.0085)
    snap2 = _reprice_once(ticked_curve, 0.0085)
    deterministic = snap1 == snap2

    stat = _measure(
        "market_tick_portfolio_96_bonds",
        lambda: _reprice_once(ticked_curve, 0.0085),
        warmup=3,
        repetitions=30,
        ops_per_rep=len(precomputed),
    )
    stat["deterministic_byte_identical"] = deterministic
    return stat


def run_benchmarks(include_100k: bool = True, include_1m: bool = False) -> dict[str, object]:
    instruments: list[dict[str, float]] = []
    for years in (1, 10, 30):
        bond = _make_bond(years)
        flows = generate_cash_flows(bond)
        price = calculate_dirty_price(flows, 0.05)
        instruments.append(
            _measure(
                f"{years}Y_price",
                lambda f=flows: calculate_dirty_price(f, 0.05),
                inner_loops=50,
            )
        )
        instruments.append(
            _measure(
                f"{years}Y_ytm",
                lambda f=flows, p=float(price): calculate_ytm(f, p),
                inner_loops=10,
            )
        )
        instruments.append(
            _measure(
                f"{years}Y_naive_baseline",
                lambda b=bond: _naive_dirty_price(b, 0.05),
                inner_loops=20,
            )
        )

    one_year_flows = generate_cash_flows(_make_bond(1))
    batches: list[dict[str, float]] = [
        _measure(
            "batch_1k_1Y_price",
            lambda: _run_batch(one_year_flows, 1_000),
            warmup=1,
            repetitions=10,
            ops_per_rep=1_000,
        )
    ]
    if include_100k:
        batches.append(
            _measure(
                "batch_100k_1Y_price",
                lambda: _run_batch(one_year_flows, 100_000),
                warmup=1,
                repetitions=3,
                ops_per_rep=100_000,
            )
        )
    if include_1m:
        batches.append(
            _measure(
                "batch_1m_1Y_price",
                lambda: _run_batch(one_year_flows, 1_000_000),
                warmup=0,
                repetitions=1,
                ops_per_rep=1_000_000,
            )
        )

    return {
        "environment": {
            "python_version": sys.version.split()[0],
            "repetitions": 30,
            "warmup": 5,
        },
        "instruments": instruments,
        "batches": batches,
        "market_tick_reprice": _market_tick_reprice_benchmark(),
        "quantlib_reference": _quantlib_cross_check(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--include-1m", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = run_benchmarks(include_100k=True, include_1m=args.include_1m)

    if args.update_baseline:
        BASELINE_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    regressions: list[str] = []
    if BASELINE_PATH.exists() and not args.update_baseline:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        base_map = {item["label"]: item for item in baseline.get("instruments", [])}
        for item in report["instruments"]:
            label = item["label"]
            if label.endswith("_naive_baseline") or label not in base_map:
                continue
            base = base_map[label]
            base_p99 = float(base["p99_us"])
            cur_p99 = float(item["p99_us"])
            # Require both >10% p99 increase and non-overlapping 95% confidence intervals
            # (with a small floor for sub-100us OS scheduler jitter).
            allowed_p99 = max(base_p99 * 1.10, base_p99 + 15.0)
            cur_low = float(item["mean_us"]) - float(item["ci95_half_width_us"])
            base_high = float(base["mean_us"]) + float(base["ci95_half_width_us"])
            statistically_slower = cur_low > base_high * 1.10
            if cur_p99 > allowed_p99 and statistically_slower:
                regressions.append(
                    f"{label}: p99 {cur_p99} us > allowed {allowed_p99:.2f} us "
                    f"(baseline {base_p99} us)"
                )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["instruments"]:
            print(
                f"{item['label']:22s} p50={item['p50_us']:8.2f}us p95={item['p95_us']:8.2f}us "
                f"p99={item['p99_us']:8.2f}us ci95=+/-{item['ci95_half_width_us']:6.2f}us "
                f"tp={item['throughput_ops_s']:10.1f} ops/s mem={item['peak_memory_kib']:6.2f}KiB"
            )
        for batch in report["batches"]:
            print(
                f"{batch['label']:22s} p50={batch['p50_us'] / 1000:8.2f}ms "
                f"p99={batch['p99_us'] / 1000:8.2f}ms "
                f"tp={batch['throughput_ops_s']:10.1f} ops/s mem={batch['peak_memory_kib']:6.2f}KiB"
            )
        tick = report["market_tick_reprice"]
        print(
            f"{tick['label']:22s} p50={tick['p50_us']:8.2f}us p99={tick['p99_us']:8.2f}us "
            f"tp={tick['throughput_ops_s']:10.1f} ops/s "
            f"deterministic={tick['deterministic_byte_identical']}"
        )

    if regressions:
        for reg in regressions:
            print(f"REGRESSION: {reg}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
