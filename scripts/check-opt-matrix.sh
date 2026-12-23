#!/usr/bin/env sh
set -eu
exec python3 "$(dirname "$0")/check-opt-matrix.py" "$@"
