#!/usr/bin/env bash
# Build a few songs in one or more NTP variants, away from the real build, and print what the planner did.
#   tools/ntp_bench.sh TAG GAME MODE[,MODE...] SONG...   e.g.  tools/ntp_bench.sh try1 atlantis move-per-song 48
#   MIGS_JOBS=2 tools/ntp_bench.sh t1 monkey inst-per-song,inst-shared,shot-per-song 152 167
# Several variants (comma-separated) build at once, as `just ntpmod` does, sharing the build slots
# (migs.slotpool); MIGS_JOBS caps the songs of one variant at once. Prints the wall time.
# Output: build/bench/TAG/GAME-MODE/ (MODs) and build/bench/TAG/GAME-MODE.log (the whole log).
# Prints errors, the loop planner's lines and each song's summary. --only still reads every
# song, so the MODs equal a full build's.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ $# -lt 4 ]; then sed -n 2,9p "$0"; exit 2; fi
tag=$1; game=$2; modes=$3; shift 3
jobs=(); [ -z "${MIGS_JOBS:-}" ] || jobs=(-j "$MIGS_JOBS")
start=$(date +%s); pids=(); mlist=()
for mode in ${modes//,/ }; do
  d=build/bench/$tag/$game-$mode
  rm -rf "$d"; mkdir -p "$d"
  nice -n "${MIGS_NICE:-10}" uv run ntpmod --game "$game" build/"$game"/extracted/midi/mt32/*.mid -o "$d" \
    --only "$@" --samples "$mode" ${jobs[@]+"${jobs[@]}"} > "$d.log" 2>&1 & pids+=($!); mlist+=("$mode")
done
status=0
for i in "${!pids[@]}"; do
  s=0; wait "${pids[$i]}" || s=$?
  mode=${mlist[$i]}; d=build/bench/$tag/$game-$mode
  echo "== $mode"
  grep -n "Traceback\|Error\|fail" "$d.log" | head -20 || true
  grep "  loop \(set\|value\|moves\|sizes\|blocked\|takes\)\|^[A-Z0-9]*: [0-9]* samples\|^[A-Z0-9]*: rates" "$d.log" | cut -c1-260 || true
  echo "exit status $s; log: $d.log"
  [ "$s" = 0 ] || status=$s
done
echo "wall time $(( $(date +%s) - start )) s"
exit $status
