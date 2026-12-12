#!/usr/bin/env bash
# Regenerates benchmarks/reports. Needs REM_DATABASE_URL with migrations applied. Seeds 0-9 are for development.
set -euo pipefail
out=benchmarks/reports
bench=${REM_BENCH:-rem-bench}
jobs=${REM_BENCH_JOBS:-4}
"$bench" run --jobs "$jobs" --first-seed 100 --seeds 10 --ablations --output "$out/main"
"$bench" run --jobs "$jobs" --first-seed 100 --seeds 10 --reader confident --configurations raw raw_hybrid rem --output "$out/confident-reader"
"$bench" run --jobs "$jobs" --first-seed 100 --seeds 10 --top-k 3 --token-budget 60 --configurations raw raw_hybrid rem --output "$out/tight-context"
"$bench" run --jobs "$jobs" --first-seed 100 --seeds 5 --sessions 30 --configurations raw raw_hybrid rem --output "$out/long-horizon"
