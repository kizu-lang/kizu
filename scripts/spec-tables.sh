#!/usr/bin/env bash
# Writes every block and module spec/registry.txt generates from a table
# program, or with -check writes nothing and fails when one is not what it
# would write. A `table` line names the program whose std::machine tables the
# target's `lean` and `tla` lines take on stdin; scripts/machine-lean and
# scripts/machine-tla reject a missing pair or a table the program no longer
# prints.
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
        lean | tla)
            grep -Eq "^table +$target " "$registry" || fail "$target: a $kind line with no table line"
            [ -n "$rest" ] || fail "$target: a $kind line with no file"
            ;;
    esac
done < "$registry"

while read -r kind target program; do
    [ "$kind" = table ] || continue
    [ -n "$program" ] || fail "$target: a table line with no program"
    grep -Eq "^(lean|tla) +$target " "$registry" || fail "$target: a table line with nothing generated from it"
    tables=$work/$target.json
    "$kizu" run $program > "$tables" < /dev/null
    while read -r output output_target files; do
        [ "$output_target" = "$target" ] || continue
        case $output in
            lean) "$kizu" run scripts/machine-lean/main.kizu -- $check $files < "$tables" ;;
            tla) "$kizu" run scripts/machine-tla/main.kizu -- $check $files < "$tables" ;;
        esac
    done < "$registry"
    echo "$target tables: ok"
done < "$registry"
