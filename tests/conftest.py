"""Human-readable CLI acceptance checklist and pytest-html description column."""

from __future__ import annotations

from typing import Any

import pytest

_ITEM_DESCRIPTIONS: dict[str, str] = {}


def _first_doc_line(obj: Any) -> str:
    doc = getattr(obj, "__doc__", None)
    if not doc:
        return ""
    for line in str(doc).splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return ""


def pytest_itemcollected(item: pytest.Item) -> None:
    """Capture each test's Chinese docstring for CLI summary and HTML report."""
    desc = _first_doc_line(getattr(item, "obj", None))
    _ITEM_DESCRIPTIONS[item.nodeid] = desc or item.name


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]) -> Any:
    """Attach human-readable description onto each test report object."""
    outcome = yield
    report = outcome.get_result()
    report.description = _ITEM_DESCRIPTIONS.get(item.nodeid, item.name)


def pytest_html_report_title(report: Any) -> None:
    report.title = "token-ledger 自动化验收报告"


def pytest_html_results_table_header(cells: list[str]) -> None:
    cells.insert(2, "<th>验收说明</th>")


def pytest_html_results_table_row(report: Any, cells: list[str]) -> None:
    desc = getattr(report, "description", "")
    cells.insert(2, f"<td>{desc}</td>")


def pytest_terminal_summary(
    terminalreporter: Any,
    exitstatus: int,
    config: pytest.Config,
) -> None:
    """Print a concise Chinese acceptance checklist at the end of pytest runs."""
    del exitstatus, config
    terminalreporter.write_sep("=", "人工验收清单（token-ledger）", bold=True)
    grouped: dict[str, list[tuple[str, str, float]]] = {}
    for status_key, mark in (("passed", "✓"), ("failed", "✗"), ("skipped", "-")):
        for rep in terminalreporter.stats.get(status_key, []):
            if getattr(rep, "when", "call") != "call" and status_key == "passed":
                continue
            file_part = rep.nodeid.split("::", 1)[0]
            desc = _ITEM_DESCRIPTIONS.get(rep.nodeid, rep.nodeid)
            grouped.setdefault(file_part, []).append((mark, desc, float(rep.duration)))

    for file_part, entries in grouped.items():
        terminalreporter.write_line(f"\n[{file_part}]", cyan=True, bold=True)
        for mark, desc, dur in entries:
            color_kw = {"green": True} if mark == "✓" else {"red": True} if mark == "✗" else {}
            terminalreporter.write_line(f"  {mark} {desc} ({dur * 1000:.1f}ms)", **color_kw)

    terminalreporter.write_line("\nHTML 报告已生成: reports/test-report.html", yellow=True)
