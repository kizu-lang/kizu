#!/usr/bin/env sh
set -eu
root="$(cd "$(dirname "$0")/.." && pwd)"
export KIZU_LIB_DIR="$root/lib/kizu"
if ! command -v z3 > /dev/null && command -v nix > /dev/null; then
    z3_store=$(nix build --no-link --print-out-paths nixpkgs#z3 | head -n 1)
    PATH="$z3_store/bin:$PATH"
    export PATH
fi
PYTHONPATH="$root/scripts${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m tv_direct "$@"
