#!/usr/bin/env sh
set -eu

kizu="$1"
os="$(uname -s)"
case "$os" in
    MINGW*|MSYS*|CYGWIN*)
        tmp="$(mktemp -d ./kizu-debug.XXXXXXXX)"
        export KIZU_CACHE_DIR="$(cygpath -m "$tmp")/cache"
        export KIZU_LIB_DIR="$(cygpath -m "$PWD/lib/kizu")"
        ;;
    *)
        tmp="$(mktemp -d)"
        export KIZU_CACHE_DIR="$tmp/cache"
        export KIZU_LIB_DIR="$PWD/lib/kizu"
        ;;
esac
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

case "$os" in
    MINGW*|MSYS*|CYGWIN*)
        for mode in unoptimized optimized; do
            set -- --backend llvm
            if [ "$mode" = optimized ]; then set -- "$@" --opt; fi
            exe="$tmp/$mode.exe"
            build_debug "$exe" "$@"
            test "$("$exe" | tr -d '\r')" = "debug lines"
            test -s "$exe.pdb"
            llvm-pdbutil dump --symbols --types "$exe.pdb" > "$tmp/pdb"
            grep -E 'S_(LOCAL|REGREL32).*`input`' "$tmp/pdb"
            grep -E 'S_(LOCAL|REGREL32).*`doubled`' "$tmp/pdb"
        done
        if "$kizu" build --target native --backend direct -g -o "$tmp/direct.exe" "$tmp/debug_lines.kizu" 2>"$tmp/error"; then
            exit 1
        fi
        grep -F -- '--backend direct -g is unavailable on Windows' "$tmp/error"
        exit 0
        ;;
esac

for backend in llvm direct; do
    for mode in unoptimized optimized; do
        set -- --backend "$backend"
        if [ "$mode" = optimized ]; then set -- "$@" --opt; fi
        exe="$tmp/$backend-$mode"
        build_debug "$exe" "$@"
        test "$("$exe")" = "debug lines"
        verify_debug "$exe" "$mode"
        echo "$backend debug info ($mode): debug_lines.kizu:7 and main"
        if [ "$backend" = direct ] && [ "$(uname -s):$(uname -m)" = Darwin:arm64 ]; then
            build_debug "$exe-x86_64" "$@" --triple x86_64-apple-darwin
            verify_debug "$exe-x86_64" "$mode"
        fi
    done
done

"$kizu" build --target native -g --emit unit-obj -o "$tmp/default.o" "$tmp/debug_lines.kizu"
"$kizu" build --target native --backend direct -g --emit unit-obj -o "$tmp/direct.o" "$tmp/debug_lines.kizu"
cmp "$tmp/default.o" "$tmp/direct.o"

"$kizu" build --target native --backend direct --emit unit-obj -o "$tmp/no-debug.o" "$tmp/debug_lines.kizu"
case "$(uname -s)" in
    Darwin) otool -l "$tmp/no-debug.o" > "$tmp/sections" ;;
    Linux) readelf --sections "$tmp/no-debug.o" > "$tmp/sections" ;;
esac
if grep -E '(__|[.])debug_(line|abbrev|info)' "$tmp/sections"; then
    exit 1
fi

if [ -n "${KIZU_DEBUG_BASELINE:-}" ]; then
    sed '/^fn main()/,$d' "$tmp/debug_lines.kizu" > "$tmp/debug_library.kizu"
    for mode in unoptimized optimized; do
        set --
        if [ "$mode" = optimized ]; then set -- --opt; fi
        "$KIZU_DEBUG_BASELINE" build --target native --backend direct "$@" --emit unit-obj -o "$tmp/base.o" "$tmp/debug_lines.kizu"
        "$kizu" build --target native --backend direct "$@" --emit unit-obj -o "$tmp/current.o" "$tmp/debug_lines.kizu"
        cmp "$tmp/base.o" "$tmp/current.o"
        "$KIZU_DEBUG_BASELINE" build --target native --backend llvm "$@" --emit obj -o "$tmp/base-llvm.o" "$tmp/debug_library.kizu"
        "$kizu" build --target native --backend llvm "$@" --emit obj -o "$tmp/current-llvm.o" "$tmp/debug_library.kizu"
        cmp "$tmp/base-llvm.o" "$tmp/current-llvm.o"
        "$KIZU_DEBUG_BASELINE" build --emit-llvm "$@" "$tmp/debug_lines.kizu" > "$tmp/base.ll"
        "$kizu" build --emit-llvm "$@" "$tmp/debug_lines.kizu" > "$tmp/current.ll"
        cmp "$tmp/base.ll" "$tmp/current.ll"
        echo "Direct and LLVM objects and LLVM IR without -g ($mode) are byte-identical to baseline"
    done
fi

test "$("$kizu" run -g "$tmp/debug_lines.kizu")" = "debug lines"
cat > "$tmp/debug_test.kizu" <<'KIZU'
import std::testing;

test "debug test binary" {
    testing::expect(2 + 2 == 4);
}
KIZU
test "$("$kizu" test -g "$tmp/debug_test.kizu")" = "test: ok"
if [ "$(uname -s)" = Darwin ]; then
    set -- "$KIZU_CACHE_DIR"/*.out.dwarf
    test -f "$1"
    for sidecar do
        dwarfdump --verify "$sidecar"
    done
fi
