import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUBMISSION_PATH = ROOT / "SUBMISSION.md"

REQUIRED_HEADERS = [
    "Submission Header:",
    "Candidate Name:",
    "Institution & Roll Identifier:",
    "GitHub Repository Link:",
    "Target Commit Hash:",
]

REQUIRED_SECTIONS = [
    "## 1.",
    "## 2.",
    "## 3.",
    "## 4.",
    "## 5.",
    "## 6.",
    "## 7.",
    "## 8.",
]


def main() -> int:
    if not SUBMISSION_PATH.exists():
        print("FAIL: SUBMISSION.md is missing.")
        return 1

    text = SUBMISSION_PATH.read_text(encoding="utf-8")
    words = [w for w in re.split(r"\s+", text.strip()) if w]
    errors: list[str] = []
    warnings: list[str] = []

    if len(words) > 800:
        errors.append(f"SUBMISSION.md has {len(words)} words (limit is 800).")

    for header in REQUIRED_HEADERS:
        if header not in text:
            errors.append(f"Missing header field: {header}")

    for section in REQUIRED_SECTIONS:
        if section not in text:
            errors.append(f"Missing required section: {section}")

    audit_match = re.search(r"## 8\..*", text, flags=re.DOTALL)
    if not audit_match:
        errors.append("Missing Section 8 AI Assistance Audit Log.")
    else:
        audit_text = audit_match.group(0).lower()
        has_issue = any(
            tok in audit_text for tok in ("failed", "bug", "error", "inverted", "issue")
        )
        has_fix = any(tok in audit_text for tok in ("fixed", "pinned", "replaced", "resolved"))
        if not (has_issue and has_fix):
            errors.append("Section 8 AI Assistance Audit Log must describe a real issue and fix.")

    sha_match = re.search(r"\*\*Target Commit Hash:\*\*\s*(.+)", text)
    if sha_match:
        sha_val = sha_match.group(1).strip()
        if "[" in sha_val or "]" in sha_val:
            warnings.append(
                "Target Commit Hash is still a placeholder; fill after user-authorized commit."
            )
        elif (ROOT / ".git").exists():
            proc = subprocess.run(
                ["git", "cat-file", "-t", sha_val],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"Target Commit Hash '{sha_val}' not found in local git repository.")

    for warn in warnings:
        print(f"WARN: {warn}")
    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1

    print(f"OK: SUBMISSION.md valid ({len(words)} words <= 800, all 8 sections & headers present).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
