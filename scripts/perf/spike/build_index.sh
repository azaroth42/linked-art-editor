#!/bin/bash
# build.sh <name> <vocab type> <flat: y|n> [extra qlever-index options]
set -e
name=$1; vt=$2; fl=$3; shift 3
E=/tmp/lae-i320/export; mkdir -p /tmp/lae-i320/$name; cd /tmp/lae-i320/$name
echo '{ "ascii-prefixes-only": true, "num-triples-per-batch": 500000, "parser-integer-overflow-behavior": "overflowing-integers-become-doubles" }' > s.json
files="$E/records.nq.gz /tmp/lae-i56/sidecars/*/lux-2026-11.nq.gz"; [ $fl = y ] && files="$files $E/flat.nq.gz"
ulimit -n 10240
s=$(date +%s)
gzip -dcf $files | nice -n 10 /opt/homebrew/bin/qlever-index -i lae-i320-$name -s s.json --vocabulary-type $vt -F nq -f - -p true ${HW---add-has-word-triples} --stxxl-memory 8G "$@" > build.log 2>&1
echo "$name built in $(( $(date +%s)-s )) s, $(du -sk . | cut -f1) KB, load $(uptime | sed 's/.*averages: //')" | tee -a /tmp/lae-i320/results/builds.log
