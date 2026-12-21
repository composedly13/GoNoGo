import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from archlib import Fig, C

f = Fig(112, 76, scale=0.1)
f.title("Go/No-Go repeat-risk model", "Will two automations keep switching the light against each other?", y=72)

# 1  Features (hub)
f.panel(2, 10, 36, 62, "1  Features", "hub")
a = f.stack(19, 13, 28, [
    ("Interaction history", "same device, boot and target", "input"),
    ("Last 8 interactions", "8 values each: source, direction, Δt", "prep"),
    ("4 window summaries", "alternations, sources, LOCAL, rate", "prep"),
    ("68 bytes", "q = floor(127 x + 0.5), USB frame", "prep"),
], gap=3.6, subsize=9.0)

# 2  MLP (Axon NPU)
f.panel(39, 10, 73, 62, "2  MLP", "Axon NPU, int8")
b = f.stack(56, 13, 28, [
    ("Input 68", "normalisation folded in", "light"),
    ("Dense 68 → 8", "ReLU", "dense"),
    ("Dense 8 → 1", "logit", "dense"),
], gap=6.6)

# 3  Output (board CPU, hub)
f.panel(76, 10, 110, 62, "3  Output", "CPU, hub")
c = f.stack(93, 13, 28, [
    ("Sigmoid", "on the board CPU", "light"),
    ("p_repeat, confidence", "p_q, |2 p_q − 255| in bytes", "out"),
    ("Logged with the decision", "rule and safety gates decide", "gate"),
], gap=6.6, subsize=9.0)

for s0, s1, x in ((a, b, 37.5), (b, c, 74.5)):
    t, u = s0[-1], s1[0]
    f.poly([(t[0] + t[2] / 2, t[1]), (x, t[1]), (x, u[1]), (u[0] - u[2] / 2, u[1])])

f.note(3, 5.4, "561 parameters, 2,576-byte TFLite file.  Trained on synthetic interaction histories (1,200 episodes);"
       " label: two opposing changes within the next 15 s.", size=9.8, color="#333333")
f.note(3, 2.2, "On the board: 106–124 µs per inference; 947 of 947 held-out inputs give the same p_q as TFLite on a PC.",
       size=9.8, color="#333333")
f.save(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "images", "model-architecture.png"))
