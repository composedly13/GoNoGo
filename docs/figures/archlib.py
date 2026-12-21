"""Small helper for block-style architecture figures (bottom-to-top flow, side annotations)."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch  # noqa: E402

INK = "#111111"
GREY = "#444444"
LINE = "#1a1a1a"
FONT = "Inter"

# Block colours by role (pastel fills, dark outlines), shared by every figure
C = {
    "input": "#f9d6d5",     # sensor data, raw input
    "prep": "#fdf0b4",      # pre-processing, features, windows
    "conv": "#fbd9b0",      # convolution, grouping, change measures
    "seq": "#cde5f6",       # recurrent / sequence, regression
    "light": "#ffffff",     # pooling, dropout, reshape
    "dense": "#ddd8f1",     # dense / linear layers
    "out": "#d4ecce",       # class probabilities, outputs
    "gate": "#f6c5c0",      # decisions, gates, alerts
    "store": "#fdf0b4",     # queues, databases
    "svc": "#cde5f6",       # servers
    "ui": "#d4ecce",        # user-facing screens
    "ext": "#ececec",       # external sources
    "group": "#f1f1f1",     # container fill
}


class Fig:
    def __init__(self, w=100, h=140, scale=0.105):
        self.w, self.h = w, h
        self.fig = plt.figure(figsize=(w * scale, h * scale))
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, w)
        self.ax.set_ylim(0, h)
        self.ax.axis("off")

    # ------------------------------------------------------------------ shapes
    def box(self, cx, cy, w, h, text, fc="#ffffff", ec=LINE, lw=1.7, size=10.5, weight="normal",
            color=INK, r=0.9, ls="-", z=3, sub=None, subsize=8.5):
        p = FancyBboxPatch((cx - w / 2, cy - h / 2), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                           fc=fc, ec=ec, lw=lw, ls=ls, zorder=z)
        self.ax.add_patch(p)
        if sub:
            self.ax.text(cx, cy + h * 0.14, text, ha="center", va="center", fontsize=size, color=color,
                         fontweight=weight, family=FONT, zorder=z + 1)
            self.ax.text(cx, cy - h * 0.22, sub, ha="center", va="center", fontsize=subsize, color=GREY,
                         family=FONT, zorder=z + 1)
        else:
            self.ax.text(cx, cy, text, ha="center", va="center", fontsize=size, color=color,
                         fontweight=weight, family=FONT, zorder=z + 1, linespacing=1.25)
        return (cx, cy, w, h)

    def container(self, x0, y0, x1, y1, fc=None, ec=LINE, label=None, label_side="left", repeat=None, r=1.8, z=1):
        fc = C["group"] if fc is None else fc
        p = FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle=f"round,pad=0,rounding_size={r}",
                           fc=fc, ec=ec, lw=1.8, zorder=z)
        self.ax.add_patch(p)
        if repeat:
            self.ax.text(x1 + 1.2, (y0 + y1) / 2, repeat, ha="left", va="center", fontsize=15,
                         fontweight="bold", color=ec, family=FONT)
        if label:
            if label_side == "top":
                self.ax.text((x0 + x1) / 2, y1 - 2.2, label, ha="center", va="center", fontsize=10.5,
                             fontweight="bold", color=ec, family=FONT, zorder=z + 1)
            else:
                self.ax.text(x0 + 1.6, y1 - 2.2, label, ha="left", va="center", fontsize=10.5,
                             fontweight="bold", color=ec, family=FONT, zorder=z + 1)

    def dashed(self, x0, y0, x1, y1, ec=GREY, title=None):
        p = FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=1.5",
                           fc="#fbfbfc", ec=ec, lw=1.1, ls=(0, (4, 3)), zorder=1)
        self.ax.add_patch(p)
        if title:
            self.ax.text(x0 + 1.4, y1 - 1.9, title, ha="left", va="center", fontsize=9.5, fontweight="bold",
                         color=INK, family=FONT, zorder=2)

    # ------------------------------------------------------------------ connectors
    def arrow(self, x0, y0, x1, y1, color=LINE, lw=1.7, style="-|>", ls="-", z=2, rad=0.0):
        a = FancyArrowPatch((x0, y0), (x1, y1), arrowstyle=style, mutation_scale=14, color=color, lw=lw,
                            ls=ls, zorder=z, connectionstyle=f"arc3,rad={rad}", shrinkA=0, shrinkB=0)
        self.ax.add_patch(a)

    def up(self, b0, b1, **kw):
        """Arrow from the top of box b0 to the bottom of box b1 (both (cx, cy, w, h))."""
        self.arrow(b0[0], b0[1] + b0[3] / 2, b1[0], b1[1] - b1[3] / 2, **kw)

    def poly(self, pts, color=LINE, lw=1.7, ls="-", arrow=True, z=2):
        xs, ys = zip(*pts)
        if arrow:
            if len(pts) > 2:
                self.ax.plot(xs[:-1], ys[:-1], color=color, lw=lw, ls=ls, zorder=z, solid_capstyle="round")
            self.arrow(xs[-2], ys[-2], xs[-1], ys[-1], color=color, lw=lw, ls=ls, z=z)
        else:
            self.ax.plot(xs, ys, color=color, lw=lw, ls=ls, zorder=z, solid_capstyle="round")

    # ------------------------------------------------------------------ text
    def note(self, x, y, text, to=None, size=9.2, color=GREY, ha="left", va="center", weight="normal"):
        self.ax.text(x, y, text, ha=ha, va=va, fontsize=size, color=color, family=FONT, linespacing=1.3,
                     fontweight=weight, zorder=5)
        if to is not None:
            sx = x - 0.6 if ha == "left" else x + 0.6
            self.ax.plot([sx, to[0]], [y, to[1]], color="#9a9a9a", lw=1.0, zorder=1)

    def text(self, x, y, s, size=10, color=INK, weight="normal", ha="center", va="center", style="normal", rot=0):
        self.ax.text(x, y, s, ha=ha, va=va, fontsize=size, color=color, fontweight=weight, family=FONT,
                     style=style, linespacing=1.3, zorder=5, rotation=rot)

    def title(self, s, sub=None, y=None):
        y = self.h - 4 if y is None else y
        self.text(self.w / 2, y, s, size=17, weight="bold")
        if sub:
            self.text(self.w / 2, y - 3.6, sub, size=10.5, color=GREY)

    def save(self, path, dpi=170):
        self.fig.savefig(path, dpi=dpi, facecolor="white")
        plt.close(self.fig)


def _rot_text(ax, cx, cy, title, sub, size, subsize, color, weight, z):
    if sub:
        ax.text(cx - 0.9, cy, title, ha="center", va="center", fontsize=size, color=color, rotation=90,
                fontweight=weight, family=FONT, zorder=z)
        ax.text(cx + 1.6, cy, sub, ha="center", va="center", fontsize=subsize, color=GREY, rotation=90,
                family=FONT, zorder=z, linespacing=1.2)
    else:
        ax.text(cx, cy, title, ha="center", va="center", fontsize=size, color=color, rotation=90,
                fontweight=weight, family=FONT, zorder=z)


def bar(self, cx, cy, w, h, title, sub=None, fc="#ffffff", ec=LINE, size=9.5, subsize=7.8, weight="normal",
        color=INK, r=0.8, z=3):
    """Tall, narrow layer block with rotated text (for left-to-right flows)."""
    p = FancyBboxPatch((cx - w / 2, cy - h / 2), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                       fc=fc, ec=ec, lw=1.7, zorder=z)
    self.ax.add_patch(p)
    _rot_text(self.ax, cx, cy, title, sub, size, subsize, color, weight, z + 1)
    return (cx, cy, w, h)


def right(self, b0, b1, **kw):
    """Arrow from the right edge of box b0 to the left edge of box b1 at b0's height."""
    self.arrow(b0[0] + b0[2] / 2, b0[1], b1[0] - b1[2] / 2, b0[1], **kw)


def down(self, b0, b1, **kw):
    self.arrow(b0[0], b0[1] - b0[3] / 2, b1[0], b1[1] + b1[3] / 2, **kw)


def vnote(self, x, y, text, to, size=8.6, va="bottom"):
    """Note above (va='bottom') or below (va='top') a box, with a vertical leader."""
    self.ax.text(x, y, text, ha="center", va=va, fontsize=size, color=GREY, family=FONT, linespacing=1.3, zorder=5)
    y0 = y - 0.6 if va == "bottom" else y + 0.6
    self.ax.plot([to[0], to[0]], [y0, to[1]], color="#9a9a9a", lw=1.0, zorder=1)


Fig.bar = bar
Fig.right = right
Fig.down = down
Fig.vnote = vnote


def panel(self, x0, y0, x1, y1, title, sub=None):
    """Stage panel: grey rounded box with a bold title strip at the top."""
    self.container(x0, y0, x1, y1)
    self.ax.text(x0 + 1.6, y1 - 2.6, title, ha="left", va="center", fontsize=12.5, fontweight="bold",
                 color=INK, family=FONT, zorder=2)
    if sub:
        self.ax.text(x1 - 1.6, y1 - 2.6, sub, ha="right", va="center", fontsize=11, fontweight="bold",
                     color=INK, family=FONT, zorder=2)


def stack(self, cx, y0, w, items, h=5.2, gap=2.6, size=11.5, subsize=9.6):
    """Bottom-to-top stack of boxes joined by arrows. items: (title, sub, colour). Returns the boxes."""
    out, prev = [], None
    for i, (t, s_, c) in enumerate(items):
        hh = h + (2.0 if s_ else 0)
        y = y0 + hh / 2 if prev is None else prev[1] + prev[3] / 2 + gap + hh / 2
        b = self.box(cx, y, w, hh, t, fc=C[c], sub=s_, size=size, subsize=subsize, weight="bold" if c in ("input", "out", "gate") else "normal")
        if prev is not None:
            self.up(prev, b)
        out.append(b)
        prev = b
    return out


Fig.panel = panel
Fig.stack = stack
