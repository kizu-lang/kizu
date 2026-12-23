#!/usr/bin/env sh
set -eu

kizu="$1"
"$kizu" lint compiler
"$kizu" lint --comments-only compiler/runtime
"$kizu" lint lib/kizu/std
"$kizu" lint scripts/difftest-gen/main.kizu
