#!/data/data/com.termux/files/usr/bin/bash
# Start Algotra + Tragent inside proot Ubuntu on Android (Termux) and keep
# them running: each service restarts 15 s after it stops. Safe to re-run.
#
#   bash ~/start.sh            # start (Termux:Boot runs this on every boot)
#   bash ~/start.sh stop       # stop everything
#   tail -f ~/algotra-logs/algotra.log
LOG="$HOME/algotra-logs"
mkdir -p "$LOG"

stop_all() {
  for pidf in "$LOG"/*.pid; do
    [ -f "$pidf" ] || continue
    pid=$(cat "$pidf"); pkill -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null; rm -f "$pidf"
  done
  pkill -f "uvicorn app.main:app" 2>/dev/null
  pkill -f "scripts/watch.py" 2>/dev/null
  echo "stopped"
}

if [ "$1" = "stop" ]; then stop_all; termux-wake-unlock; exit 0; fi

termux-wake-lock                       # stop Android from sleeping the CPU
pgrep -x sshd >/dev/null || sshd       # SSH on port 8022 (key-only)

# Algotra listens only on the phone's Tailscale IP (not your home Wi-Fi).
# Put that IP (from the Tailscale app, 100.x.y.z) in ~/.algotra_bind.
BIND=$(cat "$HOME/.algotra_bind" 2>/dev/null || echo 127.0.0.1)

svc() {
  local name=$1 cmd=$2 pidf="$LOG/$1.pid"
  if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then echo "$name: already running"; return; fi
  (
    while true; do
      proot-distro login ubuntu -- bash -c "$cmd" >>"$LOG/$name.log" 2>&1
      echo "[$(date '+%F %T')] $name stopped, restarting in 15s" >>"$LOG/$name.log"
      sleep 15
    done
  ) >/dev/null 2>&1 &
  echo $! >"$pidf"
  echo "$name: started"
}

svc tragent       "cd /root/tragent && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8100"
svc tragent-watch "cd /root/tragent && exec .venv/bin/python scripts/watch.py --quiet"
svc algotra       "cd /root/algotra/backend && exec .venv/bin/uvicorn app.main:app --host $BIND --port 8000 --workers 1 --no-server-header"
echo "Algotra → http://$BIND:8000   (logs: $LOG)"
