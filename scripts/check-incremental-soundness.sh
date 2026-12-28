#!/usr/bin/env sh
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

if [ "$#" -ge 1 ]; then
  kizu="$1"
else
  kizu="$root/target/seed/stage1/bin/kizu"
fi

case "$kizu" in
  /*) ;;
  *) kizu="$root/$kizu" ;;
esac

if [ ! -x "$kizu" ]; then
  echo "check-incremental-soundness: missing executable $kizu" >&2
  exit 1
fi

export KIZU_LIB_DIR="$root/lib/kizu"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

pkg="$tmp/app"
warm_cache="$tmp/cache-warm"
mkdir -p "$pkg/src/users" "$pkg/src/visits" "$pkg/src/report" "$warm_cache" "$tmp/warm" "$tmp/cold"
for leaf in 0 1 2 3 4 5 6 7; do
  mkdir -p "$pkg/src/leaf$leaf"
  cat > "$pkg/src/leaf$leaf/leaf$leaf.kizu" <<EOF
pub fn part_a(x: i64) -> i64 {
    return x + $leaf;
}

pub fn part_b(x: i64) -> i64 {
    return part_a(x) + 1;
}

pub fn part_c(x: i64) -> i64 {
    return part_b(x) * 2;
}

pub fn value() -> i64 {
    return part_c($leaf);
}
EOF
done

hash_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  else
    shasum -a 256 "$1" | awk '{ print $1 }'
  fi
}

cat > "$pkg/kizu.toml" <<'EOF'
[package]
name = "app"
version = "0.1.0"

[modules]
paths = ["src"]
EOF

write_users() {
  cat > "$pkg/src/users/users.kizu" <<EOF
pub const LIMIT: i64 = $1;

pub struct User {
    pub id: i64,
    pub visits: i64,$2
}

pub enum Role {
    Admin,
    Member,$3
}

pub struct TagResult {
    pub role: Role,
    pub val: i64,
}

pub fn label() -> []u8 {
    $9
    return "$4";
}

pub fn largest<T>(a: T, b: T) -> T {
    if a > b {
        return $5;
    }
    return b;
}

pub fn make(id: i64$6) -> User {
    return User { id: id, visits: $7$8 };
}

pub fn adjust(x: i64) -> i64 {
    ${10}
}

pub fn classify(x: i64) -> TagResult {
    if x > 0 {
        return TagResult { role: Role::${11}, val: x + 1 };
    }
    return TagResult { role: Role::${11}, val: x - 1 };
}
EOF
}

write_visits() {
  cat > "$pkg/src/visits/visits.kizu" <<EOF
import app::users;

pub fn total(alice: users::User, bob: users::User) -> i64 {
    var sum = alice.visits + bob.visits;
    for 0..users::LIMIT |i| {
        sum = sum + i;
    }
    return $1;
}

pub fn weight(role: users::Role) -> i64 {
    match role {
        Admin => return 10,
        Member => return 1,
    }
}
EOF
}

write_report() {
  cat > "$pkg/src/report/report.kizu" <<EOF
import app::users;
import app::visits;

pub fn score() -> i64 {
    let alice = users::make(1$1);
    let bob = users::make(2$1);
    let both = visits::total(alice, bob);
    let best = users::largest<i64>(alice.visits, bob.visits);
    let adj = users::adjust(best);
    let tag = users::classify(adj);
    var bonus = 0;
    if tag.role == users::Role::Admin {
        bonus = 100;
    } else {
        bonus = 7;
    }
    return both + adj + bonus + visits::weight(users::Role::Admin)$2;
}

pub fn name() -> []u8 {
    let tag = "report-tag";
    if tag[0] == 'z' {
        return tag;
    }
    return users::label();
}
EOF
}

cat > "$pkg/src/main.kizu" <<'EOF'
import app::leaf0;
import app::leaf1;
import app::leaf2;
import app::leaf3;
import app::leaf4;
import app::leaf5;
import app::leaf6;
import app::leaf7;
import app::report;
import std::mem;

pub fn main() -> void {
    let shown = report::name();
    print(report::score());
    print(mem::len(shown));
    print(leaf0::value() + leaf1::value() + leaf2::value() + leaf3::value() + leaf4::value() + leaf5::value() + leaf6::value() + leaf7::value());
    return;
}
EOF

INLINE_SMALL="return x + 3;"
INLINE_BIG="var acc = x; acc = acc + 1; acc = acc * 3; acc = acc - 2; acc = acc ^ 7; acc = acc + 5; acc = acc * 2; acc = acc - 9; acc = acc + 11; acc = acc ^ 3; acc = acc + 13; acc = acc * 5; acc = acc - 4; acc = acc + 17; return acc;"

base_state() {
  write_users 3 "" "" "alice" "a" "" "id * 2" "" "" "$INLINE_SMALL" "Admin"
  write_visits "sum"
  write_report "" ""
}

run_cmd() {
  mode="$1"
  label="$2"
  shift 2
  out="$tmp/$mode/$label"
  set +e
  if [ "$mode" = "warm" ]; then
    KIZU_CACHE_DIR="$warm_cache" "$kizu" "$@" >"$out.stdout" 2>"$out.stderr"
  else
    rm -rf "$tmp/cache-cold"
    mkdir -p "$tmp/cache-cold"
    for seed in "$warm_cache"/compiler-digest-*.v1 "$warm_cache"/darwin-sdk-*.v1; do
      [ -f "$seed" ] && cp "$seed" "$tmp/cache-cold/"
    done
    KIZU_NO_EMBED_CACHE=1 KIZU_CACHE_DIR="$tmp/cache-cold" "$kizu" "$@" >"$out.stdout" 2>"$out.stderr"
  fi
  echo "$?" >"$out.code"
  set -e
  for stream in stdout stderr; do
    sed "s#$tmp/$mode/#OUT/#g" "$out.$stream" >"$out.$stream.tmp"
    mv "$out.$stream.tmp" "$out.$stream"
  done
}

run_all() {
  mode="$1"
  run_cmd "$mode" check check "$pkg"
  run_cmd "$mode" check-again check "$pkg"
  run_cmd "$mode" ir ir "$pkg"
  run_cmd "$mode" ir-opt ir --opt "$pkg"
  rm -f "$tmp/$mode/unit.o" "$tmp/$mode/unit-opt.o" "$tmp/$mode/unit-linux-arm64.o" "$tmp/$mode/app" "$tmp/$mode/app-opt"
  run_cmd "$mode" unit build --target native --emit unit-obj -o "$tmp/$mode/unit.o" "$pkg"
  run_cmd "$mode" unit-opt build --target native --opt --emit unit-obj -o "$tmp/$mode/unit-opt.o" "$pkg"
  run_cmd "$mode" unit-linux-arm64 build --target native --triple linux-arm64 --emit unit-obj -o "$tmp/$mode/unit-linux-arm64.o" "$pkg"
  run_cmd "$mode" exe build --target native -o "$tmp/$mode/app" "$pkg"
  run_cmd "$mode" exe-again build --target native -o "$tmp/$mode/app" "$pkg"
  run_cmd "$mode" exe-opt build --target native --opt -o "$tmp/$mode/app-opt" "$pkg"
  run_cmd "$mode" exe-opt-again build --target native --opt -o "$tmp/$mode/app-opt" "$pkg"
}

same_file() {
  if ! cmp -s "$1" "$2"; then
    echo "check-incremental-soundness: MISMATCH in $3: $1 differs from $2" >&2
    diff "$1" "$2" >&2 || true
    exit 1
  fi
}

compare_state() {
  state="$1"
  run_all warm
  run_all cold
  for label in check check-again ir ir-opt unit unit-opt unit-linux-arm64 exe exe-again exe-opt exe-opt-again; do
    same_file "$tmp/warm/$label.code" "$tmp/cold/$label.code" "$state $label exit code"
    same_file "$tmp/warm/$label.stdout" "$tmp/cold/$label.stdout" "$state $label stdout"
    same_file "$tmp/warm/$label.stderr" "$tmp/cold/$label.stderr" "$state $label stderr"
  done
  for artifact in unit.o unit-opt.o unit-linux-arm64.o app app-opt; do
    if [ -f "$tmp/cold/$artifact" ] || [ -f "$tmp/warm/$artifact" ]; then
      if [ ! -f "$tmp/cold/$artifact" ] || [ ! -f "$tmp/warm/$artifact" ]; then
        echo "check-incremental-soundness: MISMATCH in $state: $artifact exists on one side only" >&2
        exit 1
      fi
      warm_hash="$(hash_file "$tmp/warm/$artifact")"
      cold_hash="$(hash_file "$tmp/cold/$artifact")"
      if [ "$warm_hash" != "$cold_hash" ]; then
        echo "check-incremental-soundness: MISMATCH in $state: $artifact warm $warm_hash cold $cold_hash" >&2
        exit 1
      fi
    fi
  done
  echo "check-incremental-soundness: $state ok ($(cat "$tmp/cold/check.code") $(tr -d '\n' <"$tmp/cold/check.stdout"))"
}

expect_check_code() {
  got="$(cat "$tmp/cold/check.code")"
  if [ "$got" != "$2" ]; then
    echo "check-incremental-soundness: $1 expected check exit $2, got $got" >&2
    cat "$tmp/cold/check.stderr" >&2
    exit 1
  fi
}

damage_file() {
  record="$1"
  mode="$2"
  case "$mode" in
    truncate)
      head -c 40 "$record" >"$record.tmp"
      mv "$record.tmp" "$record"
      ;;
    flip)
      LC_ALL=C sed 's/a/b/' "$record" >"$record.tmp"
      mv "$record.tmp" "$record"
      ;;
    version)
      LC_ALL=C sed '1s/.*/kizu-corrupt-v0/' "$record" >"$record.tmp"
      mv "$record.tmp" "$record"
      ;;
    empty)
      : >"$record"
      ;;
  esac
}

corrupt_records() {
  for record in "$warm_cache"/mod-v1/*.v1 "$warm_cache"/cg-v1/*/*.v1 "$warm_cache"/opt-v1/*/*.v1; do
    [ -f "$record" ] || continue
    damage_file "$record" "$1"
  done
  if [ -f "$warm_cache/size-ledger.v1" ]; then
    printf 'kizu-cache-size-v1 x' >"$warm_cache/size-ledger.v1"
  fi
}

base_state
compare_state base
expect_check_code base 0

write_report "" " + 1"
compare_state body-edit
expect_check_code body-edit 0
compare_state body-edit-again

write_users 3 "" "" "alice" "a" "" "id * 2" "" "" "$INLINE_BIG" "Admin"
compare_state inline-big
expect_check_code inline-big 0
write_users 3 "" "" "alice" "a" "" "id * 2" "" "" "$INLINE_SMALL" "Admin"
compare_state inline-small-again
expect_check_code inline-small-again 0

write_users 3 "" "" "alice" "a" "" "id * 2" "" "" "$INLINE_SMALL" "Member"
compare_state return-field-edit
expect_check_code return-field-edit 0
write_users 3 "" "" "alice" "a" "" "id * 2" "" "" "$INLINE_SMALL" "Admin"
compare_state return-field-restored
expect_check_code return-field-restored 0

write_users 3 "" "" "alice" "a" "" "id * 2" "" 'let extra = "shift-lit"; if extra[0] == 0 { return extra; }' "$INLINE_SMALL" "Admin"
compare_state literal-shift
expect_check_code literal-shift 0

write_users 3 "" "" "alice" "a" ", start: i64" "id * 2 + start" "" "" "$INLINE_SMALL" "Admin"
compare_state signature-edit
expect_check_code signature-edit 1
write_report ", 5" " + 1"
compare_state signature-fixed
expect_check_code signature-fixed 0

write_users 3 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state struct-layout
expect_check_code struct-layout 0
write_users 3 "
    pub level: i64," "
    Guest," "alice" "a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state enum-variant
expect_check_code enum-variant 1
write_users 3 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state enum-restored
expect_check_code enum-restored 0

write_users 7 "
    pub level: i64," "" "alice" "a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state const-edit
write_users 7 "
    pub level: i64," "" "alice" "a + a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state generic-body-edit
write_users 7 "
    pub level: i64," "" "bob" "a + a" ", start: i64" "id * 2 + start" ", level: 0" "" "$INLINE_SMALL" "Admin"
compare_state static-view-edit
expect_check_code static-view-edit 0

write_visits "sum + true"
compare_state error-introduced
expect_check_code error-introduced 1
compare_state error-again
write_visits "sum * 2"
compare_state error-recovered
expect_check_code error-recovered 0

for damage in truncate flip version empty; do
  corrupt_records "$damage"
  compare_state "corrupt-$damage"
  expect_check_code "corrupt-$damage" 0
  write_report ", 5" " + 3"
  compare_state "corrupt-$damage-edit"
  write_report ", 5" " + 1"
done

echo "check-incremental-soundness: ok"
