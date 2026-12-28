#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "============================================================"
echo " VoxType Reproducible Zero-Mock Verification (verify.sh)"
echo "============================================================"

# Step 0: Pre-flight check for required Linux X11 desktop & audio binaries
REQUIRED_BINS=(python3 Xvfb openbox xdotool xclip xprop pulseaudio pactl parec paplay chromium xterm manus-speech-to-text)
MISSING_BINS=()
for bin in "${REQUIRED_BINS[@]}"; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    MISSING_BINS+=("$bin")
  fi
done
if [ "${#MISSING_BINS[@]}" -ne 0 ]; then
  echo "[FAIL] Missing required runtime binaries: ${MISSING_BINS[*]}" >&2
  echo "Hint: install Xvfb/openbox/xdotool/xclip/x11-utils/pulseaudio/chromium/xterm and ensure manus-speech-to-text is in PATH." >&2
  exit 1
fi

# Check stale /dev/shm directories prior to run
STALE_BEFORE=$(find /dev/shm -maxdepth 1 -name 'voxtype_s*' 2>/dev/null | wc -l || true)
if [ "$STALE_BEFORE" -gt 0 ]; then
  echo "[WARN] Found $STALE_BEFORE stale /dev/shm/voxtype_s* entries prior to run"
fi

echo "[Step 1] Running deterministic safety & recovery branch unit tests (tests/test_unit_branches.py)..."
PYTHONPATH="$ROOT_DIR/src" python3 "$ROOT_DIR/tests/test_unit_branches.py"

echo "[Step 2] Running H1-H3 + E1-E7 full real-desktop & security suite..."
PYTHONPATH="$ROOT_DIR/src" python3 "$ROOT_DIR/tests/test_full_suite.py"

if [ -f "$ROOT_DIR/tests/adversarial_probe.py" ]; then
  echo "[Step 3] Running Gate-3 independent boundary probe (tests/adversarial_probe.py)..."
  PYTHONPATH="$ROOT_DIR/src" python3 "$ROOT_DIR/tests/adversarial_probe.py"
fi

echo "[Step 4] Running standalone wheel distribution & real-Chromium keyboard a11y suite (tests/test_packaging_and_a11y.py)..."
python3 "$ROOT_DIR/tests/test_packaging_and_a11y.py"

echo "[Step 5] Running zero-mock multi-MIME clipboard & AT-SPI2 password control suite (tests/test_hardcore_breakthroughs.py)..."
PYTHONPATH="$ROOT_DIR/src" python3 "$ROOT_DIR/tests/test_hardcore_breakthroughs.py"

echo "[Step 6] Auditing /dev/shm privacy zero-residue..."
LEFTOVER_SHM=$(find /dev/shm -maxdepth 1 -name 'voxtype_s*' 2>/dev/null | wc -l || true)
if [ "$LEFTOVER_SHM" -ne 0 ]; then
  echo "[FAIL] Privacy leak: $LEFTOVER_SHM leftover files in /dev/shm" >&2
  exit 1
fi

echo "============================================================"
echo " ALL VERIFICATION GATES PASSED (EXIT 0)"
echo "============================================================"
