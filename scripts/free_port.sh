#!/bin/sh
# Frees the port for `make dev`: stops an older copy of THIS project's server. Another program is left alone.
port=$1
pids=$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null)
[ -z "$pids" ] && exit 0
for p in $pids; do
  if [ "$(readlink "/proc/$p/cwd")" != "$PWD" ]; then
    echo "Port $port is used by another program (process $p: $(ps -o comm= -p "$p")). Stop it, or run: make dev PORT=8001"
    exit 1
  fi
done
echo "Stopping the older copy of this server on port $port"
kill $pids 2>/dev/null
i=0
while [ -n "$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null)" ]; do
  i=$((i + 1))
  if [ $i -gt 50 ]; then
    echo "The older copy did not stop. Close the page in your browser and try again."
    exit 1
  fi
  sleep 0.2
done
