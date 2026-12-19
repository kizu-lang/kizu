#!/usr/bin/env sh
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

if [ "$#" -ge 1 ]; then
  kizu="$1"
else
  kizu="$root/target/seed/stage1/bin/kizu"
fi

case "$kizu" in
  /*) ;;
  *) kizu="$root/$kizu" ;;
esac

if [ ! -x "$kizu" ]; then
  echo "check-parallel-determinism: missing executable $kizu" >&2
  exit 1
fi

export KIZU_LIB_DIR="$root/lib/kizu"
scripts/gen-selfhost-version.sh

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

hash_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  else
    shasum -a 256 "$1" | awk '{ print $1 }'
  fi
}

check_build_target() {
  label="$1"
  target="$2"
  mode="$3"
  shift 3
  base_hash=""
  out="$tmp/out.bin"
  cache="$tmp/cache"
  for jobs in 1 2 8 default; do
    rm -rf "$cache" "$out"
    if [ "$jobs" = "default" ]; then
      env -u KIZU_JOBS KIZU_CACHE_DIR="$cache" "$kizu" build --target native "$@" -o "$out" "$target" >/dev/null
    else
      KIZU_JOBS="$jobs" KIZU_CACHE_DIR="$cache" "$kizu" build --target native "$@" -o "$out" "$target" >/dev/null
    fi
    h="$(hash_file "$out")"
    rm -rf "$cache" "$out"
    if [ -z "$base_hash" ]; then
      base_hash="$h"
    elif [ "$h" != "$base_hash" ]; then
      echo "check-parallel-determinism: MISMATCH for $label ($mode): KIZU_JOBS=1 ($base_hash) != KIZU_JOBS=$jobs ($h)" >&2
      exit 1
    fi
  done
  printf 'ok  build  %-10s %-10s %s\n' "$label" "$mode" "$base_hash"
}

check_ir_opt() {
  label="$1"
  target="$2"
  base_hash=""
  out="$tmp/out.ir"
  cache="$tmp/cache"
  for jobs in 1 2 8 default; do
    rm -rf "$cache" "$out"
    if [ "$jobs" = "default" ]; then
      env -u KIZU_JOBS KIZU_CACHE_DIR="$cache" "$kizu" ir --opt "$target" >"$out"
    else
      KIZU_JOBS="$jobs" KIZU_CACHE_DIR="$cache" "$kizu" ir --opt "$target" >"$out"
    fi
    h="$(hash_file "$out")"
    rm -rf "$cache" "$out"
    if [ -z "$base_hash" ]; then
      base_hash="$h"
    elif [ "$h" != "$base_hash" ]; then
      echo "check-parallel-determinism: MISMATCH for $label (ir --opt): KIZU_JOBS=1 ($base_hash) != KIZU_JOBS=$jobs ($h)" >&2
      exit 1
    fi
  done
  printf 'ok  ir     %-10s %-10s %s\n' "$label" "ir-opt" "$base_hash"
}

check_build_target "hello" "examples/hello.kizu" "debug"
check_build_target "hello" "examples/hello.kizu" "debug-g" -g
check_build_target "hello" "examples/hello.kizu" "opt" --opt
check_build_target "hello" "examples/hello.kizu" "opt-size" --opt=size
check_ir_opt "hello" "examples/hello.kizu"

check_build_target "harness" "compiler/tests/harness" "debug"
check_build_target "harness" "compiler/tests/harness" "debug-g" -g
check_build_target "harness" "compiler/tests/harness" "opt" --opt
check_build_target "harness" "compiler/tests/harness" "opt-size" --opt=size
check_ir_opt "harness" "compiler/tests/harness"

echo "parallel determinism: ok"
