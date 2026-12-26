#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
koto_env=$("$root/scripts/ensure-koto.sh" "${KIZU:-$root/target/seed/stage1/bin/kizu}")
eval "$koto_env"
exec "$KOTO" suite "$root/spec/suite.txt" "$@"
