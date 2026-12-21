"""Data figures of the README (docs/images/*.png).

    python docs/figures/data_figures.py --data model/data/handoff68_n5_draft_v2

--data is the output of `python -m handoff68 prepare` (see model/README.md); it gives the labels and
families of the held-out samples. Everything else comes from files in the repository or, for the
hardware runs, from values recorded in experiments/registry.csv and the Pi journal.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/images"
sys.path.insert(0, str(ROOT / "model/examples"))

INK, INK2, MUTED, GRID = "#191919", "#555555", "#8a8a8a", "#e3e3e3"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"          # categorical slots 1-3
GOOD, WARN, CRIT = "#0aac23", "#fbb315", "#dc3c3d"             # status: Go, Hold, No-Go
SEQ = ["#ffffff", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#0f4a96"]
SRC = {"LOCAL": AQUA, "A": BLUE, "B": ORANGE}
STATUS = {"Go": GOOD, "Hold": WARN, "No-Go": CRIT}

plt.rcParams.update({
    "font.family": "Inter", "font.size": 11, "text.color": INK, "axes.labelcolor": INK2,
    "axes.edgecolor": GRID, "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
    "axes.spines.right": False, "axes.titleweight": "bold", "axes.titlesize": 13, "axes.titlelocation": "left",
})


def save(fig, name):
    fig.savefig(OUT / name, dpi=170, facecolor="white", bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)
    print("wrote", OUT / name)


# --------------------------------------------------------------------------- 68 features of scene B
def features_scene_b():
    doc = json.loads((ROOT / "docs/handoff/examples/nrf54-features-scene-b.json").read_text())
    f = doc["features"]
    cols = ["LOCAL", "CASE", "GROUP", "same source\nas before", "ON", "OFF", "state\nchanged", "log Δt"]
    rows = [f"slot {i}" for i in range(8)]
    names = {5: "LOCAL OFF", 6: "A ON  +1.5 s", 7: "B OFF  +1.5 s (now)"}
    summary = ["source\nalternations", "distinct CASE\nsources", "since last\nLOCAL", "interactions\nin 30 s"]
    from matplotlib.colors import LinearSegmentedColormap
    cmap = LinearSegmentedColormap.from_list("blue", SEQ)

    fig = plt.figure(figsize=(10.4, 6.3))
    ax = fig.add_axes([0.21, 0.30, 0.66, 0.52])
    grid = [[f[8 * i + j] for j in range(8)] for i in range(8)]
    ax.imshow(grid, cmap=cmap, vmin=0, vmax=127, aspect="auto")
    for i in range(8):
        for j in range(8):
            v = grid[i][j]
            ax.text(j, i, str(v), ha="center", va="center", fontsize=10.5,
                    color="white" if v > 80 else (INK if v else "#b5b5b5"))
    ax.set_xticks(range(8), cols, fontsize=9.6)
    ax.xaxis.tick_top()
    ax.set_yticks(range(8), [f"{r}   {names.get(i, 'empty (zero padding)' if i < 5 else '')}" for i, r in enumerate(rows)],
                  fontsize=10)
    ax.set_xticks([x - 0.5 for x in range(1, 8)], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, 8)], minor=True)
    ax.grid(which="minor", color="white", linewidth=2)
    ax.tick_params(which="both", length=0)
    for s in ax.spines.values():
        s.set_visible(False)

    ax2 = fig.add_axes([0.21, 0.08, 0.33, 0.10])
    vals = [f[64:68]]
    ax2.imshow(vals, cmap=cmap, vmin=0, vmax=127, aspect="auto")
    for j, v in enumerate(f[64:68]):
        ax2.text(j, 0, str(v), ha="center", va="center", fontsize=10.5, color="white" if v > 80 else INK)
    ax2.set_xticks(range(4), summary, fontsize=9.2)
    ax2.set_yticks([0], ["window"], fontsize=10)
    ax2.set_xticks([x - 0.5 for x in range(1, 4)], minor=True)
    ax2.grid(which="minor", axis="x", color="white", linewidth=2)
    ax2.tick_params(which="both", length=0)
    for s in ax2.spines.values():
        s.set_visible(False)

    fig.text(0.02, 0.975, "The 68 bytes the hub sends to the board (scene B)", fontsize=14, fontweight="bold", va="top")
    fig.text(0.02, 0.935, "Each value is 0–127 (q = floor(127 x + 0.5)); slots 0–4 are empty because only three "
             "interactions happened.", fontsize=10.5, color=INK2, va="top")
    fig.text(0.58, 0.13, "Score on the board and on a PC: p_q = 157 / 255\n(p_repeat 0.62, above the 0.23 "
             "threshold)", fontsize=10.5, color=INK, va="center")
    save(fig, "features-scene-b.png")


# --------------------------------------------------------------------------- one real scene C run
def scene_timeline():
    # Pi journal events-20261010.jsonl, episode f9c4857a (EXP-2026-10-10-pi-scene-c-04); t = 0 at the wall switch
    t0 = 35979.536
    tr = [(35979.536 - t0, "LOCAL", "OFF", "Go"), (35983.473 - t0, "A", "ON", "Go"),
          (36002.623 - t0, "B", "OFF", "Hold"), (36006.426 - t0, "A", "ON", "No-Go"),
          (36010.064 - t0, "B", "OFF", "No-Go")]
    llm = (36002.639 - t0, 36003.960 - t0)
    pause_from = 36006.441 - t0
    lying = (35999.054 - t0, 36024.441 - t0)
    dark = [(35979.903 - t0, 35983.690 - t0), (36002.891 - t0, 36006.492 - t0), (36010.286 - t0, 48.0)]
    tmax = 48.0

    fig, ax = plt.subplots(figsize=(11.5, 5.6))
    lanes = {"Light": 6.0, "Command": 4.9, "Decision": 3.9, "Hold LLM": 3.0, "Automation A": 2.2,
             "Lying (pressure)": 1.3, "Dark (lux)": 0.6}
    for name, y in lanes.items():
        ax.text(-1.2, y, name, ha="right", va="center", fontsize=11, fontweight="bold" if y > 2 else "normal",
                color=INK if y > 1 else INK2)
        ax.axhline(y - 0.45, color=GRID, lw=1, zorder=0)
    for s, *_ in tr:
        ax.axvline(s, ymin=0.33, ymax=0.97, color="#cfcfcf", lw=1, ls=(0, (3, 4)), zorder=0)

    # light state
    xs, ys, state = [0], [6.25], 6.25
    for s, _, cmd, _ in tr:
        ny = 6.25 if cmd == "ON" else 5.75
        xs += [s, s]
        ys += [state, ny]
        state = ny
    xs.append(tmax)
    ys.append(state)
    ax.plot(xs, ys, color=INK, lw=2.2, solid_joinstyle="miter")
    ax.text(tmax + 0.4, 6.25, "on", va="center", fontsize=9.5, color=INK2)
    ax.text(tmax + 0.4, 5.75, "off", va="center", fontsize=9.5, color=INK2)

    # commands and decisions
    for s, src, cmd, d in tr:
        ax.scatter([s], [4.9], s=130, color=SRC[src], edgecolor="white", linewidth=2, zorder=3)
        ax.text(s, 4.48, f"{src} {cmd}", ha="center", va="center", fontsize=10, fontweight="bold")
        w = {"Go": 2.1, "Hold": 2.6, "No-Go": 3.2}[d]
        ax.add_patch(FancyBboxPatch((s - w / 2, 3.7), w, 0.42, boxstyle="round,pad=0,rounding_size=0.2",
                                    fc="white", ec=STATUS[d], lw=1.8, zorder=3))
        ax.scatter([s - w / 2 + 0.42], [3.91], s=22, color=STATUS[d], zorder=4)
        ax.text(s - w / 2 + 0.75, 3.91, d, ha="left", va="center", fontsize=10, fontweight="bold", zorder=4)
    for a, b, label in ((1, 2, "19.2 s → Hold (5–120 s)"), (2, 3, "3.8 s"), (3, 4, "3.6 s")):
        xa, xb = tr[a][0] + 0.5, tr[b][0] - 0.5
        ax.annotate("", (xb, 5.25), (xa, 5.25), arrowprops=dict(arrowstyle="<->", color=INK2, lw=1.1))
        ax.text((xa + xb) / 2, 5.38, label, ha="center", va="bottom", fontsize=9.5, color=INK2)

    # LLM, pause, conditions
    ax.barh(3.0, llm[1] - llm[0], left=llm[0], height=0.36, color=INK2)
    ax.text(llm[1] + 0.5, 3.0, "answered wait in 1.29 s (allowed: wait, notify, ignore)", va="center", fontsize=10)
    ax.barh(2.2, tmax - pause_from, left=pause_from, height=0.36, color=CRIT, alpha=0.22)
    ax.plot([pause_from, pause_from], [2.02, 2.38], color=CRIT, lw=2.5)
    ax.text(pause_from + 0.5, 2.2, "next command paused 60 s, 3 ms after No-Go", va="center", fontsize=10,
            fontweight="bold")
    ax.text(0.4, 2.2, "running", va="center", fontsize=10, color=INK2)
    ax.barh(1.3, lying[1] - lying[0], left=lying[0], height=0.3, color=ORANGE, alpha=0.35)
    ax.text(lying[0] - 0.5, 1.3, "doll on the sensor (peak 2246 ≥ 590) → B", va="center", ha="right", fontsize=9.5,
            color=INK2)
    for a, b in dark:
        ax.barh(0.6, b - a, left=a, height=0.3, color=BLUE, alpha=0.3)
    ax.text(lying[0] - 0.5, 0.6, "≤ 270 lux → A", va="center", ha="right", fontsize=9.5, color=INK2)

    ax.set_xlim(-1.6, tmax + 2)
    ax.set_ylim(0.1, 6.6)
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)
    ax.set_xticks(range(0, 49, 5))
    ax.set_xlabel("seconds after the wall switch")
    handles = [plt.Line2D([], [], marker="o", ls="", color=c, markersize=9, label=l)
               for l, c in (("LOCAL (wall switch)", AQUA), ("controller A, Fabric A", BLUE),
                            ("controller B, Fabric B", ORANGE))]
    ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(-0.13, -0.13), ncol=3, frameon=False, fontsize=10)
    fig.text(0.01, 1.04, "One scene C run on the hardware: Go → Hold → No-Go, one LLM call", fontsize=14,
             fontweight="bold")
    fig.text(0.01, 0.995, "Pi journal, 10 Oct 2026 (EXP-2026-10-10-pi-scene-c-04). The doll went on early, so the "
             "A→B gap was 19.2 s instead of the 35–45 s planned.", fontsize=10.5, color=INK2)
    save(fig, "scene-c-timeline.png")


# --------------------------------------------------------------------------- live latencies from the registry
def live_latencies():
    hold = [(1.279, "pi-live-01"), (1.277, "pi-scene-c-01"), (1.577, "pi-scene-c-01, after the pause"),
            (1.311, "pi-scene-c-03"), (1.287, "pi-scene-c-04"), (1.284, "pi-unified-01")]
    pause = [(10.18, "pi-scene-b-01"), (9.884, "pi-scene-c-01"), (3.0, "pi-scene-c-03"), (3.34, "pi-scene-c-04"),
             (7.273, "pi-unified-01")]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 3.3), gridspec_kw={"wspace": 0.35})
    for ax, data, lim, unit, title, sub, xmax in (
            (a1, hold, 2.5, "s", "Hold: local LLM answer", "every Hold with the real light and sensors; deadline 2.5 s", 3.0),
            (a2, pause, None, "ms", "No-Go: pause of A applied", "every automatic pause with the real light and sensors", 12.0)):
        ys = list(range(len(data)))
        ax.scatter([v for v, _ in data], ys, s=70, color=BLUE, edgecolor="white", linewidth=1.5, zorder=3)
        ax.set_yticks(ys, [n for _, n in data], fontsize=9.5)
        ax.invert_yaxis()
        for (v, _), y in zip(data, ys):
            ax.text(v + xmax * 0.02, y, f"{v:g} {unit}", va="center", fontsize=9.5, color=INK)
        if lim:
            ax.axvline(lim, color=CRIT, lw=1.4, ls=(0, (4, 3)))
            ax.text(lim + xmax * 0.015, len(data) - 0.75, "deadline", color=CRIT, fontsize=9.5, ha="left")
        ax.set_xlim(0, xmax)
        ax.set_xlabel(unit)
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", length=0)
        ax.set_title(f"{title}\n", pad=4)
        ax.text(0, 1.04, sub, transform=ax.transAxes, fontsize=9.8, color=INK2)
    save(fig, "live-latencies.png")


# --------------------------------------------------------------------------- deployed model on held-out data
def held_out(data: Path):
    from score_vector import MODEL, THRESHOLD, load_interpreter, score

    samples = [json.loads(line) for line in open(data / "samples.jsonl", encoding="utf-8")]
    test = [s for s in samples if s["split"] == "test"]
    board = json.loads((ROOT / "firmware/nrf54lm20_dk/axon_n5/contract-v1-heldout-validation.json").read_text())
    results = board["results"]
    assert len(results) == len(test)
    interpreter = load_interpreter(MODEL)
    for s, r in zip(test, results):
        assert score(interpreter, s["q"])[1] == r["nordic_p_q"]

    # scores on the board by label, and inference time
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11.5, 3.8), gridspec_kw={"width_ratios": [1.6, 1], "wspace": 0.28})
    cut = 58  # p_q equivalent of the validation threshold
    bins = list(range(0, 262, 8))
    neg = [r["nordic_p_q"] for s, r in zip(test, results) if s["label"] == 0]
    pos = [r["nordic_p_q"] for s, r in zip(test, results) if s["label"] == 1]
    a1.hist([neg, pos], bins=bins, color=[BLUE, ORANGE], edgecolor="white", lw=0.8, rwidth=0.95,
            label=[f"no repeat followed ({len(neg)})", f"repeat followed ({len(pos)})"])
    a1.axvline(cut, color=INK, lw=1.2, ls=(0, (4, 3)))
    a1.text(cut + 3, a1.get_ylim()[1] * 0.92, "threshold (p_q 58)", fontsize=9.5)
    a1.set_xlabel("p_q returned by the board (p_repeat × 255)")
    a1.set_ylabel("held-out samples")
    a1.legend(frameon=False, fontsize=9.8, loc="upper right")
    a1.set_title("Scores from the nRF54LM20B, 762 labelled held-out samples\n", pad=4)
    a1.text(0, 1.04, "same score as TFLite on a PC for 947 of 947 inputs", transform=a1.transAxes, fontsize=9.8,
            color=INK2)
    us = [r["infer_us"] for r in results]
    a2.hist(us, bins=range(min(us), max(us) + 2), color=BLUE, edgecolor="white", lw=1)
    a2.set_xlabel("µs per inference on the Axon NPU")
    a2.set_ylabel("requests")
    a2.set_title("Inference time\n", pad=4)
    a2.text(0, 1.04, f"{len(us)} requests, {min(us)}–{max(us)} µs, mean {sum(us) / len(us):.0f} µs",
            transform=a2.transAxes, fontsize=9.8, color=INK2)
    for ax in (a1, a2):
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
    save(fig, "board-scores.png")

    # errors by situation family
    agg = defaultdict(lambda: [0, 0, 0, 0])  # repeats, missed, no-repeat, false alarms
    for s in test:
        if s["label"] is None:
            continue
        hit = score(interpreter, s["q"])[0] >= THRESHOLD
        a = agg[s["family"]]
        if s["label"] == 1:
            a[0] += 1
            a[1] += not hit
        else:
            a[2] += 1
            a[3] += hit
    names = {"delayed_opposing_pair": "opposing pair, long gap", "opposing_pair": "opposing pair",
             "truncated_loop": "record ends early", "single_on": "one ON after the switch",
             "single_controller_toggle": "one controller toggling", "slow_opposition": "slow opposition",
             "repeated_same_command": "same command repeated", "local_interrupt": "user interrupts",
             "local_toggle": "user toggling"}
    order = sorted(agg, key=lambda k: -(agg[k][0] + agg[k][2]))
    order = sorted(order, key=lambda k: -(agg[k][1] + agg[k][3]) / max(1, agg[k][0] + agg[k][2]))
    fig, ax = plt.subplots(figsize=(11.5, 4.4))
    for y, k in enumerate(order):
        rep, miss, nor, fa = agg[k]
        n = rep + nor
        ax.barh(y, n - miss - fa, color="#d9d9d9", height=0.62, edgecolor="white", lw=2)
        ax.barh(y, miss, left=n - miss - fa, color=ORANGE, height=0.62, edgecolor="white", lw=2)
        ax.barh(y, fa, left=n - fa, color=BLUE, height=0.62, edgecolor="white", lw=2)
        parts = [f"{miss} missed" if miss else "", f"{fa} false alarms" if fa else ""]
        ax.text(n + 2, y, f"{n} samples   " + "   ".join(p for p in parts if p), va="center", fontsize=9.8)
    ax.set_yticks(range(len(order)), [names[k] for k in order])
    ax.invert_yaxis()
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_xlim(0, 210)
    ax.set_xlabel("labelled held-out samples")
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c, label=l) for l, c in
               (("correct", "#d9d9d9"), ("repeat missed", ORANGE), ("false alarm", BLUE))]
    ax.legend(handles=handles, frameon=False, ncol=3, fontsize=9.8, loc="lower right")
    ax.set_title("Where the deployed model errs: held-out samples by situation\n", pad=4)
    ax.text(0, 1.02, "In the two pair situations the same past is followed by different futures by design, so part of "
            "their errors cannot be avoided.", transform=ax.transAxes, fontsize=9.8, color=INK2)
    save(fig, "errors-by-situation.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    features_scene_b()
    scene_timeline()
    live_latencies()
    held_out(args.data)


if __name__ == "__main__":
    main()
