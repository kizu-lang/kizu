#!/usr/bin/env sh
set -eu
if ! command -v z3 > /dev/null && command -v nix > /dev/null; then
    z3_store=$(nix build --no-link --print-out-paths nixpkgs#z3 | head -n 1)
    PATH="$z3_store/bin:$PATH"
    export PATH
fi
exec python3 "$(dirname "$0")/tv-ssa.py" "$@"
