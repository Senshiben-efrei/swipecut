#!/usr/bin/env bash
# Start/stop the engine and the demo agent in the background (pidfiles in ./data/run). For quick tests;
# use deploy/swipecut.service for a real install.
set -euo pipefail
cd "$(dirname "$0")/.."
RUN=data/run; mkdir -p "$RUN"
start_one() { # name, command...
  local name=$1; shift
  if [[ -f $RUN/$name.pid ]] && kill -0 "$(cat $RUN/$name.pid)" 2>/dev/null; then echo "$name already running"; return; fi
  setsid nohup "$@" >> "data/$name.log" 2>&1 < /dev/null & echo $! > "$RUN/$name.pid"; echo "$name started (pid $!)"
}
stop_one() {
  local name=$1
  if [[ -f $RUN/$name.pid ]]; then kill "$(cat $RUN/$name.pid)" 2>/dev/null && echo "$name stopped" || true; rm -f "$RUN/$name.pid"; fi
}
case "${1:-}" in
  start) start_one engine .venv/bin/swipecut serve ;;
  demo) start_one demo-agent .venv/bin/swipecut demo ;;
  stop) stop_one demo-agent; stop_one engine ;;
  restart) stop_one demo-agent; stop_one engine; sleep 1; start_one engine .venv/bin/swipecut serve; sleep 2; start_one demo-agent .venv/bin/swipecut demo ;;
  ensure) start_one engine .venv/bin/swipecut serve >/dev/null; sleep 2; [[ "${2:-}" == "--demo" ]] && start_one demo-agent .venv/bin/swipecut demo >/dev/null; true ;;
  status) for n in engine demo-agent; do if [[ -f $RUN/$n.pid ]] && kill -0 "$(cat $RUN/$n.pid)" 2>/dev/null; then echo "$n: running"; else echo "$n: stopped"; fi; done ;;
  *) echo "usage: $0 start|demo|stop|restart|status|ensure [--demo]"; exit 1 ;;
esac
