#!/usr/bin/env sh
# Builds the compiler from the pinned seed release and runs the gate on it:
# the only path that builds compiler/.
#
#   scripts/bootstrap.sh [--check-only | --stage1-only [--opt] | --stage2-opt-only]
#
# The full form, which CI runs on every platform:
#   1. the seed checks and tests compiler/, which keeps compiler/ inside what
#      the seed can build;
#   2. the seed builds stage1, and stage1 checks and tests compiler/, builds
#      the test harness, and checks the sources the tree derives from it
#      (scripts/check-sources.sh);
#   3. stage1 runs the test harness (compiler/tests/harness): its own tests,
#      and the behavior suite, the conformance cases that cross the CLI
#      boundary (examples/, tests/behavior), and the Unicode conformance
#      files on native and wasm32-browser (scripts/check-unicode.sh);
#   4. stage1 builds stage2, and the harness requires stage2 to rebuild
#      itself byte for byte. Stage2 is the one asked: stage1 was compiled by
#      the seed, and only a compiler the current source compiled is expected
#      to reproduce itself. Check direct --opt and direct without optimization.
#      Both builds also run compiler tests and behavior.
#
# Step 1's test and steps 2-4 use nothing of each other, and once stage1 is
# built, passes `check compiler`, and builds the harness, `stage1 test compiler`,
# the harness/source gates, and stage2 bootstrap use nothing of each other.
# The full form therefore runs four lanes side by side:
#   - seed-test:        `seed test compiler` (started immediately)
#   - stage1-test:      `stage1 test compiler` (started once stage1 setup ends)
#   - stage1-gates:     check-sources, harness tests/behavior/rebuild/lsp/lint, unicode
#   - stage1-bootstrap: stage2 build & fixed-point bootstrap check
# Each lane writes its own log, shown once all are done, and the run fails if
# any lane does. Every lane gets a TMPDIR of its own. The stage1 lanes share
# KIZU_CACHE_DIR (stage1 stamps scratch/temp files with its PID and renames
# metadata atomically); seed-test gets its own cache directory so the pinned
# seed release never races with stage1.
#
# --check-only runs the seed and stage1 compiler/ checks, lint, and the parallel
# native build smoke test. --stage1-only builds stage1 and nothing else (pass
# --opt for an optimized direct build). --stage2-opt-only builds an optimized
# stage1 from the seed, then builds target/seed/stage2-opt/bin/kizu with stage1
# using --opt. Either way stage1 is left at target/seed/stage1/bin/kizu.
#
# The seed reads the std it was released with (lib/kizu in its archive), so
# KIZU_LIB_DIR is cleared for it. Stage1 and stage2 are the current compiler
# and read the current tree's lib/kizu.
set -eu

mode=full
stage1_opt="${KIZU_STAGE1_OPT:-}"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --check-only)
      if [ "$mode" != full ]; then echo "usage: $0 [--check-only | --stage1-only [--opt] | --stage2-opt-only]" >&2; exit 2; fi
      mode=check
      ;;
    --stage1-only)
      if [ "$mode" != full ]; then echo "usage: $0 [--check-only | --stage1-only [--opt] | --stage2-opt-only]" >&2; exit 2; fi
      mode=stage1
      ;;
    --stage2-opt-only)
      if [ "$mode" != full ]; then echo "usage: $0 [--check-only | --stage1-only [--opt] | --stage2-opt-only]" >&2; exit 2; fi
      mode=stage2-opt
      stage1_opt=1
      ;;
    --opt)
      stage1_opt=1
      ;;
    *)
      echo "usage: $0 [--check-only | --stage1-only [--opt] | --stage2-opt-only]" >&2
      exit 2
      ;;
  esac
  shift
done

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

seed="$(scripts/fetch-seed.sh)"
echo "seed: $(KIZU_LIB_DIR='' "$seed" version)"

# The version module compiler/ imports is generated, not checked in.
scripts/gen-selfhost-version.sh

if [ "$mode" != stage1 ] && [ "$mode" != stage2-opt ]; then KIZU_LIB_DIR='' "$seed" check compiler; fi

stage1="$root/target/seed/stage1/bin/kizu"
stage2_opt="$root/target/seed/stage2-opt/bin/kizu"
harness="$root/target/seed/harness/bin/harness"

build_stage1() {
  mkdir -p "$(dirname "$stage1")"
  set -- --target native
  if [ "$stage1_opt" = 1 ]; then
    set -- "$@" --opt
  fi
  KIZU_LIB_DIR='' "$seed" build "$@" -o "$stage1" compiler

  export KIZU_LIB_DIR="$root/lib/kizu"
  echo "stage1: $("$stage1" version)"
}

prepare_stage2() {
  mkdir -p "$1/compiler"
  cp compiler/kizu.toml "$1/compiler/"
  cp -R compiler/src compiler/runtime "$1/compiler/"
  "$stage1" cache embed-gen --lib-dir "$KIZU_LIB_DIR" --out "$1/compiler/src/internal/embedded"
}

if [ "$mode" != full ]; then
  build_stage1
  if [ "$mode" = stage1 ]; then exit 0; fi
  if [ "$mode" = stage2-opt ]; then
    mkdir -p "$(dirname "$stage2_opt")"
    staged="$(mktemp -d "${TMPDIR:-/tmp}/kizu-stage2.XXXXXX")"
    trap 'rm -rf "$staged"' EXIT
    prepare_stage2 "$staged"
    (cd "$staged" && "$stage1" build --target native --opt -o "$stage2_opt" compiler)
    echo "stage2-opt: $("$stage2_opt" version)"
    exit 0
  fi
  "$stage1" check compiler
  scripts/check-lint.sh "$stage1"
  scripts/check-parallel-native.sh "$stage1"
  exit 0
fi

detect_ncpu() {
  n=''
  if command -v nproc >/dev/null 2>&1; then
    n="$(nproc 2>/dev/null || true)"
  elif command -v getconf >/dev/null 2>&1; then
    n="$(getconf _NPROCESSORS_ONLN 2>/dev/null || true)"
  elif command -v sysctl >/dev/null 2>&1; then
    n="$(sysctl -n hw.ncpu 2>/dev/null || true)"
  fi
  case "$n" in
    '' | *[!0-9]* | 0) n=4 ;;
  esac
  echo "$n"
}

clamp_int() {
  val="$1"
  lo="$2"
  hi="$3"
  if [ "$val" -lt "$lo" ]; then
    echo "$lo"
  elif [ "$val" -gt "$hi" ]; then
    echo "$hi"
  else
    echo "$val"
  fi
}

ncpu="$(detect_ncpu)"
lane_jobs="$(clamp_int $((ncpu / 4)) 1 2)"
test_jobs="$lane_jobs"
if [ "$ncpu" -ge 2 ] && [ "$test_jobs" -lt 2 ]; then
  test_jobs=2
fi
bootstrap_jobs="$(clamp_int $((ncpu / 4)) "$test_jobs" 4)"
setup_jobs="$(clamp_int $((ncpu - lane_jobs)) 1 6)"

seed_test_lane() {
  export KIZU_JOBS="${KIZU_JOBS:-$lane_jobs}"
  export KIZU_CACHE_DIR="$seed_test_cache"
  export TMPDIR="$lanes/seed-test.tmp"
  mkdir -p "$KIZU_CACHE_DIR" "$TMPDIR"
  KIZU_LIB_DIR='' "$seed" test compiler
}

stage1_test_lane() {
  export KIZU_JOBS="${KIZU_JOBS:-$test_jobs}"
  export KIZU_LIB_DIR="$root/lib/kizu"
  export TMPDIR="$lanes/stage1-test.tmp"
  mkdir -p "$TMPDIR"
  "$stage1" test compiler
  "$stage1" test lib/kizu/std
}

stage1_gates_lane() {
  export KIZU_JOBS="${KIZU_JOBS:-$lane_jobs}"
  export KIZU_FMT_JOBS="${KIZU_FMT_JOBS:-$lane_jobs}"
  export KIZU_LIB_DIR="$root/lib/kizu"
  export TMPDIR="$lanes/stage1-gates.tmp"
  mkdir -p "$TMPDIR"

  scripts/check-sources.sh "$stage1"

  scripts/check-parallel-native.sh "$stage1"
  "$stage1" test compiler/tests/harness
  "$harness" behavior "$stage1"
  "$harness" rebuild "$stage1"
  python3 compiler/tests/check_cli.py "$stage1"
  python3 compiler/tests/check_optimization_facts.py "$stage1"
  python3 compiler/tests/check_local_packages.py "$stage1"
  python3 compiler/tests/check_competitive_examples.py "$stage1"
  python3 compiler/tests/check_direct_abi.py "$stage1"
  python3 compiler/tests/check_loop_helper_wrapper.py "$stage1"
  "${KIZU_TEST_PYTHON:-python3}" compiler/tests/check_remote_packages.py "$stage1"
  "$harness" lsp "$stage1"
  "$harness" lint "$stage1"
  scripts/check-unicode.sh "$stage1"
  node scripts/check-wasm-construction.mjs "$stage1"
  node scripts/check-wasm-compiler.mjs "$stage1"
  node --test tests/browser/random.test.mjs
}

stage1_bootstrap_lane() {
  export KIZU_JOBS="${KIZU_JOBS:-$bootstrap_jobs}"
  export KIZU_LIB_DIR="$root/lib/kizu"
  export TMPDIR="$lanes/stage1-bootstrap.tmp"
  mkdir -p "$TMPDIR"
  staged="$TMPDIR/selfhost"
  prepare_stage2 "$staged"
  check_direct_bootstrap opt --opt
  check_direct_bootstrap debug -g
}

check_direct_bootstrap() {
  variant="$1"
  shift
  direct_stage2="$root/target/seed/stage2-direct-$variant/bin/kizu"
  mkdir -p "$(dirname "$direct_stage2")"
  echo "direct $variant: stage2 build from stage1"
  (cd "$staged" && "$stage1" build --target native "$@" -o "$direct_stage2" compiler)
  echo "direct $variant: stage3 build from stage2"
  trace="$TMPDIR/embedded-$variant.trace"
  (cd "$staged" && KIZU_EMBED_TRACE_FILE="$trace" "$harness" bootstrap "$direct_stage2" "$@")
  if [ "$variant" = opt ]; then
    grep -Eq '^KZIRPK01 stitched=[1-9][0-9]* .*std::' "$trace"
    grep -qx 'KZRT0001 speed' "$trace"
  else
    test ! -e "$trace"
  fi
  "$direct_stage2" test compiler
  "$direct_stage2" test lib/kizu/std
  "$harness" behavior "$direct_stage2"
  if [ "$variant" = opt ]; then
    python3 compiler/tests/check_embedded.py "$direct_stage2" "$staged/compiler/src/internal/embedded"
    KIZU="$direct_stage2" "$direct_stage2" test --opt tests/behavior
    KIZU="$direct_stage2" "$direct_stage2" test --opt=size tests/behavior
    node scripts/check-wasm-compiler.mjs "$direct_stage2" --opt
  fi
}

lanes="$root/target/seed/lanes"
rm -rf "$lanes"
mkdir -p "$lanes"
if [ -n "${KIZU_CACHE_DIR:-}" ]; then
  seed_test_cache="$KIZU_CACHE_DIR/seed-test"
else
  seed_test_cache="$root/target/seed/seed-test-cache"
fi

(set -x; seed_test_lane) >"$lanes/seed-test.log" 2>&1 &
seed_test_pid=$!
(
  set -x
  export KIZU_JOBS="${KIZU_JOBS:-$setup_jobs}"
  build_stage1
  "$stage1" check compiler
  mkdir -p "$(dirname "$harness")"
  "$stage1" build --target native -o "$harness" compiler/tests/harness
) >"$lanes/stage1-setup.log" 2>&1 &
stage1_setup_pid=$!
trap 'kill "$seed_test_pid" "$stage1_setup_pid" 2>/dev/null' INT TERM

stage1_setup_status=0
wait "$stage1_setup_pid" || stage1_setup_status=$?
cat "$lanes/stage1-setup.log"
if [ "$stage1_setup_status" -ne 0 ]; then
  kill "$seed_test_pid" 2>/dev/null || true
  wait "$seed_test_pid" 2>/dev/null || true
  exit "$stage1_setup_status"
fi

(set -x; stage1_test_lane) >"$lanes/stage1-test.log" 2>&1 &
stage1_test_pid=$!
(set -x; stage1_gates_lane) >"$lanes/stage1-gates.log" 2>&1 &
stage1_gates_pid=$!
(set -x; stage1_bootstrap_lane) >"$lanes/stage1-bootstrap.log" 2>&1 &
stage1_bootstrap_pid=$!
trap 'kill "$seed_test_pid" "$stage1_test_pid" "$stage1_gates_pid" "$stage1_bootstrap_pid" 2>/dev/null' INT TERM

seed_test_status=0
wait "$seed_test_pid" || seed_test_status=$?
stage1_test_status=0
wait "$stage1_test_pid" || stage1_test_status=$?
stage1_gates_status=0
wait "$stage1_gates_pid" || stage1_gates_status=$?
stage1_bootstrap_status=0
wait "$stage1_bootstrap_pid" || stage1_bootstrap_status=$?
trap - INT TERM

for lane in seed-test stage1-test stage1-gates stage1-bootstrap; do
  echo "==> lane $lane ($lanes/$lane.log)"
  cat "$lanes/$lane.log"
done
failed=0
if [ "$seed_test_status" -ne 0 ]; then
  echo "lane seed-test failed with status $seed_test_status; its last command is the one above that failed" >&2
  failed=1
fi
if [ "$stage1_test_status" -ne 0 ]; then
  echo "lane stage1-test failed with status $stage1_test_status; its last command is the one above that failed" >&2
  failed=1
fi
if [ "$stage1_gates_status" -ne 0 ]; then
  echo "lane stage1-gates failed with status $stage1_gates_status; its last command is the one above that failed" >&2
  failed=1
fi
if [ "$stage1_bootstrap_status" -ne 0 ]; then
  echo "lane stage1-bootstrap failed with status $stage1_bootstrap_status; its last command is the one above that failed" >&2
  failed=1
fi
exit "$failed"
