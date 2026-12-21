#!/bin/sh
# Install the Go/No-Go hub on the Pi. DRY RUN by default: prints every action.
#   sudo sh scripts/rpi5/install.sh            # show what would change
#   sudo sh scripts/rpi5/install.sh --apply    # do it (idempotent)
#   sudo sh scripts/rpi5/install.sh --apply --enable   # also enable at boot
#
# Never installs packages, downloads models, commissions devices, or starts
# the service. Required packages (install yourself after review):
#   python3 (>= 3.11), python3-venv, mosquitto, mosquitto-clients, chip-tool build
set -eu

APPLY=0
ENABLE=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --enable) ENABLE=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

REPO=$(cd "$(dirname "$0")/../.." && pwd)
PREFIX=/opt/gonogo
ETC=/etc/gonogo
STATE=/var/lib/gonogo

run() {
  if [ "$APPLY" -eq 1 ]; then
    echo "+ $*"
    "$@"
  else
    echo "[dry-run] $*"
  fi
}

if [ "$APPLY" -eq 1 ] && [ "$(id -u)" -ne 0 ]; then
  echo "run with sudo for --apply" >&2
  exit 1
fi

python3 -c 'import sys; assert sys.version_info >= (3, 11), sys.version' \
  || { echo "python3 >= 3.11 required" >&2; exit 1; }

# 1. Service account (no login shell), serial access for the nRF DK.
if ! id gonogo >/dev/null 2>&1; then
  run useradd --system --home-dir "$STATE" --shell /usr/sbin/nologin gonogo
fi
run usermod -aG dialout gonogo

# 2. Directories.
run install -d -o root -g root -m 0755 "$PREFIX"
run install -d -o root -g gonogo -m 0750 "$ETC"
run install -d -o gonogo -g gonogo -m 0750 "$STATE" "$STATE/models"

# 3. Code: copy the working tree without Git, temp files, local configs or venvs.
run rm -rf "$PREFIX/current.new"
run install -d -m 0755 "$PREFIX/current.new"
if [ "$APPLY" -eq 1 ]; then
  (cd "$REPO" && tar --exclude=.git --exclude=tmp --exclude=configs/local --exclude=.conda \
     --exclude='__pycache__' -cf - .) | (cd "$PREFIX/current.new" && tar -xf -)
else
  echo "[dry-run] copy $REPO -> $PREFIX/current.new (without .git, tmp, configs/local, .conda)"
fi
run rm -rf "$PREFIX/current.prev"
if [ -d "$PREFIX/current" ]; then
  run mv "$PREFIX/current" "$PREFIX/current.prev"   # one-step rollback
fi
run mv "$PREFIX/current.new" "$PREFIX/current"

# 4. venv (stdlib only; nothing is pip-installed).
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  run python3 -m venv "$PREFIX/venv"
fi

# 5. Config: never overwrite an existing local config or secret.
if [ ! -f "$ETC/hub.toml" ]; then
  run install -o root -g gonogo -m 0640 "$REPO/configs/rpi5/hub.example.toml" "$ETC/hub.toml"
fi
if [ ! -f "$ETC/runtime.env" ]; then
  run install -o root -g gonogo -m 0640 "$REPO/configs/rpi5/runtime.env.example" "$ETC/runtime.env"
fi

# 6. systemd units (LLM unit installed but never enabled here).
run install -m 0644 "$REPO/deploy/rpi5/systemd/gonogo-hub.service" /etc/systemd/system/gonogo-hub.service
run install -m 0644 "$REPO/deploy/rpi5/systemd/gonogo-llm.service" /etc/systemd/system/gonogo-llm.service
run systemctl daemon-reload
if [ "$ENABLE" -eq 1 ]; then
  run systemctl enable gonogo-hub.service
fi

# 7. Mosquitto drop-in (only if Mosquitto is installed; ACL/passwd are local).
if [ -d /etc/mosquitto/conf.d ]; then
  run install -m 0644 "$REPO/deploy/rpi5/mqtt/gonogo.conf" /etc/mosquitto/conf.d/gonogo.conf
  if [ ! -f /etc/mosquitto/gonogo.acl ]; then
    run install -o root -g mosquitto -m 0640 "$REPO/deploy/rpi5/mqtt/gonogo.acl.example" /etc/mosquitto/gonogo.acl
  fi
else
  echo "note: mosquitto not installed; skipped broker config"
fi

# 8. udev: only a locally completed rule (placeholders replaced) is installed.
LOCAL_RULE="$REPO/configs/local/99-gonogo-nrf.rules"
if [ -f "$LOCAL_RULE" ]; then
  if grep -q '__' "$LOCAL_RULE"; then
    echo "error: $LOCAL_RULE still has placeholders" >&2; exit 1
  fi
  run install -m 0644 "$LOCAL_RULE" /etc/udev/rules.d/99-gonogo-nrf.rules
  run udevadm control --reload-rules
else
  echo "note: no configs/local/99-gonogo-nrf.rules; nRF stays disabled (see deploy/rpi5/udev)"
fi

echo
echo "next: edit $ETC/hub.toml and $ETC/runtime.env, create MQTT users with mosquitto_passwd,"
echo "      run: sudo -u gonogo $PREFIX/venv/bin/python $PREFIX/current/scripts/rpi5/preflight.py --config $ETC/hub.toml"
[ "$APPLY" -eq 1 ] || echo "(dry run: nothing changed; re-run with --apply)"
