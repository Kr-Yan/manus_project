#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

SPAWNED_PGIDS=()

cleanup() {
  local exit_code=$?
  for pgid in "${SPAWNED_PGIDS[@]:-}"; do
    if [[ -n "$pgid" ]] && kill -0 "-$pgid" 2>/dev/null; then
      kill -TERM "-$pgid" 2>/dev/null || true
      sleep 0.3
      kill -KILL "-$pgid" 2>/dev/null || true
    fi
  done
  exit "$exit_code"
}
trap cleanup EXIT INT TERM

start_isolated_server() {
  local port="$1"
  shift
  # Start server in its own session / process group for exact process-tree teardown (I4)
  setsid env PORT="$port" "$@" node dist/server/index.mjs >/tmp/neon_puck_test_"$port".log 2>&1 &
  local pid=$!

  for _ in $(seq 1 40); do
    if curl -sf "http://127.0.0.1:${port}/health" >/dev/null 2>&1; then
      echo "$pid"
      return 0
    fi
    sleep 0.1
  done
  echo "Server on port ${port} failed to start" >&2
  cat /tmp/neon_puck_test_"$port".log >&2 || true
  return 1
}

stop_isolated_server() {
  local pid="$1"
  if kill -0 "-$pid" 2>/dev/null; then
    kill -TERM "-$pid" 2>/dev/null || true
    for _ in $(seq 1 30); do
      if ! kill -0 "-$pid" 2>/dev/null; then
        break
      fi
      sleep 0.1
    done
    if kill -0 "-$pid" 2>/dev/null; then
      echo "LEAK_ERROR: process group $pid did not terminate gracefully on SIGTERM" >&2
      kill -KILL "-$pid" 2>/dev/null || true
      return 1
    fi
  fi
}

echo "=== [1/7] TypeScript Typecheck & Production Build ==="
pnpm run typecheck
pnpm run build

echo "=== [2/7] Build & Run Physics / Security / Protocol Unit Tests ==="
node -e "
import('esbuild').then(async e => {
  await Promise.all([
    e.build({ entryPoints: ['shared/constants.ts'], bundle: true, platform: 'node', format: 'esm', outfile: 'dist/tests/constants.mjs' }),
    e.build({ entryPoints: ['shared/protocol.ts'], bundle: true, platform: 'node', format: 'esm', outfile: 'dist/tests/protocol.mjs' }),
    e.build({ entryPoints: ['server/physics.ts'], bundle: true, platform: 'node', format: 'esm', outfile: 'dist/tests/physics.mjs' }),
    e.build({ entryPoints: ['server/security.ts'], bundle: true, platform: 'node', format: 'esm', outfile: 'dist/tests/security.mjs' }),
  ]);
});
"
node --test tests/server.test.mjs

echo "=== [3/7] Run Boundary, Security & Malformed Frame Probes ==="
PROBE_PID=$(start_isolated_server 3101)
SPAWNED_PGIDS+=("$PROBE_PID")
PROBE_PORT=3101 node tests/boundary_probe.mjs
stop_isolated_server "$PROBE_PID"

echo "=== [4/7] Run High-Frequency Concurrency Stress Suite (S1–S6) ==="
STRESS_PID=$(start_isolated_server 3102 MATCH_WIN_SCORE=1 TEST_DISCONNECT_GRACE_MS=350 TEST_ROOM_IDLE_TTL_MS=1000 TEST_HEARTBEAT_MS=250)
SPAWNED_PGIDS+=("$STRESS_PID")
STRESS_PORT=3102 node tests/concurrency_stress.mjs
stop_isolated_server "$STRESS_PID"

echo "=== [5/7] Run Multi-Browser Real Playwright E2E (P1 + P2 + Spectator + Reconnect + Mobile 320px/390px) ==="
E2E_PID=$(start_isolated_server 3103 MATCH_WIN_SCORE=2 TEST_DISCONNECT_GRACE_MS=1500)
SPAWNED_PGIDS+=("$E2E_PID")
E2E_PORT=3103 python3 tests/e2e_multiplayer.py
stop_isolated_server "$E2E_PID"

echo "=== [6/7] Run Independent Adversarial & State-Machine Probe Suite (14 cases) ==="
ADV_PID=$(start_isolated_server 3104 TEST_DISCONNECT_GRACE_MS=700 TEST_ROOM_IDLE_TTL_MS=3000)
SPAWNED_PGIDS+=("$ADV_PID")
ADV_PORT=3104 ADV_GRACE_MS=700 node tests/adversarial_probe.mjs
stop_isolated_server "$ADV_PID"

echo "=== [7/7] Process Tree Zero-Leak Verification (I4) ==="
for pgid in "${SPAWNED_PGIDS[@]}"; do
  if kill -0 "-$pgid" 2>/dev/null; then
    echo "LEAK_ERROR: process group $pgid still running!" >&2
    exit 1
  fi
done
echo "ALL_CHECKS_PASSED: 0 leaks, 100% green!"
