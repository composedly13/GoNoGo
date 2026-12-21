#!/bin/sh
# Install the Go/No-Go hub in ONE directory under a user's home (team decision 2026-10-10):
#   ~/gonogo/repo        code (git clone / bundle)        ~/gonogo/models   GGUF model
#   ~/gonogo/venv        python venv (stdlib + cmake)      ~/gonogo/state    DB, journal, Controller storage
#   ~/gonogo/llama.cpp   llama.cpp b11172 build            ~/gonogo/config   hub.toml, runtime.env, mqtt-hub.pw
#
#   sh scripts/rpi5/install_home.sh                 # dry run: show what would change
#   sh scripts/rpi5/install_home.sh --render        # write config + rendered units under ~/gonogo (no sudo)
#   sudo sh scripts/rpi5/install_home.sh --apply    # also install units + Mosquitto drop-in, daemon-reload
#   sudo sh scripts/rpi5/install_home.sh --apply --enable-hub --enable-llm   # start at boot
#
# Units are the repo's deploy/rpi5/systemd files with paths and user rewritten, so the
# /opt layout (install.sh) and this one never drift apart. Never installs packages,
# downloads models, writes secrets other than a generated operator token, or starts services.
set -eu

MODE=dry
ENABLE_HUB=0
ENABLE_LLM=0
for arg in "$@"; do
  case "$arg" in
    --render) MODE=render ;;
    --apply) MODE=apply ;;
    --enable-hub) ENABLE_HUB=1 ;;
    --enable-llm) ENABLE_LLM=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

OWNER=${GONOGO_OWNER:-${SUDO_USER:-$(id -un)}}
OWNER_HOME=$(getent passwd "$OWNER" 2>/dev/null | cut -d: -f6 || true)
G=${GONOGO_HOME:-${OWNER_HOME:-$HOME}/gonogo}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
SYSTEMD=${GONOGO_SYSTEMD_DIR:-/etc/systemd/system}

if [ "$MODE" = apply ] && [ "$(id -u)" -ne 0 ]; then
  echo "run with sudo for --apply" >&2
  exit 1
fi

# /opt layout -> single-directory layout (longest paths first).
render() {
  sed -e "s#/opt/gonogo/current#$G/repo#g" \
      -e "s#/opt/gonogo/venv#$G/venv#g" \
      -e "s#/opt/gonogo/llama/llama-server#$G/llama.cpp/build/bin/llama-server#g" \
      -e "s#/var/lib/gonogo/models#$G/models#g" \
      -e "s#/var/lib/gonogo#$G/state#g" \
      -e "s#/etc/gonogo#$G/config#g" \
      -e "s#^User=gonogo#User=$OWNER#" \
      -e "s#^Group=gonogo#Group=$OWNER#" \
      -e "s#^ProtectHome=yes#ProtectHome=read-only#" \
      "$1"
}

say() { echo "$*"; }
do_or_say() {
  if [ "$MODE" = dry ]; then echo "[dry-run] $*"; else echo "+ $*"; "$@"; fi
}

say "layout: $G (owner $OWNER)"
for dir in repo venv models state config deploy; do
  [ -e "$G/$dir" ] || do_or_say install -d -m 0750 "$G/$dir"
done

# Config: never overwrite an existing local config or secret.
if [ ! -f "$G/config/hub.toml" ]; then
  if [ "$MODE" = dry ]; then
    say "[dry-run] render configs/rpi5/hub.example.toml -> $G/config/hub.toml"
  else
    render "$REPO/configs/rpi5/hub.example.toml" > "$G/config/hub.toml"
    chmod 0600 "$G/config/hub.toml"
    say "+ wrote $G/config/hub.toml (edit before starting)"
  fi
fi
if [ ! -f "$G/config/runtime.env" ]; then
  if [ "$MODE" = dry ]; then
    say "[dry-run] write $G/config/runtime.env with a generated operator token"
  else
    token=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
    render "$REPO/configs/rpi5/runtime.env.example" \
      | sed "s#^GONOGO_OPERATOR_TOKEN=.*#GONOGO_OPERATOR_TOKEN=$token#" > "$G/config/runtime.env"
    chmod 0600 "$G/config/runtime.env"
    say "+ wrote $G/config/runtime.env (operator token generated; never commit it)"
  fi
fi

# Units rendered next to the install (reviewable), then installed with --apply.
for unit in gonogo-hub.service gonogo-llm.service; do
  if [ "$MODE" = dry ]; then
    say "[dry-run] render deploy/rpi5/systemd/$unit -> $G/deploy/$unit"
  else
    render "$REPO/deploy/rpi5/systemd/$unit" > "$G/deploy/$unit"
    say "+ rendered $G/deploy/$unit"
  fi
done
if [ "$MODE" != dry ] && [ -n "${SUDO_USER:-}" ]; then
  chown -R "$OWNER:$OWNER" "$G/config" "$G/deploy"
fi

if [ "$MODE" = apply ]; then
  do_or_say install -m 0644 "$G/deploy/gonogo-hub.service" "$SYSTEMD/gonogo-hub.service"
  do_or_say install -m 0644 "$G/deploy/gonogo-llm.service" "$SYSTEMD/gonogo-llm.service"
  if [ -d /etc/mosquitto/conf.d ]; then
    do_or_say install -m 0644 "$REPO/deploy/rpi5/mqtt/gonogo.conf" /etc/mosquitto/conf.d/gonogo.conf
    if [ ! -f /etc/mosquitto/gonogo.acl ]; then
      do_or_say install -o root -g mosquitto -m 0640 "$REPO/deploy/rpi5/mqtt/gonogo.acl.example" /etc/mosquitto/gonogo.acl
    fi
  else
    say "note: mosquitto not installed; skipped broker config"
  fi
  do_or_say systemctl daemon-reload
  [ "$ENABLE_LLM" -eq 1 ] && do_or_say systemctl enable gonogo-llm.service
  [ "$ENABLE_HUB" -eq 1 ] && do_or_say systemctl enable gonogo-hub.service
fi

say
say "next: edit $G/config/hub.toml; create MQTT users (mosquitto_passwd) and $G/config/mqtt-hub.pw;"
say "      check: $G/venv/bin/python $G/repo/scripts/rpi5/preflight.py --config $G/config/hub.toml"
[ "$MODE" = dry ] && say "(dry run: nothing changed; use --render, or sudo ... --apply)"
exit 0
