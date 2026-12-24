#!/bin/bash
# stop.sh <name>: stop the server this spike started, by its own pid, after checking its name
p=$(cat /tmp/lae-i320/$1.pid); ps -o command= -p $p | grep -q "qlever-server -i lae-i320-$1 " && kill $p && while kill -0 $p 2>/dev/null; do sleep 0.2; done; echo stopped $1
