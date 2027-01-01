#!/usr/bin/env sh
set -eu

kizu="$1"
os="$(uname -s)"
case "$os" in
    Darwin|Linux) ;;
    *) echo "DWARF checks require Linux or macOS" >&2; exit 1 ;;
esac
tmp="$(mktemp -d)"
export KIZU_CACHE_DIR="$tmp/cache"
export KIZU_LIB_DIR="$PWD/lib/kizu"
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/debug_lines.kizu" <<'KIZU'
struct Pair {
    x: i64,
    y: i64,
}

export "c" fn debug_twice(input: i64) -> i64 {
    let doubled = input + input;
    return doubled;
}

fn main() {
    let pair = Pair { x: 20, y: 2 };
    let text = "debug lines";
    var total = debug_twice(pair.x);
    total = total + pair.y;
    if total == 42 and adjust(Wide { items: [4]i64{7, 0, 0, 0}, field: 11 }, 5) == 23 {
        print(text);
    }
    return;
}

struct Wide {
    items: [4]i64,
    field: i64,
}

fn adjust(s: Wide, k: i64) -> i64 {
    var r = s;
    r.field = r.field + k;
    return r.field + r.items[0];
}
KIZU

verify_debug() (
    exe="$1"
    mode="$2"
    case "$os" in
        Darwin)
            dwarfdump --verify "$exe.dSYM"
            dwarfdump --debug-info "$exe.dSYM" > "$tmp/info"
            dwarfdump --debug-line "$exe.dSYM" > "$tmp/lines"
            if ! awk '
                /^file_names\[/ { file = $0; gsub(/[^0-9]/, "", file) }
                /name: "([^"]*\/)?debug_lines\.kizu"/ { source = file + 0 }
                /^0x/ && source && $4 == source && $2 == 7 && !/end_sequence/ { helper = 1 }
                /^0x/ && source && $4 == source && ($2 == 17 || $2 == 19) && !/end_sequence/ { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                return 1
            fi
            ;;
        Linux)
            dwarfdump_tool="$(command -v llvm-dwarfdump || true)"
            if [ -z "$dwarfdump_tool" ]; then
                for candidate in /usr/bin/llvm-dwarfdump-*; do
                    if [ -x "$candidate" ]; then dwarfdump_tool="$candidate"; fi
                done
            fi
            "${dwarfdump_tool:?llvm-dwarfdump is required}" --verify "$exe"
            readelf --debug-dump=info "$exe" > "$tmp/readelf"
            grep -F DW_TAG_formal_parameter "$tmp/readelf" >/dev/null
            grep -F DW_TAG_variable "$tmp/readelf" >/dev/null
            "$dwarfdump_tool" --debug-info "$exe" > "$tmp/info"
            readelf --debug-dump=decodedline "$exe" > "$tmp/lines"
            if ! awk '
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && $2 == 7 { helper = 1 }
                $1 ~ /(^|\/)debug_lines[.]kizu$/ && ($2 == 17 || $2 == 19) { main = 1 }
                END { exit !(helper && main) }
            ' "$tmp/lines"; then
                cat "$tmp/lines" >&2
                return 1
            fi
            ;;
    esac
    if ! awk -v mode="$mode" '
        function record() {
            if (kind == "DW_TAG_formal_parameter" && name == "input" && type == "i64" && location && line == 6) {
                parameter = 1
            }
            if (kind == "DW_TAG_variable" && name == "doubled" && type == "i64" && location && line == 7) {
                local_value = 1
            }
            if (kind == "DW_TAG_variable" && name == "pair" && type == "Pair" && location) {
                structure = 1
            }
            if (kind == "DW_TAG_variable" && name == "text" && type == "[]u8" && location) {
                slice = 1
            }
            if (kind == "DW_TAG_variable" && name == "total" && type == "i64" && location) {
                mutable = 1
            }
        }
        function spelling(text) { split(text, quoted, "\""); return quoted[2] }
        /^0x/ && /DW_TAG_|NULL/ { record(); kind = $NF; name = type = ""; line = location = 0 }
        /DW_AT_name/ { name = spelling($0) }
        /DW_AT_type/ { type = spelling($0) }
        /DW_AT_location/ { location = 1 }
        /DW_AT_decl_line/ { line = $NF; gsub(/[()]/, "", line) }
        END {
            record()
            exit !(parameter && local_value && (mode == "optimized" || (structure && slice && mutable)))
        }
    ' "$tmp/info"; then
        cat "$tmp/info" >&2
        return 1
    fi
    if ! grep -E 'DW_AT_name.*("debug_twice"\)|: debug_twice)$' "$tmp/info" ||
        ! grep -E 'DW_AT_name.*("main"\)|: main)$' "$tmp/info"; then
        cat "$tmp/info" >&2
        return 1
    fi
)

build_debug() (
    exe="$1"
    shift
    if ! "$kizu" build --target native -g "$@" -o "$exe" "$tmp/debug_lines.kizu" 2>"$tmp/stderr"; then
        cat "$tmp/stderr" >&2
        return 1
    fi
    if [ -s "$tmp/stderr" ]; then
        cat "$tmp/stderr" >&2
        return 1
    fi
)

base_cache="$KIZU_CACHE_DIR"
for mode in unoptimized optimized; do
    set --
    if [ "$mode" = optimized ]; then set -- --opt; fi
    exe="$tmp/$mode"
    build_debug "$exe" "$@"
    test "$("$exe")" = "debug lines"
    verify_debug "$exe" "$mode"
    echo "DWARF ($mode): debug_twice, locals, and source lines verified"
    if [ "$os" = Darwin ] && [ "$(uname -m)" = arm64 ]; then
        build_debug "$exe-x86_64" "$@" --triple x86_64-apple-darwin
        verify_debug "$exe-x86_64" "$mode"
    fi

    "$kizu" build --target native "$@" -g --emit unit-obj -o "$tmp/debug.o" "$tmp/debug_lines.kizu"
    KIZU_CACHE_DIR="$base_cache/debug-$mode-repeat" \
        "$kizu" build --target native "$@" -g --emit unit-obj -o "$tmp/debug-repeat.o" "$tmp/debug_lines.kizu"
    cmp "$tmp/debug.o" "$tmp/debug-repeat.o"

    KIZU_CACHE_DIR="$base_cache/no-debug-$mode" \
        "$kizu" build --target native "$@" --emit unit-obj -o "$tmp/no-debug.o" "$tmp/debug_lines.kizu"
    KIZU_CACHE_DIR="$base_cache/no-debug-$mode-repeat" \
        "$kizu" build --target native "$@" --emit unit-obj -o "$tmp/no-debug-repeat.o" "$tmp/debug_lines.kizu"
    cmp "$tmp/no-debug.o" "$tmp/no-debug-repeat.o"
    case "$os" in
        Darwin) otool -l "$tmp/no-debug.o" > "$tmp/sections" ;;
        Linux) readelf --sections --wide "$tmp/no-debug.o" > "$tmp/sections" ;;
    esac
    if grep -E '(^|[[:space:]])(__|[.])debug_' "$tmp/sections"; then
        exit 1
    fi
done

test "$("$kizu" run -g "$tmp/debug_lines.kizu")" = "debug lines"
cat > "$tmp/debug_test.kizu" <<'KIZU'
import std::testing;

test "debug test binary" {
    testing::expect(2 + 2 == 4);
}
KIZU
test "$("$kizu" test -g "$tmp/debug_test.kizu")" = "test: ok"
if [ "$os" = Darwin ]; then
    set -- "$KIZU_CACHE_DIR"/*.out.dwarf
    test "$#" -eq 2
    for sidecar do
        test -s "$sidecar"
        test -s "${sidecar%.dwarf}"
        dwarfdump --verify "$sidecar"
    done
fi
