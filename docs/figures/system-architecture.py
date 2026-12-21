import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from archlib import Fig, C

f = Fig(132, 80, scale=0.1)
f.title("Go/No-Go system", "Who switched the light, and should the next automated command wait?", y=76)
W = 25

# 1  Light
f.panel(2, 12, 32, 68, "1  Light", "ESP32-S3")
a = f.stack(17, 15, W, [("Matter command", "from controller A or B", "input"),
                        ("Source hook", "Fabric + CASE peer node", "prep"),
                        ("Interaction Trace", "source, command, state, seq", "store")], gap=5)
sw = f.box(17, 59, W, 8, "Wall switch", fc=C["input"], sub="recorded as LOCAL", size=11.5, subsize=9.4, weight="bold")
f.arrow(17, sw[1] - sw[3] / 2, 17, a[2][1] + a[2][3] / 2)

# 2  Hub
f.panel(35, 12, 67, 68, "2  Hub", "Raspberry Pi 5")
b = f.stack(51, 15, W + 2, [("Recorder", "SQLite, raw first", "store"),
                            ("Rule gate", "opposite source and direction", "gate"),
                            ("Safety gate", "low-risk device, recent LOCAL", "gate"),
                            ("Pause automation A", "next command only, 60 s", "out")], gap=4)

# 3  Tiny AI
f.panel(70, 37, 100, 68, "3  Tiny AI", "nRF54LM20B")
n = f.stack(85, 39.5, W, [("68 features", "last 8 interactions, USB", "prep"),
                        ("MLP on Axon NPU", "68 → 8 → 1, int8", "dense"),
                        ("p_repeat, confidence", "logged next to the decision", "out")], gap=3.2, h=3.8, size=11, subsize=9)

# 4  Hold
f.panel(70, 12, 100, 34.5, "4  Hold", "local LLM")
h = f.box(85, 21.5, W, 9, "LFM2.5-1.2B", fc=C["dense"], sub="Hold only: wait, notify or ignore", size=11.5, subsize=9.2)

# 5  Screens
f.panel(103, 12, 130, 68, "5  Screens")
o = f.box(116.5, 48, 23, 9, "Operator", fc=C["ui"], sub="Pi, SSH tunnel", size=11.5, subsize=9.4)
j = f.box(116.5, 26, 23, 9, "Judges", fc=C["ui"], sub="read-only web page", size=11.5, subsize=9.4)

# links
f.poly([(a[2][0] + W / 2, a[2][1]), (33.5, a[2][1]), (33.5, b[0][1]), (b[0][0] - (W + 2) / 2, b[0][1])])
f.text(34.4, (a[2][1] + b[0][1]) / 2, "MQTT", size=9.2, rot=90)
rg = b[1]
f.poly([(rg[0] + (W + 2) / 2, rg[1] + 1.2), (68.5, rg[1] + 1.2), (68.5, n[0][1]), (n[0][0] - W / 2, n[0][1])], ls=(0, (4, 3)))
f.poly([(rg[0] + (W + 2) / 2, rg[1] - 1.2), (69.2, rg[1] - 1.2), (69.2, h[1]), (h[0] - W / 2, h[1])])
f.poly([(b[0][0], b[0][1] - b[0][3] / 2), (b[0][0], 9.6), (101.5, 9.6), (101.5, o[1]), (o[0] - 23 / 2, o[1])], ls=(0, (2, 2)))
f.text(84, 8.4, "events, decisions", size=9.2)
f.arrow(o[0], o[1] - o[3] / 2, j[0], j[1] + j[3] / 2, ls=(0, (2, 2)))
f.text(118.3, 37, "relay", size=9.2, ha="left")

f.note(3, 5.0, "No-Go: opposite source and direction within 5 s.  Hold: 5–120 s.  The current Matter command is never blocked;"
       "  the model score does not decide the pause.", size=9.6, color="#333333")
f.note(3, 2.0, "Automations A (occupancy, dark → ON) and B (lying → OFF) run on the hub through separate Matter controllers; "
       "pressure and light sensors only feed their conditions.", size=9.6, color="#333333")
f.save(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "images", "system-architecture.png"))
