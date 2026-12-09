#!/usr/bin/env sh
set -eu

kizu="$1"
"$kizu" lint compiler lib/kizu/std
"$kizu" lint --comments-only compiler/runtime
