import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PATHS = [
    "README.md",
    "SUBMISSION.md",
    "Dockerfile",
    "Makefile",
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "requirements.lock.txt",
    "src",
    "tests",
    "benchmarks",
    "docs/DEFENSE.md",
]


def main() -> int:
    errors: list[str] = []
    for rel in REQUIRED_PATHS:
        if not (ROOT / rel).exists():
            errors.append(f"Missing required path: {rel}")

    dockerfile = ROOT / "Dockerfile"
    if dockerfile.exists():
        content = dockerfile.read_text(encoding="utf-8")
        has_digest = False
        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.upper().startswith("FROM "):
                if ":latest" in stripped.lower():
                    errors.append(
                        f"Dockerfile line {lineno} uses disallowed ':latest' tag: {stripped}"
                    )
                if "@sha256:" not in stripped.lower():
                    errors.append(
                        f"Dockerfile line {lineno} must pin an immutable @sha256 digest: {stripped}"
                    )
                else:
                    has_digest = True
        if not has_digest:
            errors.append("Dockerfile must specify a FROM image with an immutable @sha256 digest.")
        if "--require-hashes" not in content:
            errors.append("Dockerfile must install dependencies using --require-hashes.")

    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1

    print(
        "OK: Required structure present, Dockerfile pins @sha256 digest, "
        "and pip uses --require-hashes."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
