#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "=== [1/5] TypeScript typecheck & MV3 production build ==="
pnpm typecheck
pnpm build

echo "=== [2/5] Deterministic unit tests (policy, sanitizer, schema, guards) ==="
pnpm test:unit

echo "=== [3/5] Real Chromium 156 Unpacked MV3 zero-mock E2E suite ==="
export FIXTURE_PORT="${FIXTURE_PORT:-4179}"
export AUDIT_PROXY_PORT="${AUDIT_PROXY_PORT:-4180}"

xvfb-run -a python3 tests/e2e/run_e2e.py

echo "=== [4/5] Independent boundary & robustness probe suite (26 cases) ==="
xvfb-run -a python3 tests/adversarial_probe.py

echo "=== [5/5] Process-tree zero-leak verification (I4) ==="
sleep 0.5
LEAK_FOUND=0

if pgrep -af "tests/fixtures/server\.mjs" | grep -v pgrep >/dev/null 2>&1; then
  echo "LEAK DETECTED: tests/fixtures/server.mjs still running!" >&2
  pgrep -af "tests/fixtures/server\.mjs" >&2
  LEAK_FOUND=1
fi

if pgrep -af "sidepilot_(verify|adversarial)_" | grep -v pgrep >/dev/null 2>&1; then
  echo "LEAK DETECTED: E2E/probe Chromium profile process still running!" >&2
  pgrep -af "sidepilot_(verify|adversarial)_" >&2
  LEAK_FOUND=1
fi

if [ "$LEAK_FOUND" -ne 0 ]; then
  exit 1
fi

echo "=== verify.sh PASSED (0 failures, 26/26 boundary probes green, 0 leaked processes) ==="
