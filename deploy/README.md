# Deployment

| Path | Content |
|---|---|
| `rpi5/systemd/gonogo-hub.service` | hub (`serve --config`), non-root `gonogo` user in `dialout`, after Mosquitto, restart on failure |
| `rpi5/systemd/gonogo-llm.service` | llama-server on loopback 8080: LFM2.5 Q4_K_M, 4 threads, context 1024, 1 slot, 32 output tokens, mlock, flash attention, saved prompt prefix in `/run/gonogo-llm` |
| `rpi5/mqtt/gonogo.conf` | Mosquitto on 1883, no anonymous access, password and ACL files |
| `rpi5/mqtt/gonogo.acl.example` | the hub reads everything; each ESP32 publishes only under its own `device_id` |
| `rpi5/udev/99-gonogo-nrf.rules.example` | stable name `/dev/gonogo-nrf` for the DK's application UART (fill in the J-Link serial and interface) |
| `vercel-judge/` | read-only page for the judges: static HTML and two serverless functions with Redis (latest state, 20 s expiry) |

The hub runs natively on Raspberry Pi OS (Debian 13), without Docker. [scripts/rpi5/install.sh](../scripts/rpi5/install.sh)
installs to `/opt/gonogo`, `/etc/gonogo` and `/var/lib/gonogo`; `install_home.sh` renders the same units for a
`~/gonogo` layout, which the demo Pi used. Both run as a dry run unless `--apply` is given and never start services.
The llama-server binary, the model file, chip-tool, Fabric storage and passwords are not part of the repository.

MQTT: traces QoS 1 without retain; status every 10 s, QoS 1, retained, with a last will; pressure and lux every 200 ms,
QoS 0. Port 1883 is authenticated but not encrypted, so it stays inside the LAN. A device account does not stand in for
the authenticated Matter source.

The judges' page receives a reduced state from `scripts/rpi5/judge_relay.py` on the operator's laptop, which reads the
hub's event stream through the SSH tunnel and posts it with `JUDGE_INGEST_TOKEN`. The page shows Go in green, Hold in
yellow and No-Go in red, the reasons, a timeline, the Nordic score, LLM calls and actions on A. It has no control path
to the hub; a state older than 5 s (by the relay's publish time) is shown as disconnected.
