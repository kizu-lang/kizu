#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
eval "$("$root/scripts/ensure-koto.sh" "${KIZU:-$root/target/seed/stage1/bin/kizu}")"
exec "$KOTO" suite "$root/spec/suite.txt" "$@"
