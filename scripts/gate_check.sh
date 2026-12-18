#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

CARD_ID="${CARD_ID:-}"
if [[ "${1:-}" == "--card" && -n "${2:-}" ]]; then
  CARD_ID="$2"
fi

run_step() {
  local label="$1"
  shift
  echo "==> ${label}"
  local tmp_out
  tmp_out="$(mktemp)"
  set +e
  "$@" 2>&1 | tee "$tmp_out"
  local rc="${PIPESTATUS[0]}"
  set -e
  if [[ "$rc" -ne 0 ]]; then
    if [[ -n "$CARD_ID" ]]; then
      local err_sig
      err_sig="$(printf '%s: %s' "$label" "$(tail -n 3 "$tmp_out" | tr '\n' ' ')")"
      set +e
      uv run python scripts/circuit_breaker.py record --card "$CARD_ID" --error "$err_sig"
      local cb_rc=$?
      set -e
      rm -f "$tmp_out"
      if [[ "$cb_rc" -eq 2 ]]; then
        exit 2
      fi
    else
      rm -f "$tmp_out"
    fi
    exit "$rc"
  fi
  rm -f "$tmp_out"
}

run_step "[1/6] ruff lint" uv run ruff check src tests scripts
run_step "[2/6] ruff format check" uv run ruff format --check src tests scripts
run_step "[3/6] mypy strict type check" uv run mypy
run_step "[4/6] 0-Token AST architecture guard" uv run python scripts/arch_lint.py
run_step "[5/6] guard existing tests against tampering" uv run python scripts/guard_tests.py
run_step "[6/6] pytest" uv run pytest

if [[ -n "$CARD_ID" ]]; then
  uv run python scripts/circuit_breaker.py reset --card "$CARD_ID"
fi

echo "ALL GATES PASSED."
