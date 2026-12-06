import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
ISIN_RE = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b")


def _is_numeric_literal(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        return _is_numeric_literal(node.operand)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Decimal":
        return True
    return False


def scan_file(path: Path) -> list[str]:
    errors: list[str] = []
    text = path.read_text(encoding="utf-8")
    for match in ISIN_RE.finditer(text):
        errors.append(f"{path.relative_to(ROOT)}: suspected ISIN constant '{match.group(0)}'")

    tree = ast.parse(text, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and len(node.keys) >= 8:
            if all(v is not None and _is_numeric_literal(v) for v in node.values):
                rel = path.relative_to(ROOT)
                errors.append(
                    f"{rel}:{node.lineno}: large numeric lookup dict ({len(node.keys)} entries)"
                )
        elif isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 12:
            if all(_is_numeric_literal(el) for el in node.elts):
                rel = path.relative_to(ROOT)
                errors.append(
                    f"{rel}:{node.lineno}: large numeric lookup sequence ({len(node.elts)} entries)"
                )
    return errors


def main() -> int:
    errors: list[str] = []
    for py_file in sorted(SRC_DIR.rglob("*.py")):
        errors.extend(scan_file(py_file))

    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1
    print("OK: No hardcoded lookup tables or ISIN constants found in src/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
