#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import PlotStyle  # noqa: E402


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _try_read_json(path: Path) -> Any:
    try:
        return _read_json(path)
    except Exception:
        return None


def safe_int(v: Any) -> int | None:
    try:
        return int(v)
    except Exception:
        return None


def safe_float(v: Any) -> float | None:
    try:
        return float(v)
    except Exception:
        return None


def safe_str(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip()
    return s or None


def parse_iso_datetime(v: Any) -> datetime | None:
    s = safe_str(v)
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except Exception:
        return None


Rect = tuple[int, int, int, int]


def parse_bounds_rect(v: Any) -> Rect | None:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    out: list[int] = []
    for it in v:
        try:
            out.append(int(round(float(it))))
        except Exception:
            return None
    return (out[0], out[1], out[2], out[3])


@dataclass(frozen=True)
class IssueEvent:
    global_step: int
    node_id: int | None
    pixel_map_id: str | None
    bounds_rect: Rect | None
    frame_rect_str: str | None
    path: str | None


@dataclass(frozen=True)
class RunData:
    total_steps: int
    events: list[IssueEvent]
    step_end_times_s: list[float]


_TASK_DIR_RE = re.compile(r"^task(\d+)$", re.IGNORECASE)


def _list_task_dirs(app_dir: Path) -> list[Path]:
    out: list[tuple[int, Path]] = []
    for p in app_dir.iterdir():
        if not p.is_dir():
            continue
        m = _TASK_DIR_RE.match(p.name)
        if not m:
            continue
        idx = safe_int(m.group(1))
        if idx is None:
            continue
        out.append((idx, p))
    out.sort(key=lambda t: t[0])
    return [p for _, p in out]


def _meta_steps(meta: Any) -> int:
    if not isinstance(meta, dict):
        return 0
    steps = safe_int(meta.get("steps"))
    if steps is None:
        steps = safe_int(meta.get("step"))
    return steps if steps is not None and steps > 0 else 0


def sum_meta_steps(app_dir: Path) -> int:
    total = 0
    for task_dir in _list_task_dirs(app_dir):
        meta = _try_read_json(task_dir / "meta.json")
        total += _meta_steps(meta)
    return total


def load_run_data(app_dir: Path, *, use_meta_steps_only: bool = False) -> RunData:
    total_steps = 0
    events: list[IssueEvent] = []
    step_end_times_s: list[float] = []
    total_time_s = 0.0

    for task_dir in _list_task_dirs(app_dir):
        meta = _try_read_json(task_dir / "meta.json")
        meta_steps = _meta_steps(meta)

        raw = _try_read_json(task_dir / "image_size_all_issues.json")
        raw = raw if isinstance(raw, list) else []

        max_issue_step = 0
        for it in raw:
            if not isinstance(it, dict):
                continue
            step_index = safe_int(it.get("step_index"))
            if step_index is None or step_index <= 0:
                continue
            max_issue_step = max(max_issue_step, step_index)
            global_step = total_steps + step_index
            events.append(
                IssueEvent(
                    global_step=global_step,
                    node_id=safe_int(it.get("node_id")),
                    pixel_map_id=safe_str(it.get("pixel_map_id")),
                    bounds_rect=parse_bounds_rect(it.get("bounds_rect")),
                    frame_rect_str=safe_str(it.get("frame_rect_str")),
                    path=safe_str(it.get("path")),
                )
            )

        if use_meta_steps_only:
            task_steps = meta_steps
        else:
            task_steps = max(meta_steps, max_issue_step, 0)

        duration_s = 0.0
        delay_s = safe_float(meta.get("delay_s")) if isinstance(meta, dict) else None
        created_at = parse_iso_datetime(meta.get("created_at")) if isinstance(meta, dict) else None
        ended_at = (
            parse_iso_datetime(meta.get("ended_at")) if isinstance(meta, dict) else None
        ) or (parse_iso_datetime(meta.get("updated_at")) if isinstance(meta, dict) else None)
        if created_at is not None and ended_at is not None:
            try:
                duration_s = (ended_at - created_at).total_seconds()
            except Exception:
                duration_s = 0.0
            if duration_s < 0:
                duration_s = 0.0
        if duration_s <= 0 and delay_s is not None and delay_s > 0 and task_steps > 0:
            duration_s = delay_s * task_steps

        if task_steps > 0:
            if duration_s > 0:
                per_step_s = duration_s / task_steps
            else:
                per_step_s = delay_s if delay_s is not None and delay_s > 0 else 1.0

            for i in range(1, task_steps + 1):
                step_end_times_s.append(total_time_s + per_step_s * i)
            total_time_s += per_step_s * task_steps

        total_steps += task_steps

    return RunData(total_steps=total_steps, events=events, step_end_times_s=step_end_times_s)


def _series_from_run(
    run: RunData,
    *,
    key_fn: Callable[[IssueEvent, int], str],
    max_steps: int | None = None,
) -> tuple[list[int], list[int]]:
    total_steps = run.total_steps
    if max_steps is not None:
        total_steps = min(total_steps, max(0, int(max_steps)))
    if total_steps <= 0:
        return [], []

    earliest: dict[str, int] = {}
    for i, ev in enumerate(run.events):
        s = ev.global_step
        if s <= 0 or s > total_steps:
            continue
        k = key_fn(ev, i)
        old = earliest.get(k)
        if old is None or s < old:
            earliest[k] = s

    add = [0] * (total_steps + 1)  # 1-based
    for s in earliest.values():
        if 1 <= s <= total_steps:
            add[s] += 1

    xs = list(range(1, total_steps + 1))
    ys: list[int] = []
    cur = 0
    for s in xs:
        cur += add[s]
        ys.append(cur)
    return xs, ys


def _key_node_id(ev: IssueEvent, i: int) -> str:
    return f"node_id:{ev.node_id}" if ev.node_id is not None else f"node_id:__missing__:{i}"


def _key_pixel_map_id(ev: IssueEvent, i: int) -> str:
    return f"pixel_map_id:{ev.pixel_map_id}" if ev.pixel_map_id is not None else f"pixel_map_id:__missing__:{i}"


def _key_bounds_rect(ev: IssueEvent, i: int) -> str:
    return f"bounds_rect:{ev.bounds_rect}" if ev.bounds_rect is not None else f"bounds_rect:__missing__:{i}"


def _key_frame_rect_str(ev: IssueEvent, i: int) -> str:
    return f"frame_rect_str:{ev.frame_rect_str}" if ev.frame_rect_str is not None else f"frame_rect_str:__missing__:{i}"


def _key_path(ev: IssueEvent, i: int) -> str:
    return f"path:{ev.path}" if ev.path is not None else f"path:__missing__:{i}"


DEDUP_RULES: list[tuple[str, Callable[[IssueEvent, int], str]]] = [
    ("node_id", _key_node_id),
    ("pixel_map_id", _key_pixel_map_id),
    ("bounds_rect", _key_bounds_rect),
    ("frame_rect_str", _key_frame_rect_str),
    ("path", _key_path),
]


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        "arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/msyh.ttc",
    ):
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def multi_line_chart_image(
    *,
    series: list[dict[str, Any]],
    title: str,
    xlabel: str,
    ylabel: str,
    width: int,
    height: int,
    style: PlotStyle,
    draw_points: bool = False,
) -> Image.Image:
    font_title = _load_font(20)
    font = _load_font(12)
    font_small = _load_font(11)

    img = Image.new("RGB", (width, height), style.bg)
    draw = ImageDraw.Draw(img)

    pad = 18
    top = pad + 26
    left = pad + 56
    right = width - pad
    bottom = height - pad - 48

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, height - pad - 18), f"{xlabel} | {ylabel}", fill=style.muted, font=font_small)

    parsed: list[tuple[str, tuple[int, int, int], list[tuple[float, float]]]] = []
    for idx, s in enumerate(series or []):
        label = str(s.get("label") or f"series{idx}")
        color = s.get("color")
        if not (
            isinstance(color, tuple)
            and len(color) == 3
            and all(isinstance(c, int) and 0 <= c <= 255 for c in color)
        ):
            color = style.bar if idx == 0 else style.bar2 if idx == 1 else style.warn

        xs = s.get("xs") or []
        ys = s.get("ys") or []
        pts: list[tuple[float, float]] = []
        for x, y in zip(xs, ys):
            try:
                xf = float(x)
                yf = float(y)
            except Exception:
                continue
            if not (xf == xf and yf == yf):  # NaN check
                continue
            pts.append((xf, yf))
        pts.sort(key=lambda t: t[0])
        parsed.append((label, color, pts))

    all_pts = [p for _, _, pts in parsed for p in pts]
    if not all_pts:
        draw.text((pad, top + 16), "(no data)", fill=style.muted, font=font)
        return img

    x_min = min(p[0] for p in all_pts)
    x_max = max(p[0] for p in all_pts)
    if x_min == x_max:
        x_min -= 1.0
        x_max += 1.0

    y_min = 0.0
    y_max = max(p[1] for p in all_pts)
    if y_max <= y_min:
        y_max = y_min + 1.0

    # Grid + y labels
    for i in range(6):
        y = top + int((bottom - top) * i / 5)
        draw.line([(left, y), (right, y)], fill=style.grid, width=1)
        v = y_max * (1 - i / 5)
        draw.text((pad, y - 8), f"{v:.0f}", fill=style.muted, font=font_small)

    # x ticks: min/mid/max
    def x_label(v: float) -> str:
        if abs(v) >= 10:
            return f"{v:.0f}"
        if abs(v) >= 1:
            return f"{v:.1f}"
        return f"{v:.2f}"

    draw.text((left, bottom + 6), x_label(x_min), fill=style.muted, font=font_small)
    draw.text((left + (right - left) // 2, bottom + 6), x_label((x_min + x_max) / 2), fill=style.muted, font=font_small, anchor="ma")
    draw.text((right, bottom + 6), x_label(x_max), fill=style.muted, font=font_small, anchor="ra")

    # Lines
    for _, color, pts in parsed:
        last: tuple[int, int] | None = None
        for x, y in pts:
            px = left + int((right - left) * ((x - x_min) / (x_max - x_min)))
            py = bottom - int((bottom - top) * ((y - y_min) / (y_max - y_min)))
            if last is not None:
                draw.line([last, (px, py)], fill=color, width=3)
            if draw_points:
                r = 3
                draw.ellipse([px - r, py - r, px + r, py + r], fill=color)
            last = (px, py)

    # Legend
    legend = [(label, color) for label, color, pts in parsed if pts]
    if legend:
        legend_font = _load_font(11)
        line_h = 14
        max_w = 0
        for label, _ in legend:
            bbox = draw.textbbox((0, 0), label, font=legend_font)
            max_w = max(max_w, bbox[2] - bbox[0])
        legend_w = 24 + max_w
        lx = max(left, right - legend_w - 8)
        ly = top + 6
        for i, (label, color) in enumerate(legend):
            y = ly + i * line_h
            draw.line([(lx, y + 7), (lx + 14, y + 7)], fill=color, width=4)
            draw.text((lx + 20, y), label, fill=style.fg, font=legend_font)

    return img


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    q = max(0.0, min(1.0, float(q)))
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    if hi == lo:
        return float(sorted_vals[lo])
    return float(sorted_vals[lo]) * (1 - frac) + float(sorted_vals[hi]) * frac


def _blend_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return (
        int(round(a[0] * (1 - t) + b[0] * t)),
        int(round(a[1] * (1 - t) + b[1] * t)),
        int(round(a[2] * (1 - t) + b[2] * t)),
    )


def box_plot_image(
    *,
    groups: list[dict[str, Any]],
    title: str,
    xlabel: str,
    ylabel: str,
    width: int,
    height: int,
    style: PlotStyle,
) -> Image.Image:
    font_title = _load_font(20)
    font = _load_font(12)
    font_small = _load_font(11)

    img = Image.new("RGB", (width, height), style.bg)
    draw = ImageDraw.Draw(img)

    pad = 18
    top = pad + 26
    left = pad + 56
    right = width - pad
    bottom = height - pad - 48

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, height - pad - 18), f"{xlabel} | {ylabel}", fill=style.muted, font=font_small)

    parsed: list[tuple[str, tuple[int, int, int], list[float]]] = []
    for idx, g in enumerate(groups or []):
        label = str(g.get("label") or f"group{idx}")
        color = g.get("color")
        if not (
            isinstance(color, tuple)
            and len(color) == 3
            and all(isinstance(c, int) and 0 <= c <= 255 for c in color)
        ):
            color = style.bar if idx == 0 else style.bar2 if idx == 1 else style.warn
        vals = []
        for v in g.get("values") or []:
            iv = safe_int(v)
            if iv is None:
                continue
            vals.append(float(iv))
        vals.sort()
        parsed.append((label, color, vals))

    all_vals = [v for _, _, vs in parsed for v in vs]
    if not all_vals:
        draw.text((pad, top + 16), "(no data)", fill=style.muted, font=font)
        return img

    all_vals.sort()
    y_min = 0.0
    y_max_raw = max(all_vals)
    y_p95 = _quantile(all_vals, 0.95)
    y_max = y_max_raw
    if y_p95 > 0 and y_max_raw > y_p95 * 3:
        y_max = y_p95 * 1.1
    y_max = max(y_max, 1.0)

    # Grid + y labels
    for i in range(6):
        y = top + int((bottom - top) * i / 5)
        draw.line([(left, y), (right, y)], fill=style.grid, width=1)
        v = y_max * (1 - i / 5)
        draw.text((pad, y - 8), f"{v:.0f}", fill=style.muted, font=font_small)

    def y_to_px(v: float) -> int:
        vv = max(y_min, min(y_max, float(v)))
        return bottom - int((bottom - top) * ((vv - y_min) / (y_max - y_min)))

    n = len(parsed)
    if n <= 0:
        return img

    chart_w = right - left
    box_w = max(28, int(chart_w / max(n * 3, 1)))
    gap = max(18, int(box_w * 0.8))
    total_w = n * box_w + (n - 1) * gap
    start_x = left + max(0, (chart_w - total_w) // 2)

    for i, (label, color, vals) in enumerate(parsed):
        cx = start_x + i * (box_w + gap) + box_w // 2
        if not vals:
            draw.text((cx, bottom + 6), f"{label} (n=0)", fill=style.muted, font=font_small, anchor="ma")
            continue

        q1 = _quantile(vals, 0.25)
        med = _quantile(vals, 0.5)
        q3 = _quantile(vals, 0.75)
        iqr = q3 - q1
        low_fence = q1 - 1.5 * iqr
        high_fence = q3 + 1.5 * iqr
        whisker_low = next((v for v in vals if v >= low_fence), vals[0])
        whisker_high = next((v for v in reversed(vals) if v <= high_fence), vals[-1])
        outliers = [v for v in vals if v < whisker_low or v > whisker_high]

        box_fill = _blend_rgb(style.bg, color, 0.35)

        # Whiskers
        draw.line([(cx, y_to_px(whisker_low)), (cx, y_to_px(whisker_high))], fill=color, width=2)
        cap_w = int(box_w * 0.6)
        draw.line(
            [(cx - cap_w // 2, y_to_px(whisker_low)), (cx + cap_w // 2, y_to_px(whisker_low))],
            fill=color,
            width=2,
        )
        draw.line(
            [(cx - cap_w // 2, y_to_px(whisker_high)), (cx + cap_w // 2, y_to_px(whisker_high))],
            fill=color,
            width=2,
        )

        # Box
        x1 = cx - box_w // 2
        x2 = cx + box_w // 2
        y1 = y_to_px(q3)
        y2 = y_to_px(q1)
        if y2 < y1:
            y1, y2 = y2, y1
        draw.rectangle([x1, y1, x2, y2], fill=box_fill, outline=color, width=2)

        # Median
        y_med = y_to_px(med)
        draw.line([(x1, y_med), (x2, y_med)], fill=style.fg, width=2)

        # Outliers
        r = 3
        for j, v in enumerate(outliers):
            jitter = ((j % 5) - 2) * 3
            px = cx + jitter
            py = y_to_px(v)
            draw.ellipse([px - r, py - r, px + r, py + r], fill=color)
            if v > y_max:
                draw.line([(px - r, top + 2), (px + r, top + 2)], fill=color, width=2)

        draw.text((cx, bottom + 6), f"{label} (n={len(vals)})", fill=style.muted, font=font_small, anchor="ma")

    return img


def stitch_2x2(
    *,
    images: list[Image.Image],
    title: str,
    style: PlotStyle,
    subtitle: str | None = None,
    pad: int = 14,
    header_h: int = 52,
) -> Image.Image:
    subtitle = subtitle or "task-vlm vs explore-vlm vs random-vlm | y=cumulative unique issues"
    if len(images) != 4:
        return stitch_grid(
            images=images,
            title=title,
            style=style,
            cols=2,
            pad=pad,
            header_h=header_h,
            subtitle=subtitle,
        )

    w = max(im.width for im in images)
    h = max(im.height for im in images)

    out_w = pad * 3 + w * 2
    out_h = pad * 3 + h * 2 + header_h
    out = Image.new("RGB", (out_w, out_h), style.bg)
    draw = ImageDraw.Draw(out)

    font_title = _load_font(20)
    font_small = _load_font(11)

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, pad + 28), subtitle, fill=style.muted, font=font_small)

    origin_y = pad + header_h
    for idx, im in enumerate(images):
        r = idx // 2
        c = idx % 2
        x = pad + c * (w + pad)
        y = origin_y + r * (h + pad)
        out.paste(im, (x, y))

    return out


def stitch_grid(
    *,
    images: list[Image.Image],
    title: str,
    style: PlotStyle,
    cols: int = 2,
    pad: int = 14,
    header_h: int = 52,
    subtitle: str | None = None,
) -> Image.Image:
    if cols <= 0:
        raise ValueError("cols must be > 0")
    if not images:
        raise ValueError("images is empty")

    w = max(im.width for im in images)
    h = max(im.height for im in images)
    rows = (len(images) + cols - 1) // cols

    out_w = pad * (cols + 1) + w * cols
    out_h = pad * (rows + 1) + h * rows + header_h
    out = Image.new("RGB", (out_w, out_h), style.bg)
    draw = ImageDraw.Draw(out)

    font_title = _load_font(20)
    font_small = _load_font(11)

    draw.text((pad, pad), title, fill=style.fg, font=font_title)
    draw.text((pad, pad + 28), subtitle or f"items={len(images)}", fill=style.muted, font=font_small)

    origin_y = pad + header_h
    for idx, im in enumerate(images):
        r = idx // cols
        c = idx % cols
        x = pad + c * (w + pad)
        y = origin_y + r * (h + pad)
        out.paste(im, (x, y))

    return out


def _sum_forward_fill(ys_list: list[list[int]]) -> tuple[list[int], list[int]]:
    max_len = max((len(ys) for ys in ys_list), default=0)
    if max_len <= 0:
        return [], []
    xs = list(range(1, max_len + 1))
    out: list[int] = []
    for i in range(max_len):
        s = 0
        for ys in ys_list:
            if not ys:
                continue
            s += int(ys[i] if i < len(ys) else ys[-1])
        out.append(s)
    return xs, out


def _prepend_zero_xy(xs: list[float], ys: list[int]) -> tuple[list[float], list[int]]:
    if not xs or not ys:
        return [], []
    n = min(len(xs), len(ys))
    xs2 = [0.0]
    ys2 = [0]
    xs2.extend(float(x) for x in xs[:n])
    ys2.extend(int(y) for y in ys[:n])
    return xs2, ys2


def _sum_forward_fill_xy(series_list: list[tuple[list[float], list[int]]]) -> tuple[list[float], list[int]]:
    series: list[tuple[list[float], list[int]]] = []
    for xs, ys in series_list or []:
        if not xs or not ys:
            continue
        pts: list[tuple[float, int]] = []
        for x, y in zip(xs, ys):
            try:
                xf = float(x)
                yi = int(y)
            except Exception:
                continue
            if not (xf == xf):  # NaN check
                continue
            pts.append((xf, yi))
        if not pts:
            continue
        pts.sort(key=lambda t: t[0])
        xs2 = [p[0] for p in pts]
        ys2 = [p[1] for p in pts]
        series.append((xs2, ys2))

    if not series:
        return [], []

    xs_out = sorted({x for xs, _ in series for x in xs})
    idxs = [0 for _ in series]
    out: list[int] = []
    for x in xs_out:
        s = 0
        for j, (xs, ys) in enumerate(series):
            i = idxs[j]
            while i + 1 < len(xs) and xs[i + 1] <= x:
                i += 1
            idxs[j] = i
            s += ys[i]
        out.append(s)
    return xs_out, out


def _cdf_percent(values: list[int]) -> tuple[list[float], list[int]]:
    vals = [safe_int(v) for v in values or []]
    vals2 = [int(v) for v in vals if v is not None]
    if not vals2:
        return [], []
    vals2.sort()
    n = len(vals2)
    xs = [0.0]
    ys = [0]
    for i, v in enumerate(vals2, start=1):
        xs.append(float(v))
        ys.append(int(round(100 * i / n)))
    return xs, ys


def _parse_exclude_apps(raw_list: list[str]) -> set[str]:
    out: set[str] = set()
    for raw in raw_list or []:
        if not raw:
            continue
        for name in str(raw).split(","):
            name = name.strip()
            if name:
                out.add(name)
    return out


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})


_SUM_APP_RANGE_RE = re.compile(r"^(-?\d+)\s*-\s*(-?\d+)$")


def _select_sum_apps(app_names: list[str], raw_range: str | None) -> tuple[list[str], str]:
    n = len(app_names)
    if n <= 0:
        return [], "0:0"

    raw = (raw_range or "").strip()
    if raw in ("", ":"):
        return app_names, f"0:{n}"

    def clamp(v: int) -> int:
        return max(0, min(n, v))

    def normalize_slice_idx(v: int) -> int:
        return v + n if v < 0 else v

    # Slice syntax: START:END (0-based, END exclusive). Negative ok.
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) != 2:
            raise ValueError(f"invalid --sum-app-range slice: {raw!r}")
        start_raw, end_raw = (p.strip() for p in parts)
        start_i = normalize_slice_idx(int(start_raw)) if start_raw else 0
        end_i = normalize_slice_idx(int(end_raw)) if end_raw else n
        start = clamp(start_i)
        end = clamp(end_i)
        if end < start:
            start, end = end, start
        return app_names[start:end], f"{start}:{end}"

    # Range syntax: START-END (0-based, END inclusive). Negative ok.
    m = _SUM_APP_RANGE_RE.match(raw)
    if m:
        start_raw = int(m.group(1))
        end_raw = int(m.group(2))
        start_i = normalize_slice_idx(start_raw)
        end_i = normalize_slice_idx(end_raw)
        start_i = max(0, min(n - 1, start_i))
        end_i = max(0, min(n - 1, end_i))
        if end_i < start_i:
            start_i, end_i = end_i, start_i
        start = clamp(start_i)
        end = clamp(end_i + 1)
        return app_names[start:end], f"{start}:{end}"

    # Count syntax: N (first N apps) or -N (last N apps).
    try:
        count = int(raw)
    except Exception as e:
        raise ValueError(f"invalid --sum-app-range: {raw!r}") from e

    if count >= 0:
        start = 0
        end = clamp(count)
        return app_names[start:end], f"{start}:{end}"

    # last -count apps
    end = n
    start = clamp(n + count)
    return app_names[start:end], f"{start}:{end}"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Plot per-app cumulative unique issues vs step (task-vlm vs explore-vlm vs random-vlm), with 5 strict dedup rules."
    )
    ap.add_argument("--task-dir", type=Path, default=Path("docs/deploy/web_runs/20260122_151642-task"))
    ap.add_argument("--explore-dir", type=Path, default=Path("docs/deploy/web_runs/20260122_182137-explore"))
    ap.add_argument("--random-dir", type=Path, default=Path("docs/deploy/web_runs/20260122_034712-random"))
    ap.add_argument("--task-name", type=str, default="BitmapLens-Task")
    ap.add_argument("--explore-name", type=str, default="BitmapLens-Explore")
    ap.add_argument("--random-name", type=str, default="Monkey-Random")
    ap.add_argument("--out-dir", type=Path, default=Path("plot/cumulative_issues_20260122_task_vs_explore_vs_random"))
    ap.add_argument("--panel-width", type=int, default=900)
    ap.add_argument("--panel-height", type=int, default=520)
    ap.add_argument(
        "--cap-by-min-app-steps",
        action="store_true",
        help=(
            "For each app, compute min_sum_steps = min(sum(meta.steps or meta.step) across task/explore/random dirs). "
            "Then, for each method, only count issues within the first min_sum_steps steps. "
            "Apps with min_sum_steps=0 are skipped (with a warning) and excluded from all aggregations."
        ),
    )
    ap.add_argument(
        "--sum-app-range",
        type=str,
        default=":",
        help=(
            "Apps slice used for ALL_APPS_SUM after filtering/sorting. "
            "Formats: 'START:END' (0-based, END exclusive), 'START-END' (END inclusive), "
            "'N' (first N apps), '-N' (last N apps)."
        ),
    )
    ap.add_argument(
        "--exclude-app",
        action="append",
        default=[],
        help="Exclude app dir name(s). Can be repeated; supports comma-separated values.",
    )
    args = ap.parse_args()

    task_dir: Path = args.task_dir
    explore_dir: Path = args.explore_dir
    random_dir: Path = args.random_dir
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    task_apps = {p.name: p for p in task_dir.iterdir() if p.is_dir()} if task_dir.exists() else {}
    explore_apps = {p.name: p for p in explore_dir.iterdir() if p.is_dir()} if explore_dir.exists() else {}
    random_apps = {p.name: p for p in random_dir.iterdir() if p.is_dir()} if random_dir.exists() else {}
    app_names = sorted(set(task_apps.keys()) | set(explore_apps.keys()) | set(random_apps.keys()))

    exclude = _parse_exclude_apps(args.exclude_app)
    if exclude:
        app_names = [n for n in app_names if n not in exclude]

    app_step_cap: dict[str, int] = {}
    if args.cap_by_min_app_steps and app_names:
        rows: list[dict[str, Any]] = []
        skipped: list[str] = []
        for app in app_names:
            task_steps = sum_meta_steps(task_apps[app]) if app in task_apps else 0
            explore_steps = sum_meta_steps(explore_apps[app]) if app in explore_apps else 0
            random_steps = sum_meta_steps(random_apps[app]) if app in random_apps else 0
            min_sum_steps = min(task_steps, explore_steps, random_steps)
            rows.append(
                {
                    "app": app,
                    "task_steps": int(task_steps),
                    "explore_steps": int(explore_steps),
                    "random_steps": int(random_steps),
                    "min_sum_steps": int(min_sum_steps),
                }
            )
            if min_sum_steps > 0:
                app_step_cap[app] = int(min_sum_steps)
            else:
                skipped.append(app)

        _write_json(out_dir / "min_sum_steps_by_app.json", rows)
        _write_csv(
            out_dir / "min_sum_steps_by_app.csv",
            rows,
            ["app", "task_steps", "explore_steps", "random_steps", "min_sum_steps"],
        )
        print(
            f"[cap-by-min-app-steps] Wrote min_sum_steps report: {out_dir / 'min_sum_steps_by_app.csv'}",
            file=sys.stderr,
        )

        if skipped:
            shown = ", ".join(skipped[:20])
            suffix = "" if len(skipped) <= 20 else f", ... (+{len(skipped) - 20})"
            print(
                f"[cap-by-min-app-steps] Skip {len(skipped)} app(s) with min_sum_steps=0: {shown}{suffix}",
                file=sys.stderr,
            )
        app_names = [a for a in app_names if a in app_step_cap]

    if not app_names:
        print("No apps found after filtering.", file=sys.stderr)
        return 2

    try:
        sum_app_names, sum_range_desc = _select_sum_apps(app_names, args.sum_app_range)
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2
    sum_apps = set(sum_app_names)
    dist_app_sets = [
        set(task_apps.keys()) & sum_apps,
        set(explore_apps.keys()) & sum_apps,
        set(random_apps.keys()) & sum_apps,
    ]
    dist_app_names = sorted(set.intersection(*dist_app_sets)) if all(dist_app_sets) else sorted(sum_apps)
    dist_apps = set(dist_app_names)
    if len(sum_app_names) != len(app_names):
        shown = ", ".join(sum_app_names[:20])
        suffix = "" if len(sum_app_names) <= 20 else f", ... (+{len(sum_app_names) - 20})"
        print(
            f"ALL_APPS_SUM/ALL_APPS_SUM_TIME uses apps[{sum_range_desc}] ({len(sum_app_names)}/{len(app_names)}): {shown}{suffix}",
            file=sys.stderr,
        )
    if dist_app_names:
        print(
            f"DIST uses intersection apps={len(dist_app_names)} within apps[{sum_range_desc}]",
            file=sys.stderr,
        )
    else:
        print("DIST has no apps after intersection.", file=sys.stderr)

    all_apps_data: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "cap_by_min_app_steps": bool(args.cap_by_min_app_steps),
        "inputs": {
            "task": {"dir": str(task_dir), "name": str(args.task_name)},
            "explore": {"dir": str(explore_dir), "name": str(args.explore_name)},
            "random": {"dir": str(random_dir), "name": str(args.random_name)},
        },
        "apps": {
            "all": list(app_names),
            "sum": list(sum_app_names),
            "dist": list(dist_app_names),
            "sum_range_desc": str(sum_range_desc),
        },
        "step_cap_by_app": dict(app_step_cap) if args.cap_by_min_app_steps else {},
        "all_apps_sum": {},
        "all_apps_sum_time": {},
        "all_apps_dist": {},
    }
    all_apps_sum_step_rows: list[dict[str, Any]] = []
    all_apps_sum_time_rows: list[dict[str, Any]] = []
    all_apps_dist_rows: list[dict[str, Any]] = []

    style = PlotStyle()
    agg_task: dict[str, list[list[int]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_explore: dict[str, list[list[int]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_random: dict[str, list[list[int]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_time_task: dict[str, list[tuple[list[float], list[int]]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_time_explore: dict[str, list[tuple[list[float], list[int]]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_time_random: dict[str, list[tuple[list[float], list[int]]]] = {name: [] for name, _ in DEDUP_RULES}
    dist_task: dict[str, list[int]] = {name: [] for name, _ in DEDUP_RULES}
    dist_explore: dict[str, list[int]] = {name: [] for name, _ in DEDUP_RULES}
    dist_random: dict[str, list[int]] = {name: [] for name, _ in DEDUP_RULES}

    for app in app_names:
        step_cap = app_step_cap.get(app)
        use_meta_steps_only = bool(args.cap_by_min_app_steps)
        task_run = (
            load_run_data(task_apps[app], use_meta_steps_only=use_meta_steps_only)
            if app in task_apps
            else RunData(total_steps=0, events=[], step_end_times_s=[])
        )
        explore_run = (
            load_run_data(explore_apps[app], use_meta_steps_only=use_meta_steps_only)
            if app in explore_apps
            else RunData(total_steps=0, events=[], step_end_times_s=[])
        )
        random_run = (
            load_run_data(random_apps[app], use_meta_steps_only=use_meta_steps_only)
            if app in random_apps
            else RunData(total_steps=0, events=[], step_end_times_s=[])
        )

        if step_cap is not None and step_cap > 0:
            task_total_time_s = (
                float(task_run.step_end_times_s[step_cap - 1]) if len(task_run.step_end_times_s) >= step_cap else 0.0
            )
            explore_total_time_s = (
                float(explore_run.step_end_times_s[step_cap - 1])
                if len(explore_run.step_end_times_s) >= step_cap
                else 0.0
            )
            random_total_time_s = (
                float(random_run.step_end_times_s[step_cap - 1]) if len(random_run.step_end_times_s) >= step_cap else 0.0
            )
        else:
            task_total_time_s = float(task_run.step_end_times_s[-1]) if task_run.step_end_times_s else 0.0
            explore_total_time_s = float(explore_run.step_end_times_s[-1]) if explore_run.step_end_times_s else 0.0
            random_total_time_s = float(random_run.step_end_times_s[-1]) if random_run.step_end_times_s else 0.0

        panels_step: list[Image.Image] = []
        panels_time: list[Image.Image] = []
        for dedup_name, key_fn in DEDUP_RULES:
            x_t, y_t = _series_from_run(task_run, key_fn=key_fn, max_steps=step_cap)
            x_e, y_e = _series_from_run(explore_run, key_fn=key_fn, max_steps=step_cap)
            x_r, y_r = _series_from_run(random_run, key_fn=key_fn, max_steps=step_cap)
            if app in sum_apps:
                agg_task[dedup_name].append(y_t)
                agg_explore[dedup_name].append(y_e)
                agg_random[dedup_name].append(y_r)
            if app in dist_apps:
                dist_task[dedup_name].append(int(y_t[-1]) if y_t else 0)
                dist_explore[dedup_name].append(int(y_e[-1]) if y_e else 0)
                dist_random[dedup_name].append(int(y_r[-1]) if y_r else 0)

            panels_step.append(
                multi_line_chart_image(
                    series=[
                        {
                            "label": (
                                f"{args.task_name} ({step_cap}/{task_run.total_steps} steps)"
                                if step_cap is not None
                                else f"{args.task_name} ({task_run.total_steps} steps)"
                            ),
                            "xs": x_t,
                            "ys": y_t,
                            "color": style.bar,
                        },
                        {
                            "label": (
                                f"{args.explore_name} ({step_cap}/{explore_run.total_steps} steps)"
                                if step_cap is not None
                                else f"{args.explore_name} ({explore_run.total_steps} steps)"
                            ),
                            "xs": x_e,
                            "ys": y_e,
                            "color": style.bar2,
                        },
                        {
                            "label": (
                                f"{args.random_name} ({step_cap}/{random_run.total_steps} steps)"
                                if step_cap is not None
                                else f"{args.random_name} ({random_run.total_steps} steps)"
                            ),
                            "xs": x_r,
                            "ys": y_r,
                            "color": style.warn,
                        },
                    ],
                    title=f"dedup={dedup_name}",
                    xlabel="step",
                    ylabel="issues",
                    width=int(args.panel_width),
                    height=int(args.panel_height),
                    style=style,
                )
            )

            x_t_time, y_t_time = _prepend_zero_xy(task_run.step_end_times_s, y_t)
            x_e_time, y_e_time = _prepend_zero_xy(explore_run.step_end_times_s, y_e)
            x_r_time, y_r_time = _prepend_zero_xy(random_run.step_end_times_s, y_r)
            if app in sum_apps:
                agg_time_task[dedup_name].append((x_t_time, y_t_time))
                agg_time_explore[dedup_name].append((x_e_time, y_e_time))
                agg_time_random[dedup_name].append((x_r_time, y_r_time))

            panels_time.append(
                multi_line_chart_image(
                    series=[
                        {"label": f"{args.task_name} ({task_total_time_s:.0f}s)", "xs": x_t_time, "ys": y_t_time, "color": style.bar},
                        {"label": f"{args.explore_name} ({explore_total_time_s:.0f}s)", "xs": x_e_time, "ys": y_e_time, "color": style.bar2},
                        {"label": f"{args.random_name} ({random_total_time_s:.0f}s)", "xs": x_r_time, "ys": y_r_time, "color": style.warn},
                    ],
                    title=f"dedup={dedup_name}",
                    xlabel="time (s)",
                    ylabel="issues",
                    width=int(args.panel_width),
                    height=int(args.panel_height),
                    style=style,
                )
            )

        stitch_2x2(images=panels_step, title=app, style=style).save(out_dir / f"{app}.png")
        stitch_2x2(
            images=panels_time,
            title=app,
            style=style,
            subtitle=f"{args.task_name} vs {args.explore_name} vs {args.random_name} | x=time(s) | y=cumulative unique issues",
        ).save(out_dir / f"{app}_time.png")

    # ALL_APPS_SUM: sum per-app cumulative issues at each step (forward-filled to longest app)
    panels_sum: list[Image.Image] = []
    for dedup_name, _ in DEDUP_RULES:
        x_t, y_t = _sum_forward_fill(agg_task.get(dedup_name, []))
        x_e, y_e = _sum_forward_fill(agg_explore.get(dedup_name, []))
        x_r, y_r = _sum_forward_fill(agg_random.get(dedup_name, []))
        n_task = sum(1 for ys in agg_task.get(dedup_name, []) if ys)
        n_explore = sum(1 for ys in agg_explore.get(dedup_name, []) if ys)
        n_random = sum(1 for ys in agg_random.get(dedup_name, []) if ys)

        all_apps_data["all_apps_sum"][dedup_name] = {
            "task": {"xs": x_t, "ys": y_t, "n_apps": int(n_task)},
            "explore": {"xs": x_e, "ys": y_e, "n_apps": int(n_explore)},
            "random": {"xs": x_r, "ys": y_r, "n_apps": int(n_random)},
        }
        for x, y in zip(x_t, y_t):
            all_apps_sum_step_rows.append(
                {"dedup": dedup_name, "method": "task", "step": int(x), "sum_cum_issues": int(y)}
            )
        for x, y in zip(x_e, y_e):
            all_apps_sum_step_rows.append(
                {"dedup": dedup_name, "method": "explore", "step": int(x), "sum_cum_issues": int(y)}
            )
        for x, y in zip(x_r, y_r):
            all_apps_sum_step_rows.append(
                {"dedup": dedup_name, "method": "random", "step": int(x), "sum_cum_issues": int(y)}
            )

        panels_sum.append(
            multi_line_chart_image(
                series=[
                    {"label": f"task (apps={n_task})", "xs": x_t, "ys": y_t, "color": style.bar},
                    {"label": f"explore (apps={n_explore})", "xs": x_e, "ys": y_e, "color": style.bar2},
                    {"label": f"random (apps={n_random})", "xs": x_r, "ys": y_r, "color": style.warn},
                ],
                title=f"dedup={dedup_name}",
                xlabel="step",
                ylabel="sum cumulative issues",
                width=int(args.panel_width),
                height=int(args.panel_height),
                style=style,
            )
        )
    stitch_2x2(
        images=panels_sum,
        title="ALL_APPS_SUM",
        style=style,
        subtitle=f"sum apps={len(sum_app_names)}/{len(app_names)} | apps[{sum_range_desc}]",
    ).save(out_dir / "ALL_APPS_SUM.png")

    # ALL_APPS_SUM_TIME: sum per-app cumulative issues at each time (forward-filled on union of time points)
    panels_sum_time: list[Image.Image] = []
    for dedup_name, _ in DEDUP_RULES:
        x_t, y_t = _sum_forward_fill_xy(agg_time_task.get(dedup_name, []))
        x_e, y_e = _sum_forward_fill_xy(agg_time_explore.get(dedup_name, []))
        x_r, y_r = _sum_forward_fill_xy(agg_time_random.get(dedup_name, []))
        n_task = sum(1 for xs, ys in agg_time_task.get(dedup_name, []) if xs and ys)
        n_explore = sum(1 for xs, ys in agg_time_explore.get(dedup_name, []) if xs and ys)
        n_random = sum(1 for xs, ys in agg_time_random.get(dedup_name, []) if xs and ys)

        all_apps_data["all_apps_sum_time"][dedup_name] = {
            "task": {"xs": x_t, "ys": y_t, "n_apps": int(n_task)},
            "explore": {"xs": x_e, "ys": y_e, "n_apps": int(n_explore)},
            "random": {"xs": x_r, "ys": y_r, "n_apps": int(n_random)},
        }
        for x, y in zip(x_t, y_t):
            all_apps_sum_time_rows.append(
                {"dedup": dedup_name, "method": "task", "time_s": float(x), "sum_cum_issues": int(y)}
            )
        for x, y in zip(x_e, y_e):
            all_apps_sum_time_rows.append(
                {"dedup": dedup_name, "method": "explore", "time_s": float(x), "sum_cum_issues": int(y)}
            )
        for x, y in zip(x_r, y_r):
            all_apps_sum_time_rows.append(
                {"dedup": dedup_name, "method": "random", "time_s": float(x), "sum_cum_issues": int(y)}
            )

        panels_sum_time.append(
            multi_line_chart_image(
                series=[
                    {"label": f"task (apps={n_task})", "xs": x_t, "ys": y_t, "color": style.bar},
                    {"label": f"explore (apps={n_explore})", "xs": x_e, "ys": y_e, "color": style.bar2},
                    {"label": f"random (apps={n_random})", "xs": x_r, "ys": y_r, "color": style.warn},
                ],
                title=f"dedup={dedup_name}",
                xlabel="time (s)",
                ylabel="sum cumulative issues",
                width=int(args.panel_width),
                height=int(args.panel_height),
                style=style,
            )
        )
    stitch_2x2(
        images=panels_sum_time,
        title="ALL_APPS_SUM_TIME",
        style=style,
        subtitle=f"sum apps={len(sum_app_names)}/{len(app_names)} | apps[{sum_range_desc}] | x=time(s)",
    ).save(out_dir / "ALL_APPS_SUM_TIME.png")

    # ALL_APPS_DIST: per-app issue totals distribution per method
    if dist_app_names:
        panels_box: list[Image.Image] = []
        panels_cdf: list[Image.Image] = []
        for dedup_name, _ in DEDUP_RULES:
            vals_task = dist_task.get(dedup_name, [])
            vals_explore = dist_explore.get(dedup_name, [])
            vals_random = dist_random.get(dedup_name, [])

            all_apps_data["all_apps_dist"][dedup_name] = {
                "apps": list(dist_app_names),
                "task": {"values": vals_task, "n_apps": int(len(vals_task))},
                "explore": {"values": vals_explore, "n_apps": int(len(vals_explore))},
                "random": {"values": vals_random, "n_apps": int(len(vals_random))},
            }
            for app, v in zip(dist_app_names, vals_task):
                all_apps_dist_rows.append(
                    {"dedup": dedup_name, "method": "task", "app": app, "issues": int(v)}
                )
            for app, v in zip(dist_app_names, vals_explore):
                all_apps_dist_rows.append(
                    {"dedup": dedup_name, "method": "explore", "app": app, "issues": int(v)}
                )
            for app, v in zip(dist_app_names, vals_random):
                all_apps_dist_rows.append(
                    {"dedup": dedup_name, "method": "random", "app": app, "issues": int(v)}
                )

            panels_box.append(
                box_plot_image(
                    groups=[
                        {"label": args.explore_name, "values": vals_explore, "color": style.bar2},
                        {"label": args.task_name, "values": vals_task, "color": style.bar},
                        {"label": args.random_name, "values": vals_random, "color": style.warn},
                    ],
                    title=f"dedup={dedup_name}",
                    xlabel="method",
                    ylabel="issues found per app",
                    width=int(args.panel_width),
                    height=int(args.panel_height),
                    style=style,
                )
            )

            x_e, y_e = _cdf_percent(vals_explore)
            x_t, y_t = _cdf_percent(vals_task)
            x_r, y_r = _cdf_percent(vals_random)
            panels_cdf.append(
                multi_line_chart_image(
                    series=[
                        {"label": f"{args.explore_name} (n={len(vals_explore)})", "xs": x_e, "ys": y_e, "color": style.bar2},
                        {"label": f"{args.task_name} (n={len(vals_task)})", "xs": x_t, "ys": y_t, "color": style.bar},
                        {"label": f"{args.random_name} (n={len(vals_random)})", "xs": x_r, "ys": y_r, "color": style.warn},
                    ],
                    title=f"dedup={dedup_name}",
                    xlabel="issues found per app",
                    ylabel="CDF (%)",
                    width=int(args.panel_width),
                    height=int(args.panel_height),
                    style=style,
                )
            )

        stitch_grid(
            images=panels_box,
            title="ALL_APPS_DIST_BOXPLOT",
            style=style,
            cols=2,
            subtitle=f"apps={len(dist_app_names)} (intersection within apps[{sum_range_desc}])",
        ).save(out_dir / "ALL_APPS_DIST_BOXPLOT.png")
        stitch_grid(
            images=panels_cdf,
            title="ALL_APPS_DIST_CDF",
            style=style,
            cols=2,
            subtitle=f"apps={len(dist_app_names)} (intersection within apps[{sum_range_desc}])",
        ).save(out_dir / "ALL_APPS_DIST_CDF.png")

    # ALL_APPS_GRID: stitch all app images into one
    app_imgs: list[Image.Image] = []
    for app in app_names:
        p = out_dir / f"{app}.png"
        try:
            with Image.open(p) as im:
                app_imgs.append(im.convert("RGB"))
        except Exception:
            continue
    if app_imgs:
        cols = 2 if len(app_imgs) > 1 else 1
        stitch_grid(
            images=app_imgs,
            title="ALL_APPS_GRID",
            style=style,
            cols=cols,
            subtitle=f"apps={len(app_imgs)}",
        ).save(out_dir / "ALL_APPS_GRID.png")

    # ALL_APPS_GRID_TIME: stitch all app time images into one
    app_imgs_time: list[Image.Image] = []
    for app in app_names:
        p = out_dir / f"{app}_time.png"
        try:
            with Image.open(p) as im:
                app_imgs_time.append(im.convert("RGB"))
        except Exception:
            continue
    if app_imgs_time:
        cols = 2 if len(app_imgs_time) > 1 else 1
        stitch_grid(
            images=app_imgs_time,
            title="ALL_APPS_GRID_TIME",
            style=style,
            cols=cols,
            subtitle=f"apps={len(app_imgs_time)} | x=time(s)",
        ).save(out_dir / "ALL_APPS_GRID_TIME.png")

    _write_json(data_dir / "all_apps.json", all_apps_data)
    _write_csv(
        data_dir / "all_apps_sum_step.csv",
        all_apps_sum_step_rows,
        ["dedup", "method", "step", "sum_cum_issues"],
    )
    _write_csv(
        data_dir / "all_apps_sum_time.csv",
        all_apps_sum_time_rows,
        ["dedup", "method", "time_s", "sum_cum_issues"],
    )
    _write_csv(data_dir / "all_apps_dist.csv", all_apps_dist_rows, ["dedup", "method", "app", "issues"])
    print(f"Wrote ALL_APPS data to: {data_dir}", file=sys.stderr)

    print(f"Wrote {len(app_names)} app plot(s) to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
