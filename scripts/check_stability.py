"""Run the normal pytest suite repeatedly to verify zero flakiness."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()

    durations: list[float] = []
    for idx in range(1, args.runs + 1):
        start = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = time.perf_counter() - start
        durations.append(elapsed)
        summary = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        if proc.returncode != 0:
            print(f"FAIL on run {idx}/{args.runs} ({elapsed:.2f}s):")
            print(proc.stdout)
            print(proc.stderr)
            return 1
        print(f"Run {idx:2d}/{args.runs}: PASS ({elapsed:.2f}s) - {summary}")

    total = sum(durations)
    print(
        f"\nOK: {args.runs}/{args.runs} repeated pytest runs passed "
        f"(min={min(durations):.2f}s, max={max(durations):.2f}s, total={total:.2f}s)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
