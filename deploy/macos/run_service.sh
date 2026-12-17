#!/bin/zsh
# Runs one OfficePilot process for launchd: loads .env, then the optional machine-only
# .env.local (never committed), then replaces itself with the process.
set -e
APP_DIR="${0:A:h:h:h}"
cd "$APP_DIR"
set -a
[[ -f .env ]] && source ./.env
[[ -f .env.local ]] && source ./.env.local
set +a
PY="$APP_DIR/.venv/bin/python"
case "$1" in
  core)      exec "$APP_DIR/.venv/bin/uvicorn" apps.core.app.main:app --host 127.0.0.1 --port 8000 ;;
  worker)    exec "$PY" -m apps.workers.queue_worker ;;
  gateway)   exec "$PY" -m apps.telegram_gateway.main ;;
  reminders) exec "$PY" -m apps.workers.hr_reminders ;;
  backup)    exec "$PY" -m apps.workers.backup_worker ;;
  gmail)     exec "$PY" -m apps.workers.gmail_watcher ;;
  desktop)   exec "$PY" scripts/run_desktop_agent.py ;;
  dashboard)
    cd apps/dashboard
    exec npx vite preview --host 127.0.0.1 --port "${DASHBOARD_PORT:-5174}" --strictPort ;;
  *) echo "unknown service: $1" >&2; exit 64 ;;
esac
