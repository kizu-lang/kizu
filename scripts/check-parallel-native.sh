#!/usr/bin/env sh
set -eu

kizu="$1"
rounds="${2:-1}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export TMPDIR="$work/tmp" TMP="$work/tmp" TEMP="$work/tmp"
export KIZU_CACHE_DIR="$work/cache"
mkdir -p "$TMPDIR"

misses=0
failures=0
round=1
while [ "$round" -le "$rounds" ]; do
  i=1
  while [ "$i" -le 16 ]; do
    job="$work/$round-$i"
    mkdir "$job"
    printf 'fn main() -> void { print("%s"); return; }\n' "$round-$i" > "$job/main.kizu"
    i=$((i + 1))
  done
  i=1
  while [ "$i" -le 16 ]; do
    job="$work/$round-$i"
    (
      status=0
      "$kizu" build --target native --backend direct -o "$job/program" "$job/main.kizu" > "$job/build.log" 2>&1 || status=$?
      printf '%s\n' "$status" > "$job/status"
    ) &
    i=$((i + 1))
  done
  wait
  i=1
  while [ "$i" -le 16 ]; do
    job="$work/$round-$i"
    if [ "$(cat "$job/status")" != 0 ]; then
      printf '%s: build failed\n' "$round-$i" >&2
      cat "$job/build.log" >&2
      failures=$((failures + 1))
    elif [ ! -f "$job/program" ]; then
      printf '%s: successful build left no executable\n' "$round-$i" >&2
      misses=$((misses + 1))
    elif ! output="$("$job/program")" || [ "$output" != "$round-$i" ]; then
      printf '%s: executable failed or printed the wrong output\n' "$round-$i" >&2
      failures=$((failures + 1))
    fi
    i=$((i + 1))
  done
  round=$((round + 1))
done

printf 'parallel native builds: %s / %s missing executables, %s other failures\n' "$misses" "$((16 * rounds))" "$failures"
[ "$misses" -eq 0 ] && [ "$failures" -eq 0 ]
