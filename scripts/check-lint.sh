#!/usr/bin/env sh
set -eu

kizu="$1"
"$kizu" lint --comments-only compiler compiler/runtime
"$kizu" lint lib/kizu/std
