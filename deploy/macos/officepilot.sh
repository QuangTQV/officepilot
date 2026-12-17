#!/bin/zsh
# Install OfficePilot as macOS LaunchAgents: every process starts at login and is restarted
# by launchd if it stops. PostgreSQL runs in Docker Compose (restart: unless-stopped), so
# Docker Desktop must be set to start at login.
#
#   deploy/macos/officepilot.sh install     # build the Dashboard, install and start all
#   deploy/macos/officepilot.sh restart     # restart all (e.g. after git pull)
#   deploy/macos/officepilot.sh status | logs <service> | uninstall
#
# Services: core worker gateway reminders backup dashboard (+ gmail when
# GOOGLE_OAUTH_TOKEN_FILE is set). Override with OFFICEPILOT_SERVICES="core worker ...".
set -e
APP_DIR="${0:A:h:h:h}"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/Library/Logs/OfficePilot"
PREFIX="com.officepilot"
DOMAIN="gui/$(id -u)"
PG_BIN="$(ls -d /opt/homebrew/opt/postgresql@16/bin /usr/local/opt/postgresql@16/bin 2>/dev/null | head -1)"
PATH_VALUE="$APP_DIR/.venv/bin:${PG_BIN:+$PG_BIN:}/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

services() {
  if [[ -n "$OFFICEPILOT_SERVICES" ]]; then echo "$OFFICEPILOT_SERVICES"; return; fi
  local list="core worker gateway reminders backup desktop dashboard"
  if grep -qs '^GOOGLE_OAUTH_TOKEN_FILE=.' "$APP_DIR/.env" "$APP_DIR/.env.local"; then
    list="$list gmail"
  fi
  echo "$list"
}

write_plist() {
  local name=$1 file="$AGENTS/$PREFIX.$1.plist"
  cat > "$file" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$PREFIX.$name</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>$APP_DIR/deploy/macos/run_service.sh</string>
    <string>$name</string>
  </array>
  <key>WorkingDirectory</key><string>$APP_DIR</string>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$PATH_VALUE</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOGS/$name.log</string>
  <key>StandardErrorPath</key><string>$LOGS/$name.log</string>
</dict>
</plist>
PLIST
  chmod 600 "$file"
}

case "${1:-status}" in
  install)
    mkdir -p "$AGENTS" "$LOGS"
    chmod 700 "$LOGS"
    if [[ " $(services) " == *" dashboard "* ]]; then
      (cd "$APP_DIR/apps/dashboard" && npm install --silent && npm run build --silent)
    fi
    for name in ${=$(services)}; do
      launchctl bootout "$DOMAIN/$PREFIX.$name" 2>/dev/null || true
      # bootout returns before the job is gone; bootstrap fails (error 5) until it is.
      for _ in {1..20}; do
        launchctl print "$DOMAIN/$PREFIX.$name" >/dev/null 2>&1 || break
        sleep 0.5
      done
      write_plist "$name"
      launchctl bootstrap "$DOMAIN" "$AGENTS/$PREFIX.$name.plist"
      echo "installed $PREFIX.$name"
    done
    ;;
  restart)
    if [[ " $(services) " == *" dashboard "* ]]; then
      (cd "$APP_DIR/apps/dashboard" && npm run build --silent)
    fi
    for name in ${=$(services)}; do
      launchctl kickstart -k "$DOMAIN/$PREFIX.$name" && echo "restarted $PREFIX.$name"
    done
    ;;
  uninstall)
    for file in "$AGENTS"/$PREFIX.*.plist(N); do
      launchctl bootout "$DOMAIN/${${file:t}%.plist}" 2>/dev/null || true
      rm -f "$file"
      echo "removed ${file:t}"
    done
    ;;
  logs)
    tail -n 50 -f "$LOGS/${2:?service name}.log"
    ;;
  status)
    for name in ${=$(services)}; do
      line=$(launchctl print "$DOMAIN/$PREFIX.$name" 2>/dev/null | grep -E '^\s+(state|pid) =' | tr -s ' ' | tr '\n' ' ')
      printf '%-10s %s\n' "$name" "${line:-not installed}"
    done
    ;;
  *) echo "usage: $0 install|restart|status|logs <service>|uninstall" >&2; exit 64 ;;
esac
