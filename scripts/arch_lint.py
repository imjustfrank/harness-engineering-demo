"""0-Token AST architecture guardrails for token-ledger.

Codifies high-frequency architectural rules into deterministic static checks so
they no longer waste prompt tokens:
  - ARCH-01: cli/ and core/ must never import sqlite3 directly (storage/ only).
  - ARCH-02: core/pricing.py must never call float() or use float literals for money arithmetic.
  - ARCH-03: tests/test_*.py test functions must include a Chinese docstring for acceptance reports.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
FLOAT_LITERAL_EXEMPT_FUNCS = frozenset({"calculate_cache_hit_rate"})


def check_no_sqlite_import(source: str, filename: str) -> list[str]:
    """Return violations if source imports sqlite3."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlite3" or alias.name.startswith("sqlite3."):
                    violations.append(
                        f"[ARCH-01] {filename}:{node.lineno} 禁止跨层直接 import sqlite3"
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "sqlite3" or node.module.startswith("sqlite3."):
                violations.append(
                    f"[ARCH-01] {filename}:{node.lineno} 禁止跨层直接 from sqlite3 import"
                )
    return violations


def check_no_float_call(source: str, filename: str) -> list[str]:
    """Return violations if source calls float() or uses float literals in money functions."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    def _visit(node: ast.AST, func_name: str | None) -> None:
        current_func = node.name if isinstance(node, ast.FunctionDef) else func_name
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "float":
                violations.append(
                    f"[ARCH-02] {filename}:{node.lineno} 计费模块禁止调用 float() 运算金额"
                )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, float)
            and current_func not in FLOAT_LITERAL_EXEMPT_FUNCS
        ):
            violations.append(
                f"[ARCH-02] {filename}:{node.lineno} 计费模块禁止使用浮点字面量 {node.value!r}"
            )
        for child in ast.iter_child_nodes(node):
            _visit(child, current_func)

    _visit(tree, None)
    return violations


def check_test_chinese_docstrings(source: str, filename: str) -> list[str]:
    """Return violations if any test_* function lacks a Chinese docstring."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            doc = ast.get_docstring(node) or ""
            if not doc.strip() or not CJK_RE.search(doc):
                violations.append(
                    f"[ARCH-03] {filename}:{node.lineno} "
                    f"测试函数 {node.name} 必须包含一行中文 docstring"
                )
    return violations


def audit_project(project_dir: Path) -> list[str]:
    """Run all AST architectural checks across src/token_ledger and tests/."""
    src_root = project_dir / "src" / "token_ledger"
    violations: list[str] = []

    for subdir in ("cli", "core"):
        target_dir = src_root / subdir
        if not target_dir.exists():
            continue
        for py_file in sorted(target_dir.rglob("*.py")):
            rel = str(py_file.relative_to(project_dir))
            violations.extend(check_no_sqlite_import(py_file.read_text(encoding="utf-8"), rel))

    pricing_file = src_root / "core" / "pricing.py"
    if pricing_file.exists():
        rel = str(pricing_file.relative_to(project_dir))
        violations.extend(check_no_float_call(pricing_file.read_text(encoding="utf-8"), rel))

    tests_dir = project_dir / "tests"
    if tests_dir.exists():
        for test_file in sorted(tests_dir.glob("test_*.py")):
            rel = str(test_file.relative_to(project_dir))
            violations.extend(
                check_test_chinese_docstrings(test_file.read_text(encoding="utf-8"), rel)
            )

    return violations


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        v1 = check_no_sqlite_import("import sqlite3\n", "src/token_ledger/cli/bad.py")
        v2 = check_no_float_call("x = float(100)\ny = 7.25\n", "src/token_ledger/core/pricing.py")
        v3 = check_test_chinese_docstrings("def test_x():\n    pass\n", "tests/test_bad.py")
        if len(v1) == 1 and len(v2) == 2 and len(v3) == 1:
            print("[arch_lint] self-test OK: 成功拦截 ARCH-01 / ARCH-02 / ARCH-03。")
            return 0
        print(f"[arch_lint] self-test FAILED: {v1 + v2 + v3}", file=sys.stderr)
        return 1

    project_dir = Path(__file__).resolve().parent.parent
    violations = audit_project(project_dir)
    if violations:
        print("[ARCH-BLOCKED] 发现架构红线违规：", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print("[arch_lint] OK: 0-Token AST 架构守卫检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
