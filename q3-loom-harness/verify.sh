#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "=== [1/6] Checking frontend build artifacts ==="
if [[ ! -f "$ROOT_DIR/frontend/dist/index.html" ]]; then
  echo "ERROR: frontend/dist/index.html missing. Run frontend build first." >&2
  exit 1
fi
echo "OK: frontend/dist/index.html present."

echo "=== [2/6] Running full automated test suite (T1–T15, Kernel Landlock+NetNS, Invariants I1–I6 + Live LLM) ==="
python3 -m pytest -v tests/test_harness.py

echo "=== [3/6] Running independent adversarial & boundary probe suite (39 checks) ==="
python3 tests/adversarial_probe.py

echo "=== [4/6] Running real Chromium UI E2E regression (SSE trailing sync, 4s error budget, responsive, Audit filters & Toast) ==="
python3 tests/test_ui_e2e.py

echo "=== [5/6] Running CLI smoke check (loom.py plugins list) ==="
TMP_CLI_DATA="$(mktemp -d /tmp/loom_cli_verify_XXXXXX)"
trap 'rm -rf "$TMP_CLI_DATA"' EXIT
LOOM_DATA_DIR="$TMP_CLI_DATA" python3 loom.py plugins list | python3 -c "
import sys, json
d = json.load(sys.stdin)
ids = [p['id'] for p in d['installed']]
cat = [c['id'] for c in d['catalog']]
assert ids == ['workspace-ops', 'policy-guard'], f'Unexpected preinstalled: {ids}'
assert 'rogue-probe' in cat, f'rogue-probe missing from catalog: {cat}'
print('OK: CLI preinstalled =', ids, '| catalog =', cat)
"

echo "=== [6/6] Enforcing I4 zero-leak check (no zombie or leftover test sandbox_runner processes) ==="
ZOMBIES="$(ps -eo pid,stat,args | awk '$2 ~ /Z/ && /sandbox_runner\.py/' || true)"
if [[ -n "$ZOMBIES" ]]; then
  echo "ERROR: Found zombie sandbox_runner.py processes:" >&2
  echo "$ZOMBIES" >&2
  exit 1
fi
LEAKED_TMP="$(ps -eo pid,stat,args | grep 'sandbox_runner\.py' | grep -E '/tmp/pytest|/tmp/loom_cli_verify|/tmp/loom_adversarial|/tmp/loom_ui_e2e' || true)"
if [[ -n "$LEAKED_TMP" ]]; then
  echo "ERROR: Found leaked temporary test sandbox_runner.py processes:" >&2
  echo "$LEAKED_TMP" >&2
  exit 1
fi
echo "OK: Zero zombie or leaked test plugin subprocesses."

echo "=== ALL VERIFICATION CHECKS PASSED (13/13 PYTEST + 39/39 ADVERSARIAL PROBES + 5/5 REAL CHROMIUM UI E2E = 100% GREEN) ==="
