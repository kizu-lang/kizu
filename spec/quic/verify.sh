#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v tlc > /dev/null; then
    if ! command -v nix > /dev/null || ! tlaplus=$(nix build --no-link --print-out-paths nixpkgs#tlaplus); then
        echo "spec-quic: needs tlc or nix" >&2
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
    elif [ "$expected" = LossRecoveryLiveness ] && grep -Fq "Error: Temporal properties were violated." <<< "$output"; then
        echo "$name: violated $expected"
        return
    fi
    echo "$output"
    echo "spec-quic: unexpected result for $name" >&2
    exit 1
}

run quic_transport quic_transport.cfg

for witness in NotReachedPqcMultiPacketConfirmed NotReachedKeyUpdateGen1 NotReachedAntiAmpBlockedThenUnblocked; do
    sed -e '/^INVARIANTS$/,$d' quic_transport.cfg > "$work/$witness.cfg"
    printf 'INVARIANT %s\n' "$witness" >> "$work/$witness.cfg"
    run quic_transport "$work/$witness.cfg" "$witness"
done

run quic_transport mutant_pto_ignores_anti_amplification.cfg AntiAmplificationInvariant
run quic_transport mutant_client_no_pto_when_inflight_zero.cfg LossRecoveryLiveness
run quic_transport mutant_early_key_update.cfg KeyUpdateSafety
