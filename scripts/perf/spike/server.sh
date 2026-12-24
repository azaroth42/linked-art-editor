#!/bin/bash
# server.sh <name> <port> <threads> <mem> <cache> [extra args...]: start one spike server
set -e
name=$1; port=$2; j=$3; m=$4; c=$5; shift 5
[ "$port" -ge 7320 ] && [ "$port" -le 7329 ] || { echo bad port; exit 1; }
cd /tmp/lae-i320/$name
[ -f /tmp/lae-i320/token ] || openssl rand -hex 16 > /tmp/lae-i320/token
nohup /opt/homebrew/bin/qlever-server -i lae-i320-$name -j $j -p $port -m $m -c $c -e 4G -k ${K:-10000} -s 60s -a $(cat /tmp/lae-i320/token) --index-description "lae-i320 spike $name" --persist-updates ${TEXT--t} "$@" > server.out 2>&1 &
echo $! > /tmp/lae-i320/$name.pid
for i in $(seq 1 240); do curl -sf "http://127.0.0.1:$port/ping" >/dev/null && { echo "up pid $(cat /tmp/lae-i320/$name.pid) after ${i}x0.5s"; exit 0; }; sleep 0.5; done
tail -5 server.out; exit 1
