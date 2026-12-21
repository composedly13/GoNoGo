#!/usr/bin/env bash
# Build chip-tool on the Pi at the connectedhomeip commit Part 1's firmware uses (PR #11 E7).
#
#   bash scripts/rpi5/build_chip_tool.sh            # ~/gonogo/connectedhomeip -> ~/gonogo/bin/chip-tool
#
# Needs (once, with sudo, by the user): libssl-dev libdbus-1-dev libglib2.0-dev
# libavahi-client-dev libgirepository1.0-dev libcairo2-dev libreadline-dev
# Downloads the Pigweed build environment (CIPD) on first run. Nothing is installed
# system-wide; the binary is copied to ~/gonogo/bin. Re-running is safe.
set -eu

CHIP_COMMIT=9c2a63634e880b92e29b25a49543b70a4baf1572   # PR #11 E7 (esp-matter release/v1.5)
G=${GONOGO_HOME:-$HOME/gonogo}
SRC=$G/connectedhomeip
OUT=$SRC/out/chip-tool
JOBS=${JOBS:-3}   # 8 GB Pi with the LLM service resident: keep link memory in check

if [ ! -d "$SRC/.git" ]; then
    git clone --filter=blob:none --no-checkout https://github.com/project-chip/connectedhomeip.git "$SRC"
fi
cd "$SRC"
git checkout -q "$CHIP_COMMIT"
test "$(git rev-parse HEAD)" = "$CHIP_COMMIT"
python3 scripts/checkout_submodules.py --shallow --platform linux

# Pigweed environment (gn, python deps). "-p build" installs only the core build
# requirements: the default "all" also pulls the ESP-IDF and Zephyr sets, whose pins
# conflict on this Python (ResolutionImpossible, 2026-10-10). Re-running is cached.
set +u
. scripts/bootstrap.sh -p build
set -u

# Same as scripts/examples/gn_build_example.sh examples/chip-tool, release build, fewer jobs.
gn gen --check --fail-on-unused-args --root=examples/chip-tool "$OUT" --args='is_debug=false'
ninja -C "$OUT" -j "$JOBS" chip-tool

mkdir -p "$G/bin"
cp "$OUT/chip-tool" "$G/bin/chip-tool"
"$G/bin/chip-tool" 2>&1 | head -3 || true
echo "chip-tool $(git rev-parse --short HEAD) -> $G/bin/chip-tool"
