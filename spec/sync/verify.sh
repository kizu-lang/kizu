#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v tlc > /dev/null; then
    if ! command -v nix > /dev/null || ! tlaplus=$(nix build --no-link --print-out-paths nixpkgs#tlaplus); then
        echo "spec-sync: needs tlc or nix" >&2
        exit 1
    fi
    export PATH="$tlaplus/bin:$PATH"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

run() {
    local module=$1 config=$2 expected=${3:-} output
    local name
    name=$(basename "$config" .cfg)
    if output=$(tlc -config "$config" -metadir "$work/$name" -workers 1 "$module.tla" 2>&1); then
        if [ -z "$expected" ]; then
            echo "$name: $(echo "$output" | grep 'distinct states found' | tail -n 1)"
            return
        fi
    elif [ -n "$expected" ] && grep -Fq "Invariant $expected is violated" <<< "$output"; then
        echo "$name: violated $expected"
        return
    fi
    echo "$output"
    echo "spec-sync: unexpected result for $name" >&2
    exit 1
}

for module in mutex_futex rwlock_condvar channel_mpmc; do
    run "$module" "$module.cfg"
done

for entry in mutex_futex:NotReachedContended rwlock_condvar:NotReachedHandoffs channel_mpmc:NotReachedFull channel_mpmc:NotReachedTwoParked channel_mpmc:NotReachedFreed channel_mpmc:NotReachedFullClose; do
    module=${entry%%:*}
    witness=${entry##*:}
    sed -e '/^INVARIANTS$/,$d' "$module.cfg" > "$work/$witness.cfg"
    printf 'INVARIANT %s\n' "$witness" >> "$work/$witness.cfg"
    run "$module" "$work/$witness.cfg" "$witness"
done

run mutex_futex mutant_wake_acquire_state1.cfg NoLostWakeup
run mutex_futex mutant_non_atomic_wait_check.cfg NoLostWakeup
run rwlock_condvar mutant_condvar_seq_after_unlock.cfg NoCondvarLostSignal
run rwlock_condvar mutant_rwlock_ignore_waiting_writer.cfg WriterPreference
run channel_mpmc mutant_wake_one_on_last_close.cfg NoParkedAfterClose
run channel_mpmc mutant_early_ring_free.cfg NoUseAfterFree
