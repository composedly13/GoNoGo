"""Provision demo ESP MQTT identities on an already configured Pi.

Run interactively with sudo on the Pi. This script never prints passwords or
passes them as command-line arguments. It does not modify the repository.

    sudo python3 provision_esp_mqtt.py                       # ESP #1, #2 (first run)
    sudo python3 provision_esp_mqtt.py --user esp32s3-470cf8         --credentials /home/csi/gonogo/config/esp-mqtt-credentials-470cf8.txt   # ESP #3

Existing accounts and credential files are never rotated or overwritten. The
broker is reloaded (SIGHUP), so boards already connected stay connected.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
import pwd
import secrets
import shutil
import stat
import subprocess
import tempfile
from datetime import datetime, timezone


PASSWORD_FILE = Path("/etc/mosquitto/gonogo.passwd")
CREDENTIAL_FILE = Path("/home/csi/gonogo/config/esp-mqtt-credentials.txt")
ESP_USERS = ("esp32s3-457b3c", "esp32s3-4712d0")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Add ESP MQTT accounts (never rotates)")
    parser.add_argument("--user", action="append", dest="users",
                        help="device_id to add (repeatable; default: ESP #1 and #2)")
    parser.add_argument("--credentials", type=Path, default=CREDENTIAL_FILE,
                        help="new 0600 file for the plaintext passwords (must not exist)")
    args = parser.parse_args(argv)
    users = tuple(args.users or ESP_USERS)
    if any(not re.fullmatch(r"esp32s3-[0-9a-f]{6}", u) for u in users) or len(set(users)) != len(users):
        raise SystemExit("users must be distinct device ids like esp32s3-470cf8")
    credential_file = args.credentials
    if credential_file.parent != CREDENTIAL_FILE.parent:
        raise SystemExit(f"Keep credential files in {CREDENTIAL_FILE.parent}")

    if os.geteuid() != 0:
        raise SystemExit("Run this script with sudo on the Pi.")
    if not PASSWORD_FILE.is_file():
        raise SystemExit(f"Missing broker password file: {PASSWORD_FILE}")
    if credential_file.exists():
        raise SystemExit(f"Existing credential file; refusing to overwrite: {credential_file}")

    current = PASSWORD_FILE.read_bytes()
    existing = {line.split(b":", 1)[0].decode("ascii") for line in current.splitlines() if b":" in line}
    if "gonogo-hub" not in existing:
        raise SystemExit("gonogo-hub account is missing; refusing to change broker accounts.")
    already_present = set(users) & existing
    if already_present:
        raise SystemExit(f"ESP account already exists; refusing to rotate it: {sorted(already_present)}")

    config_dir = CREDENTIAL_FILE.parent
    if not config_dir.is_dir():
        raise SystemExit(f"Missing private config directory: {config_dir}")
    csi = pwd.getpwnam("csi")
    credentials = {user: secrets.token_urlsafe(24) for user in users}

    # This tmpfs file exists only long enough for Mosquitto to hash its lines.
    fd, plain_path = tempfile.mkstemp(prefix="gonogo-esp-mqtt-", dir="/dev/shm")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as plain:
            for user, password in credentials.items():
                plain.write(f"{user}:{password}\n")
        subprocess.run(["mosquitto_passwd", "-U", plain_path], check=True)
        hashed = Path(plain_path).read_bytes()
    finally:
        Path(plain_path).unlink(missing_ok=True)

    if len(hashed.splitlines()) != len(users):
        raise SystemExit("Mosquitto did not produce the expected hashed accounts.")
    old_stat = PASSWORD_FILE.stat()
    backup = PASSWORD_FILE.with_name(
        f"gonogo.passwd.backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    )
    shutil.copy2(PASSWORD_FILE, backup)
    os.chown(backup, old_stat.st_uid, old_stat.st_gid)
    os.chmod(backup, 0o600)

    # Store plaintext outside Git so it can be given to Part 1 privately.
    secret_fd = os.open(credential_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(secret_fd, "w", encoding="ascii") as secret_file:
        os.fchown(secret_file.fileno(), csi.pw_uid, csi.pw_gid)
        for user, password in credentials.items():
            secret_file.write(f"{user}={password}\n")
        secret_file.flush()
        os.fsync(secret_file.fileno())

    fd, staged_path = tempfile.mkstemp(prefix=".gonogo.passwd-", dir=PASSWORD_FILE.parent)
    try:
        with os.fdopen(fd, "wb") as staged:
            staged.write(current)
            if current and not current.endswith(b"\n"):
                staged.write(b"\n")
            staged.write(hashed)
            staged.flush()
            os.fsync(staged.fileno())
        os.chown(staged_path, old_stat.st_uid, old_stat.st_gid)
        os.chmod(staged_path, stat.S_IMODE(old_stat.st_mode))
        os.replace(staged_path, PASSWORD_FILE)
    finally:
        Path(staged_path).unlink(missing_ok=True)

    # SIGHUP re-reads password_file and acl_file without dropping connected boards.
    subprocess.run(["systemctl", "reload", "mosquitto"], check=True)
    subprocess.run(["systemctl", "is-active", "--quiet", "mosquitto"], check=True)
    print(f"ESP MQTT accounts added: {', '.join(users)}; broker reloaded.")
    print(f"Private credentials: {credential_file}")
    print(f"Previous password file backup: {backup}")
    print("Share the passwords privately. Never post them to Git or a PR.")


if __name__ == "__main__":
    main()
