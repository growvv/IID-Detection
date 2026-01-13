from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _load_font(size: int = 16) -> ImageFont.ImageFont:
    for candidate in (
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Arial.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


@dataclass(frozen=True)
class PlotStyle:
    bg: tuple[int, int, int] = (8, 12, 24)
    fg: tuple[int, int, int] = (240, 242, 246)
    muted: tuple[int, int, int] = (170, 176, 190)
    grid: tuple[int, int, int] = (70, 78, 96)
    bar: tuple[int, int, int] = (59, 130, 246)
    bar2: tuple[int, int, int] = (34, 197, 94)
    warn: tuple[int, int, int] = (234, 179, 8)


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def bar_chart(
    *,
    labels: list[str],
    values: list[float],
    title: str,
    ylabel: str,
    out_path: Path,
    width: int = 1200,
    height: int = 640,
    max_bars: int = 20,
    style: PlotStyle = PlotStyle(),
) -> None:
    if len(labels) != len(values):
        raise ValueError("labels and values length mismatch")
    if not labels:
        labels = ["(empty)"]
        values = [0.0]

    items = list(zip(labels, values))
    items.sort(key=lambda x: x[1], reverse=True)
    items = items[: max_bars]

    font_title = _load_font(24)
    font = _load_font(14)
    font_small = _load_font(12)

    img = Image.new("RGB", (width, height), style.bg)
    draw = ImageDraw.Draw(img)

    pad = 24
    top = pad + 28
    left = pad + 60
    right = width - pad
    bottom = height - pad - 60

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, height - pad - 20), ylabel, fill=style.muted, font=font_small)

    max_val = max(values) if any(v > 0 for v in values) else 1.0
    max_val = float(max_val)

    # Grid lines
    for i in range(6):
        y = top + int((bottom - top) * i / 5)
        draw.line([(left, y), (right, y)], fill=style.grid, width=1)
        v = max_val * (1 - i / 5)
        draw.text((pad, y - 8), f"{v:.1f}", fill=style.muted, font=font_small)

    n = len(items)
    if n == 0:
        img.save(out_path)
        return

    chart_w = right - left
    bar_w = max(6, int(chart_w / max(n * 1.6, 1)))
    gap = max(4, int(bar_w * 0.4))
    total_w = n * bar_w + (n - 1) * gap
    start_x = left + max(0, (chart_w - total_w) // 2)

    for i, (lab, val) in enumerate(items):
        x1 = start_x + i * (bar_w + gap)
        x2 = x1 + bar_w
        h = int((bottom - top) * (float(val) / max_val)) if max_val > 0 else 0
        y1 = bottom - h
        draw.rectangle([x1, y1, x2, bottom], fill=style.bar)
        draw.text((x1, y1 - 16), f"{val:.2f}", fill=style.fg, font=font_small)

        # Rotate-ish label by stacking or truncation
        label = lab
        if len(label) > 16:
            label = label[:15] + "…"
        draw.text((x1 - 2, bottom + 6), label, fill=style.muted, font=font, anchor="la")

    _ensure_parent(out_path)
    img.save(out_path)


def histogram(
    *,
    values: list[float],
    bins: int,
    title: str,
    xlabel: str,
    out_path: Path,
    width: int = 1200,
    height: int = 640,
    style: PlotStyle = PlotStyle(),
) -> None:
    font_title = _load_font(24)
    font = _load_font(14)
    font_small = _load_font(12)

    img = Image.new("RGB", (width, height), style.bg)
    draw = ImageDraw.Draw(img)

    pad = 24
    top = pad + 28
    left = pad + 60
    right = width - pad
    bottom = height - pad - 60

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, height - pad - 20), xlabel, fill=style.muted, font=font_small)

    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not vals:
        draw.text((pad, top + 20), "(no data)", fill=style.muted, font=font)
        _ensure_parent(out_path)
        img.save(out_path)
        return

    lo = min(vals)
    hi = max(vals)
    if lo == hi:
        lo = 0.0
        hi = hi * 1.1 + 1e-6

    bins = max(2, int(bins))
    counts = [0] * bins
    for v in vals:
        t = (v - lo) / (hi - lo)
        idx = int(t * bins)
        idx = max(0, min(bins - 1, idx))
        counts[idx] += 1

    max_c = max(counts) if counts else 1

    # Grid and y labels (counts)
    for i in range(6):
        y = top + int((bottom - top) * i / 5)
        draw.line([(left, y), (right, y)], fill=style.grid, width=1)
        c = int(max_c * (1 - i / 5))
        draw.text((pad, y - 8), f"{c}", fill=style.muted, font=font_small)

    chart_w = right - left
    bar_w = max(6, int(chart_w / (bins * 1.2)))
    gap = max(2, int(bar_w * 0.2))
    total_w = bins * bar_w + (bins - 1) * gap
    start_x = left + max(0, (chart_w - total_w) // 2)

    for i, c in enumerate(counts):
        x1 = start_x + i * (bar_w + gap)
        x2 = x1 + bar_w
        h = int((bottom - top) * (c / max_c)) if max_c > 0 else 0
        y1 = bottom - h
        draw.rectangle([x1, y1, x2, bottom], fill=style.bar2)

    # x ticks: lo/mid/hi
    def x_label(v: float) -> str:
        if abs(v) >= 10:
            return f"{v:.0f}"
        if abs(v) >= 1:
            return f"{v:.1f}"
        return f"{v:.2f}"

    draw.text((left, bottom + 6), x_label(lo), fill=style.muted, font=font_small)
    draw.text((left + (right - left) // 2, bottom + 6), x_label((lo + hi) / 2), fill=style.muted, font=font_small, anchor="ma")
    draw.text((right, bottom + 6), x_label(hi), fill=style.muted, font=font_small, anchor="ra")

    _ensure_parent(out_path)
    img.save(out_path)


def line_chart(
    *,
    xs: list[float],
    ys: list[float],
    title: str,
    xlabel: str,
    ylabel: str,
    out_path: Path,
    width: int = 1200,
    height: int = 640,
    style: PlotStyle = PlotStyle(),
    line_color: tuple[int, int, int] | None = None,
    draw_points: bool = False,
) -> None:
    font_title = _load_font(24)
    font = _load_font(14)
    font_small = _load_font(12)

    img = Image.new("RGB", (width, height), style.bg)
    draw = ImageDraw.Draw(img)

    pad = 24
    top = pad + 28
    left = pad + 60
    right = width - pad
    bottom = height - pad - 60

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, height - pad - 20), f"{xlabel}  |  {ylabel}", fill=style.muted, font=font_small)

    pts: list[tuple[float, float]] = []
    for x, y in zip(xs, ys):
        try:
            xf = float(x)
            yf = float(y)
        except Exception:
            continue
        if not math.isfinite(xf) or not math.isfinite(yf):
            continue
        pts.append((xf, yf))

    if not pts:
        draw.text((pad, top + 20), "(no data)", fill=style.muted, font=font)
        _ensure_parent(out_path)
        img.save(out_path)
        return

    pts.sort(key=lambda t: t[0])
    xs2 = [p[0] for p in pts]
    ys2 = [p[1] for p in pts]

    x_min = min(xs2)
    x_max = max(xs2)
    if x_min == x_max:
        x_min -= 1.0
        x_max += 1.0

    y_min = 0.0
    y_max = max(max(ys2), 1e-9)
    if y_max == y_min:
        y_max = y_min + 1.0

    # Grid and y labels
    for i in range(6):
        y = top + int((bottom - top) * i / 5)
        draw.line([(left, y), (right, y)], fill=style.grid, width=1)
        v = y_max * (1 - i / 5)
        if abs(v) >= 10:
            s = f"{v:.0f}"
        elif abs(v) >= 1:
            s = f"{v:.1f}"
        else:
            s = f"{v:.2f}"
        draw.text((pad, y - 8), s, fill=style.muted, font=font_small)

    # x ticks: min/mid/max
    def x_label(v: float) -> str:
        if abs(v) >= 10:
            return f"{v:.0f}"
        if abs(v) >= 1:
            return f"{v:.1f}"
        return f"{v:.2f}"

    draw.text((left, bottom + 6), x_label(x_min), fill=style.muted, font=font_small)
    draw.text(
        (left + (right - left) // 2, bottom + 6),
        x_label((x_min + x_max) / 2),
        fill=style.muted,
        font=font_small,
        anchor="ma",
    )
    draw.text((right, bottom + 6), x_label(x_max), fill=style.muted, font=font_small, anchor="ra")

    lc = line_color or style.bar
    last: tuple[int, int] | None = None
    for x, y in pts:
        px = left + int((right - left) * ((x - x_min) / (x_max - x_min)))
        py = bottom - int((bottom - top) * ((y - y_min) / (y_max - y_min)))
        if last is not None:
            draw.line([last, (px, py)], fill=lc, width=3)
        if draw_points:
            r = 3
            draw.ellipse([px - r, py - r, px + r, py + r], fill=lc)
        last = (px, py)

    _ensure_parent(out_path)
    img.save(out_path)
