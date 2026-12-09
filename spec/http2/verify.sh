#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v tlc > /dev/null; then
    if ! command -v nix > /dev/null || ! tlaplus=$(nix build --no-link --print-out-paths nixpkgs#tlaplus); then
        echo "spec-http2: needs tlc or nix" >&2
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
    echo "spec-http2: unexpected result for $name" >&2
    exit 1
}

run h2_connection h2_connection.cfg

for witness in NotReachedHalfClosedBothWays NotReachedNegativeSendWindowAfterSettings NotReachedGracefulGoAwayComplete; do
    sed -e '/^INVARIANTS$/,$d' h2_connection.cfg > "$work/$witness.cfg"
    printf 'INVARIANT %s\n' "$witness" >> "$work/$witness.cfg"
    run h2_connection "$work/$witness.cfg" "$witness"
done

run h2_connection mutant_credit_before_consume.cfg WindowNonNegativeOnReceive
run h2_connection mutant_skip_settings_window_overflow.cfg WindowNoOverflow
run h2_connection mutant_allow_interleaved_ping_in_continuation.cfg ContinuationExclusivity
run h2_connection mutant_unbounded_rst_stream.cfg RapidResetBounded
