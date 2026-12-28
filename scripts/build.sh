#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
BLOOD="${BLOOD:-$HOME/.blood/toolchains/v0.0.26/blood}"
[[ -x "$BLOOD" ]] || { echo "Blood 0.0.26 is not at $BLOOD. Name it with BLOOD=..." >&2; exit 1; }
mkdir -p build
"$BLOOD" build cli -o build/hands
