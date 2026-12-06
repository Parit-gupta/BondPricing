"""Automated one-command evaluation harness for YUBI Bond Pricing Engine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable


def _run(
    cmd: list[str], *, env: dict[str, str] | None = None, timeout: int = 180
) -> tuple[int, float, str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    start = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        env=merged_env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    elapsed = round(time.perf_counter() - start, 3)
    output = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode, elapsed, output


def _wait_http_ok(url: str, timeout_sec: float = 20.0) -> tuple[bool, str]:
    deadline = time.perf_counter() + timeout_sec
    last_err = "no response"
    while time.perf_counter() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                if resp.status == 200:
                    return True, body[:200]
                last_err = f"HTTP {resp.status}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = str(exc)
        time.sleep(0.4)
    return False, last_err


def _check_docker_gate() -> dict[str, object]:
    start = time.perf_counter()
    image = "yubi-bond-pricing-engine:eval"
    container = "yubi-eval-cleanroom"
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)
    rc_build, _, out_build = _run(["docker", "build", "-t", image, "."], timeout=180)
    if rc_build != 0:
        return {
            "name": "docker_clean_room_gate",
            "passed": False,
            "hard_fail": True,
            "duration_s": round(time.perf_counter() - start, 3),
            "detail": f"docker build failed: {out_build[-400:]}",
        }
    try:
        rc_run, _, out_run = _run(
            ["docker", "run", "-d", "--rm", "-p", "18080:8000", "--name", container, image],
            timeout=30,
        )
        if rc_run != 0:
            return {
                "name": "docker_clean_room_gate",
                "passed": False,
                "hard_fail": True,
                "duration_s": round(time.perf_counter() - start, 3),
                "detail": f"docker run failed: {out_run[-400:]}",
            }
        ok_health, detail_health = _wait_http_ok("http://127.0.0.1:18080/api/v1/health", 25.0)
        ok_root, detail_root = _wait_http_ok("http://127.0.0.1:18080/", 5.0)
        ok_docs, detail_docs = _wait_http_ok("http://127.0.0.1:18080/docs", 5.0)
        elapsed = round(time.perf_counter() - start, 3)
        passed = ok_health and ok_root and ok_docs and elapsed < 180.0
        return {
            "name": "docker_clean_room_gate",
            "passed": passed,
            "hard_fail": True,
            "duration_s": elapsed,
            "detail": (
                f"health={ok_health} root={ok_root} docs={ok_docs} ({elapsed}s)"
                if passed
                else f"health={detail_health}; root={detail_root}; docs={detail_docs}"
            ),
        }
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


def _check_readme_uvicorn_gate() -> dict[str, object]:
    start = time.perf_counter()
    proc = subprocess.Popen(
        [PYTHON, "-m", "uvicorn", "app.main:app", "--app-dir", "src", "--port", "18081"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ok_health, detail_h = _wait_http_ok("http://127.0.0.1:18081/api/v1/health", 15.0)
        ok_root, detail_r = _wait_http_ok("http://127.0.0.1:18081/", 5.0)
        passed = ok_health and ok_root
        return {
            "name": "readme_start_command",
            "passed": passed,
            "hard_fail": True,
            "duration_s": round(time.perf_counter() - start, 3),
            "detail": "uvicorn / and /api/v1/health returned HTTP 200"
            if passed
            else f"{detail_h} | {detail_r}",
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _check_defense_doc() -> dict[str, object]:
    path = ROOT / "docs" / "DEFENSE.md"
    if not path.exists():
        return {
            "name": "defense_playbook",
            "passed": False,
            "hard_fail": False,
            "duration_s": 0.0,
            "detail": "docs/DEFENSE.md missing",
        }
    text = path.read_text(encoding="utf-8")
    required_drills = [
        "Add a day count",
        "Modify rounding",
        "Quarterly / semiannual",
        "Floating-rate / callable",
        "Calendar swap",
        "Ex-coupon support",
        "Elasticity-model replacement",
        "10x scale strategy",
    ]
    missing = [d for d in required_drills if d.lower() not in text.lower()]
    has_diagram = "Architecture Diagram" in text and "```" in text
    has_tradeoffs = "Design Decisions & Trade-Offs" in text
    passed = not missing and has_diagram and has_tradeoffs
    return {
        "name": "defense_playbook",
        "passed": passed,
        "hard_fail": False,
        "duration_s": 0.0,
        "detail": (
            "Architecture diagram, trade-offs, and all 8 modified-constraint drills verified"
            if passed
            else f"Missing items: {missing}, diagram={has_diagram}, tradeoffs={has_tradeoffs}"
        ),
    }


def main() -> int:
    (ROOT / "tmp").mkdir(parents=True, exist_ok=True)
    cov_json = ROOT / "tmp" / "coverage.json"

    # Pillar 1: Correctness & Invariants (35%)
    rc_pytest, t_pytest, out_pytest = _run(
        [
            PYTHON,
            "-m",
            "pytest",
            "-q",
            "--cov=src/app",
            "--cov-branch",
            f"--cov-report=json:{cov_json}",
        ],
        timeout=180,
    )
    total_cov = 0.0
    pricing_cov = 0.0
    analytics_cov = 0.0
    if cov_json.exists():
        cov_data = json.loads(cov_json.read_text(encoding="utf-8"))
        total_cov = round(float(cov_data["totals"]["percent_covered"]), 2)
        files = cov_data.get("files", {})
        for key, val in files.items():
            norm = key.replace("\\", "/")
            if norm.endswith("src/app/pricing.py"):
                pricing_cov = round(float(val["summary"]["percent_covered"]), 2)
            elif norm.endswith("src/app/analytics.py"):
                analytics_cov = round(float(val["summary"]["percent_covered"]), 2)

    cov_detail = (
        f"total={total_cov}%, pricing.py={pricing_cov}%, analytics.py={analytics_cov}%"
    )
    p1_checks = [
        {
            "name": "pytest_suite_and_parity",
            "passed": rc_pytest == 0,
            "hard_fail": True,
            "duration_s": t_pytest,
            "detail": out_pytest.splitlines()[-1] if out_pytest else f"exit={rc_pytest}",
        },
        {
            "name": "branch_coverage_total_ge_85",
            "passed": total_cov >= 85.0,
            "hard_fail": False,
            "duration_s": 0.0,
            "detail": cov_detail,
        },
        {
            "name": "core_engines_coverage_ge_88",
            "passed": pricing_cov >= 88.0 and analytics_cov >= 88.0,
            "hard_fail": False,
            "duration_s": 0.0,
            "detail": f"pricing.py={pricing_cov}%, analytics.py={analytics_cov}%",
        },
    ]

    # Pillar 2: Engineering Rigor (25%)
    rc_struct, t_struct, out_struct = _run([PYTHON, "scripts/check_structure.py"])
    rc_deps, t_deps, out_deps = _run([PYTHON, "scripts/check_dependencies.py"])
    rc_hard, t_hard, out_hard = _run([PYTHON, "scripts/check_hardcoding.py"])
    rc_sub, t_sub, out_sub = _run([PYTHON, "scripts/check_submission.py"])
    rc_ruff, t_ruff, out_ruff = _run(
        [PYTHON, "-m", "ruff", "check", "src", "tests", "scripts", "benchmarks"]
    )
    rc_mypy, t_mypy, out_mypy = _run([PYTHON, "-m", "mypy", "src"])
    docker_check = _check_docker_gate()
    readme_check = _check_readme_uvicorn_gate()

    p2_checks = [
        {
            "name": "structure_and_dockerfile",
            "passed": rc_struct == 0,
            "hard_fail": True,
            "duration_s": t_struct,
            "detail": out_struct,
        },
        {
            "name": "pinned_dependencies",
            "passed": rc_deps == 0,
            "hard_fail": True,
            "duration_s": t_deps,
            "detail": out_deps,
        },
        {
            "name": "no_hardcoded_tables_or_isins",
            "passed": rc_hard == 0,
            "hard_fail": True,
            "duration_s": t_hard,
            "detail": out_hard,
        },
        {
            "name": "submission_linter",
            "passed": rc_sub == 0,
            "hard_fail": False,
            "duration_s": t_sub,
            "detail": out_sub,
        },
        {
            "name": "ruff_lint",
            "passed": rc_ruff == 0,
            "hard_fail": False,
            "duration_s": t_ruff,
            "detail": out_ruff or "All checks passed",
        },
        {
            "name": "mypy_strict",
            "passed": rc_mypy == 0,
            "hard_fail": False,
            "duration_s": t_mypy,
            "detail": out_mypy,
        },
        docker_check,
        readme_check,
    ]

    # Pillar 3: Performance (20%)
    rc_bench, t_bench, out_bench = _run([PYTHON, "benchmarks/benchmark.py", "--json"], timeout=180)
    bench_ok = rc_bench == 0
    bench_detail = f"exit={rc_bench}"
    tick_deterministic = False
    if bench_ok:
        try:
            bench_json = json.loads(out_bench)
            tick_deterministic = bool(
                bench_json.get("market_tick_reprice", {}).get("deterministic_byte_identical", False)
            )
            inst = {i["label"]: i["p50_us"] for i in bench_json.get("instruments", [])}
            bench_detail = (
                f"1Y_price={inst.get('1Y_price')}us, "
                f"10Y_price={inst.get('10Y_price')}us, "
                f"30Y_price={inst.get('30Y_price')}us"
            )
        except json.JSONDecodeError:
            bench_ok = False
            bench_detail = "benchmark JSON parse failed"

    p3_checks = [
        {
            "name": "benchmarks_and_p99_regression",
            "passed": bench_ok,
            "hard_fail": False,
            "duration_s": t_bench,
            "detail": bench_detail,
        },
        {
            "name": "market_tick_reprice_determinism",
            "passed": tick_deterministic,
            "hard_fail": False,
            "duration_s": 0.0,
            "detail": f"deterministic={tick_deterministic}",
        },
    ]

    # Pillar 4: Technical Defense Preparation (20%)
    defense_check = _check_defense_doc()
    p4_checks = [defense_check]

    pillars_spec = [
        ("Pillar 1: Correctness & Invariants", 35.0, p1_checks),
        ("Pillar 2: Engineering Rigor", 25.0, p2_checks),
        ("Pillar 3: Performance", 20.0, p3_checks),
        ("Pillar 4: Technical Defense", 20.0, p4_checks),
    ]

    pillar_results = []
    total_awarded = 0.0
    disqualifying_reasons: list[str] = []

    for title, weight, checks in pillars_spec:
        passed_count = sum(1 for c in checks if c["passed"])
        total_count = len(checks)
        awarded = round(weight * (passed_count / total_count), 2) if total_count else 0.0
        total_awarded += awarded
        pillar_hard_fail = [c["name"] for c in checks if c["hard_fail"] and not c["passed"]]
        disqualifying_reasons.extend(pillar_hard_fail)
        pillar_results.append(
            {
                "pillar": title,
                "weight": weight,
                "passed_checks": passed_count,
                "total_checks": total_count,
                "passed": passed_count == total_count,
                "awarded_score": awarded,
                "hard_failures": pillar_hard_fail,
                "checks": checks,
            }
        )

    reason_mutmut = (
        "mutmut requires POSIX fork()/resource APIs and does not run reliably on Windows; "
        "mutation-style directional tests are enforced in pytest."
    )
    scorecard = {
        "total_score": round(total_awarded, 2),
        "max_score": 100.0,
        "status": "DISQUALIFYING"
        if disqualifying_reasons
        else ("PASS" if total_awarded == 100.0 else "PARTIAL"),
        "disqualifying": bool(disqualifying_reasons),
        "disqualifying_reasons": disqualifying_reasons,
        "optional_skipped_gates": [
            {
                "name": "mutmut",
                "status": "SKIPPED",
                "reason": reason_mutmut,
            }
        ],
        "pillars": pillar_results,
    }

    (ROOT / "scorecard.json").write_text(json.dumps(scorecard, indent=2), encoding="utf-8")

    print("\n=== YUBI EVALUATION SCORECARD ===")
    header = (
        f"{'Pillar':36s} | {'Checks':8s} | {'Status':6s} | "
        f"{'Weight':6s} | {'Score':6s} | {'HardFail'}"
    )
    print(header)
    print("-" * 88)
    for p in pillar_results:
        checks_str = f"{p['passed_checks']}/{p['total_checks']}"
        status_str = "PASS" if p["passed"] else "FAIL"
        hf = ",".join(p["hard_failures"]) if p["hard_failures"] else "-"
        print(
            f"{p['pillar']:36s} | {checks_str:8s} | {status_str:6s} | "
            f"{p['weight']:6.1f} | {p['awarded_score']:6.2f} | {hf}"
        )
    print("-" * 88)
    print(f"TOTAL SCORE: {scorecard['total_score']:.2f} / 100.00   STATUS: {scorecard['status']}")
    print("Optional skipped: mutmut (POSIX-only; directional perturbation tests run in pytest)")

    return 1 if (disqualifying_reasons or total_awarded < 100.0) else 0


if __name__ == "__main__":
    sys.exit(main())
