#!/usr/bin/env sh
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

if [ "$#" -ge 1 ]; then
  kizu="$1"
else
  "$root/scripts/bootstrap.sh" --stage1-only --opt >&2
  kizu="$root/target/seed/stage1/bin/kizu"
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

export KIZU_LIB_DIR="$root/lib/kizu"
scripts/gen-selfhost-version.sh

os="$(uname -s)"

measure() {
  name="$1"
  shift
  cache_dir="$tmp/cache-$(printf '%s' "$name" | tr ' ' '_')"
  rm -rf "$cache_dir"
  log="$tmp/time.txt"
  if [ "$os" = "Darwin" ]; then
    if KIZU_CACHE_DIR="$cache_dir" /usr/bin/time -l "$@" >/dev/null 2>"$log"; then
      real="$(awk '/ real / { print $1; exit }' "$log")"
      rss_bytes="$(awk '/maximum resident set size/ { print $1; exit }' "$log")"
      rss_kb=$((rss_bytes / 1024))
      rss_mb="$(awk -v b="$rss_bytes" 'BEGIN { printf "%.1f", b / (1024 * 1024) }')"
      printf '%s\t%ss\t%s MB\t%s KB\n' "$name" "$real" "$rss_mb" "$rss_kb"
    else
      cat "$log" >&2
      return 1
    fi
  else
    if KIZU_CACHE_DIR="$cache_dir" /usr/bin/time -v "$@" >/dev/null 2>"$log"; then
      real="$(awk -F': ' '/Elapsed \(wall clock\) time/ { print $2; exit }' "$log")"
      rss_kb="$(awk -F': ' '/Maximum resident set size/ { print $2; exit }' "$log")"
      rss_mb="$(awk -v k="$rss_kb" 'BEGIN { printf "%.1f", k / 1024 }')"
      printf '%s\t%s\t%s MB\t%s KB\n' "$name" "$real" "$rss_mb" "$rss_kb"
    else
      cat "$log" >&2
      return 1
    fi
  fi
  rm -rf "$cache_dir"
}

measure "check compiler" "$kizu" check compiler
measure "cold debug" "$kizu" build --target native -o "$tmp/kizu-debug" compiler
measure "cold debug -g" "$kizu" build --target native -g -o "$tmp/kizu-debug-g" compiler
measure "cold --opt" "$kizu" build --target native --opt -o "$tmp/kizu-opt" compiler
