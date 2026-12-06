import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINNED_RE = re.compile(r"^[A-Za-z0-9._-]+(\[[A-Za-z0-9._,-]+\])?==[^\s;]+(\s*;.*)?$")
HASH_RE = re.compile(r"^--hash=sha256:[0-9a-f]{64}$")


def check_file(path: Path, require_hashes: bool = False) -> list[str]:
    errors: list[str] = []
    if not path.exists():
        return [f"Missing dependency file: {path.name}"]

    lines = path.read_text(encoding="utf-8").splitlines()
    saw_pkg = False
    for lineno, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-r "):
            continue
        if require_hashes and HASH_RE.match(line):
            continue
        candidate = line.rstrip("\\").strip() if require_hashes else line
        if not PINNED_RE.match(candidate):
            errors.append(f"{path.name}:{lineno} is not strictly pinned with '==': {line}")
        else:
            saw_pkg = True
    if require_hashes and not saw_pkg:
        errors.append(f"{path.name} contains no hash-locked packages.")
    return errors


def main() -> int:
    errors = (
        check_file(ROOT / "requirements.txt")
        + check_file(ROOT / "requirements-dev.txt")
        + check_file(ROOT / "requirements.lock.txt", require_hashes=True)
    )
    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1
    print(
        "OK: All direct dependencies in requirements.txt, requirements-dev.txt, "
        "and requirements.lock.txt are pinned with == (with sha256 hashes in lock)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
