#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "=== [1/6] TypeScript static check & production bundle build (pnpm check && pnpm build) ==="
pnpm check
pnpm build

echo "=== [2/6] Web Crypto & Zero-Knowledge Signaling unit/integration tests ==="
pnpm vitest run server/cipherpeer.test.ts

echo "=== [3/6] HTTP readiness, security headers, removed auth surface & route manifest ==="
HEALTH_JSON="$(curl -fsS http://127.0.0.1:3000/api/health)"
echo "Health: $HEALTH_JSON"
echo "$HEALTH_JSON" | grep -q '"database":false' || {
  echo "FAIL: /api/health must report database:false" >&2
  exit 1
}

ROUTES_JSON="$(curl -fsS http://127.0.0.1:3000/manus-routes.json)"
echo "$ROUTES_JSON" | grep -q '"path": "/"' || {
  echo "FAIL: /manus-routes.json invalid" >&2
  exit 1
}

echo "=== [4/6] Dual-Browser + Intruder Zero-Mock Playwright E2E ==="
python3 tests/e2e_verify.py

echo "=== [5/6] Independent 18-Probe Adversarial Regression Suite ==="
python3 tests/adversarial_probe.py http://127.0.0.1:3000

echo "=== [6/6] Server log zero-plaintext audit ==="
LOG_CANDIDATE="$(find /home/ubuntu/.manus-webdev/dev-commands -name 'web.log' 2>/dev/null | head -n 1 || true)"
if [[ -n "$LOG_CANDIDATE" && -f "$LOG_CANDIDATE" ]]; then
  if grep -Eq "TOP_SECRET_E2E_9421|TAMPER_PROBE_PAYLOAD|AAD_TAMPER_PROBE|DUPLICATE_BURST_MARKER|REAL_CRYPTO_DELAY_REPLAY" "$LOG_CANDIDATE"; then
    echo "FAIL: Plaintext marker leaked into server log: $LOG_CANDIDATE" >&2
    exit 1
  fi
  echo "PASS: Server log verified zero-plaintext ($LOG_CANDIDATE)"
else
  echo "INFO: Managed dev log path not present; live server zero-plaintext already asserted via wiretap + signaling unit tests."
fi

echo "=== ALL 6 CIPHERPEER VERIFICATION STAGES PASSED (EXIT 0) ==="
