#!/usr/bin/env bash
# Runs TLC on the checks spec/registry.txt lists, all of them or those of the
# targets named as arguments. A `holds` check must find no violation of its
# config. A `reaches` check replaces the config's INVARIANTS with its witness
# alone and must find it violated: a model whose interesting state is
# unreachable would satisfy every property about that state. A `breaks` check
# runs a mutant config and must find the named invariant or temporal property
# violated. It takes tlc from PATH, or else from nixpkgs' tlaplus, which brings
# its own JDK; without either it fails, since skipping would read as a pass.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
registry=$root/spec/registry.txt

fail() {
    echo "spec-verify: $*" >&2
    exit 1
}

for target in "$@"; do
    awk -v t="$target" '($1 == "holds" || $1 == "reaches" || $1 == "breaks") && $2 == t { found = 1 } END { exit !found }' \
        "$registry" || fail "no TLC check is registered for $target"
done

if ! command -v tlc > /dev/null; then
    if ! command -v nix > /dev/null || ! tlaplus=$(nix build --no-link --print-out-paths nixpkgs#tlaplus); then
        fail "needs tlc or nix"
    fi
    export PATH="$tlaplus/bin:$PATH"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

selected() {
    [ "$#" -eq 1 ] && return 0
    local target=$1 wanted
    shift
    for wanted in "$@"; do
        [ "$wanted" = "$target" ] && return 0
    done
    return 1
}

listed_as_property() {
    awk -v name="$1" '
        $1 ~ /^[A-Z_]+$/ { section = $1; start = 2 }
        $1 !~ /^[A-Z_]+$/ { start = 1 }
        section == "PROPERTY" || section == "PROPERTIES" { for (i = start; i <= NF; i++) if ($i == name) found = 1 }
        END { exit !found }' "$2"
}

violated() {
    grep -Fq "Invariant $1 is violated" <<< "$3" && return 0
    listed_as_property "$1" "$2" && grep -Fq "Temporal properties were violated." <<< "$3"
}

count=0
ran=0
while read -r kind target module config expected extra; do
    case $kind in
        holds | reaches | breaks) ;;
        *) continue ;;
    esac
    [ -z "${extra:-}" ] || fail "$target: too many fields in a $kind line"
    [ -f "$root/$module" ] && [ -f "$root/$config" ] || fail "$target: $module or $config does not exist"
    if [ "$kind" = holds ]; then
        [ -z "${expected:-}" ] || fail "$target: a holds line names no property"
    else
        [ -n "${expected:-}" ] || fail "$target: a $kind line needs the property it must see violated"
    fi
    selected "$target" "$@" || continue
    count=$((count + 1))
    cfg=$root/$config
    label="$target $kind $(basename "$config" .cfg)${expected:+ $expected}"
    if [ "$kind" = reaches ]; then
        grep -q '^INVARIANTS$' "$cfg" || fail "$label: the config has no INVARIANTS section to replace"
        cfg=$work/$count.cfg
        sed -e '/^INVARIANTS$/,$d' "$root/$config" > "$cfg"
        printf 'INVARIANT %s\n' "$expected" >> "$cfg"
    fi
    if output=$(cd "$(dirname "$root/$module")" &&
        tlc -config "$cfg" -metadir "$work/states$count" -workers auto "$(basename "$module")" 2>&1 < /dev/null); then
        if [ "$kind" = holds ]; then
            echo "$label: $(grep 'distinct states found' <<< "$output" | tail -n 1)"
            ran=$((ran + 1))
            continue
        fi
    elif [ "$kind" != holds ] && violated "$expected" "$cfg" "$output"; then
        echo "$label: violated"
        ran=$((ran + 1))
        continue
    fi
    echo "$output"
    fail "$label: unexpected result"
done < "$registry"

[ "$ran" -gt 0 ] || fail "no TLC check ran"
