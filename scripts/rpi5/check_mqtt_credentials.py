"""Check the Pi's three MQTT logins without printing or publishing secrets."""

from __future__ import annotations

from pathlib import Path
import secrets
import socket


ESP_CREDENTIALS = Path("/home/csi/gonogo/config/esp-mqtt-credentials.txt")
HUB_PASSWORD = Path("/home/csi/gonogo/config/mqtt-hub.pw")
EXPECTED_ESP_USERS = {"esp32s3-457b3c", "esp32s3-4712d0"}


def _field(value: str) -> bytes:
    encoded = value.encode("utf-8")
    return len(encoded).to_bytes(2, "big") + encoded


def _remaining_length(length: int) -> bytes:
    result = bytearray()
    while True:
        digit = length % 128
        length //= 128
        result.append(digit | (0x80 if length else 0))
        if not length:
            return bytes(result)


def _receive_exactly(sock: socket.socket, length: int) -> bytes:
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise RuntimeError("Broker closed the connection before CONNACK.")
        data.extend(chunk)
    return bytes(data)


def check_login(username: str, password: str) -> None:
    client_id = f"gonogo-auth-check-{secrets.token_hex(4)}"
    variable = b"\x00\x04MQTT\x04\xc2\x00\x0a"
    payload = _field(client_id) + _field(username) + _field(password)
    packet = b"\x10" + _remaining_length(len(variable) + len(payload)) + variable + payload
    with socket.create_connection(("127.0.0.1", 1883), timeout=3) as sock:
        sock.settimeout(3)
        sock.sendall(packet)
        reply = _receive_exactly(sock, 4)
        if reply != b"\x20\x02\x00\x00":
            raise RuntimeError(f"Broker rejected {username}: CONNACK {reply.hex()}")
        sock.sendall(b"\xe0\x00")


def main() -> None:
    credentials = {}
    for line in ESP_CREDENTIALS.read_text(encoding="ascii").splitlines():
        username, password = line.split("=", 1)
        credentials[username] = password
    if set(credentials) != EXPECTED_ESP_USERS:
        raise SystemExit("Unexpected ESP account list; refusing to test unknown credentials.")
    credentials["gonogo-hub"] = HUB_PASSWORD.read_text(encoding="ascii").strip()
    for username, password in credentials.items():
        check_login(username, password)
        print(f"{username}: MQTT authentication OK")


if __name__ == "__main__":
    main()
