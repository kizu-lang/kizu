#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v tlc > /dev/null; then
    if ! command -v nix > /dev/null || ! tlaplus=$(nix build --no-link --print-out-paths nixpkgs#tlaplus); then
        echo "spec-core: needs tlc or nix" >&2
        exit 1
    fi
    export PATH="$tlaplus/bin:$PATH"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if ! output=$(tlc -config kizu_core_v1.cfg -metadir "$work/main" -workers auto kizu_core_v1.tla 2>&1); then
    echo "$output"
    echo "spec-core: kizu_core_v1.cfg failed" >&2
    exit 1
fi
stats=$(echo "$output" | grep 'distinct states found' | tail -n 1)
depth=$(echo "$output" | grep 'depth of the complete state graph search')
elapsed=$(echo "$output" | grep 'Finished in')
echo "kizu_core_v1: $stats ($depth; $elapsed)"

for witness in NotReachedAccepted NotReachedChildRegion NotReachedNestedLoop; do
    sed -e '/^INVARIANTS$/,$d' kizu_core_v1.cfg > "$work/$witness.cfg"
    printf 'INVARIANT %s\n' "$witness" >> "$work/$witness.cfg"
    if output=$(tlc -config "$work/$witness.cfg" -metadir "$work/$witness" -workers 1 kizu_core_v1.tla 2>&1); then
        echo "$output"
        echo "spec-core: witness $witness was not violated" >&2
        exit 1
    fi
    if ! echo "$output" | grep -q "Invariant $witness is violated"; then
        echo "$output"
        echo "spec-core: witness $witness failed unexpectedly" >&2
        exit 1
    fi
    echo "witness $witness: reached"
done

for entry in \
    mutant_drop_region_depth:NoRegionEscape \
    mutant_drop_lexical_freeze:NoDanglingView \
    mutant_drop_disjoint_check:NoAliasedMutation \
    mutant_drop_try_errdefer:NoResourceLeak \
    mutant_allow_res_in_region:NoResourceInRegion \
    mutant_drop_branch_merge:NoResourceLeak; do
    cfg=${entry%%:*}
    expected=${entry##*:}
    if output=$(tlc -config "$cfg.cfg" -metadir "$work/$cfg" -workers 1 kizu_core_v1.tla 2>&1); then
        echo "$output"
        echo "spec-core: $cfg passed unexpectedly (expected $expected violation)" >&2
        exit 1
    fi
    if ! echo "$output" | grep -q "Invariant $expected is violated"; then
        echo "$output"
        echo "spec-core: $cfg did not violate $expected" >&2
        exit 1
    fi
    mstats=$(echo "$output" | grep 'distinct states found' | tail -n 1)
    echo "$cfg: violated $expected ($mstats)"
done
