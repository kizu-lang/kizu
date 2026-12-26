#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
registry=spec/registry.txt

fail() {
    echo "spec-tables: $*" >&2
    exit 1
}

[ "$#" -ge 1 ] && [ "$#" -le 2 ] || fail "usage: scripts/spec-tables.sh <kizu> [-check]"
kizu=$1
check=
if [ "$#" -eq 2 ]; then
    [ "$2" = -check ] || fail "usage: scripts/spec-tables.sh <kizu> [-check]"
    check=-check
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

while read -r kind target rest; do
    case $kind in
        koto-spec | koto-cic)
            grep -Eq "^table +$target " "$registry" || fail "$target: a $kind line with no table line"
            [ -n "$rest" ] || fail "$target: a $kind line with no file"
            ;;
    esac
done < "$registry"

while read -r kind target program; do
    [ "$kind" = table ] || continue
    [ -n "$program" ] || fail "$target: a table line with no program"
    grep -Eq "^(koto-spec|koto-cic) +$target " "$registry" || fail "$target: a table line with nothing generated from it"
    tables=$work/$target.json
    "$kizu" run $program > "$tables" < /dev/null
    while read -r output output_target args; do
        [ "$output_target" = "$target" ] || continue
        case $output in
            koto-spec) "$kizu" run scripts/machine-koto/main.kizu -- $check --format spec $args < "$tables" ;;
            koto-cic) "$kizu" run scripts/machine-koto/main.kizu -- $check --format cic $args < "$tables" ;;
        esac
    done < "$registry"
    echo "$target tables: ok"
done < "$registry"
