"""One-command end-to-end demo: build container, run live API valuation, clean up."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "market_data.json"
IMAGE = "yubi-bond-pricing-engine:demo"
CONTAINER = "yubi-demo-container"
BASE_URL = "http://127.0.0.1:18082"


def _wait_health(timeout_sec: float = 25.0) -> None:
    deadline = time.perf_counter() + timeout_sec
    last_err = "not ready"
    while time.perf_counter() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/api/v1/health", timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = str(exc)
        time.sleep(0.4)
    raise RuntimeError(f"Demo container failed health check: {last_err}")


def _post_json(path: str, payload: object) -> object:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    start = time.perf_counter()
    fixtures = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ref_case = fixtures["reference_annual_act365"]
    curve_case = fixtures["par_bond_on_coupon_date"]
    curve_points = fixtures["sample_zero_curve"]

    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)
    print(f"[demo] Building Docker image {IMAGE}...")
    build = subprocess.run(["docker", "build", "-t", IMAGE, "."], cwd=ROOT, check=False)
    if build.returncode != 0:
        print("FAIL: docker build failed")
        return 1

    try:
        print(f"[demo] Starting container {CONTAINER} on {BASE_URL}...")
        run = subprocess.run(
            ["docker", "run", "-d", "--rm", "-p", "18082:8000", "--name", CONTAINER, IMAGE],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != 0:
            print(f"FAIL: docker run failed: {run.stderr}")
            return 1

        _wait_health()
        val_url = f"/api/v1/bonds/valuation?marketYield={ref_case['marketYield']}"
        valuation = _post_json(val_url, ref_case["bond"])
        risk_url = f"/api/v1/bonds/risk?marketYield={ref_case['marketYield']}"
        risk = _post_json(risk_url, ref_case["bond"])
        curve_val = _post_json(
            "/api/v1/bonds/curve-valuation",
            {
                "bond": curve_case["bond"],
                "curve": curve_points,
                "creditSpread": 0.005,
            },
        )

        print("\n=== YUBI LIVE DEMO OUTPUT ===")
        print("1) POST /api/v1/bonds/valuation (reference_annual_act365):")
        print(json.dumps(valuation, indent=2))
        print("2) POST /api/v1/bonds/risk (reference_annual_act365):")
        print(json.dumps(risk, indent=2))
        print("3) POST /api/v1/bonds/curve-valuation (par_bond + sample_zero_curve + 50bps):")
        print(json.dumps(curve_val, indent=2))
        elapsed = time.perf_counter() - start
        print(f"\n[demo] Completed cleanly in {elapsed:.2f}s (limit 180s).")
        return 0 if elapsed < 180.0 else 1
    finally:
        print(f"[demo] Cleaning up container {CONTAINER}...")
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)


if __name__ == "__main__":
    sys.exit(main())
