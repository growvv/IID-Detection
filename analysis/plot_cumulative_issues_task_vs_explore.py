#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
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


def safe_str(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip()
    return s or None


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


def load_run_data(app_dir: Path) -> RunData:
    total_steps = 0
    events: list[IssueEvent] = []

    for task_dir in _list_task_dirs(app_dir):
        meta = _try_read_json(task_dir / "meta.json")
        meta_steps = safe_int(meta.get("steps")) if isinstance(meta, dict) else None
        meta_steps = meta_steps if meta_steps is not None and meta_steps > 0 else 0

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

        total_steps += max(meta_steps, max_issue_step, 0)

    return RunData(total_steps=total_steps, events=events)


def _series_from_run(
    run: RunData,
    *,
    key_fn: Callable[[IssueEvent, int], str],
) -> tuple[list[int], list[int]]:
    total_steps = run.total_steps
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


def stitch_2x2(
    *,
    images: list[Image.Image],
    title: str,
    style: PlotStyle,
    pad: int = 14,
    header_h: int = 52,
) -> Image.Image:
    if len(images) != 4:
        return stitch_grid(
            images=images,
            title=title,
            style=style,
            cols=2,
            pad=pad,
            header_h=header_h,
            subtitle="task-vlm vs explore-vlm | y=cumulative unique issues",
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
    draw.text((pad, pad + 28), "task-vlm vs explore-vlm | y=cumulative unique issues", fill=style.muted, font=font_small)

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


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Plot per-app cumulative unique issues vs step (task-vlm vs explore-vlm), with 5 strict dedup rules."
    )
    ap.add_argument("--task-dir", type=Path, default=Path("docs/deploy/web_runs/20260122_151642-task"))
    ap.add_argument("--explore-dir", type=Path, default=Path("docs/deploy/web_runs/20260122_182137-explore"))
    ap.add_argument("--out-dir", type=Path, default=Path("plot/cumulative_issues_20260122_task_vs_explore"))
    ap.add_argument("--panel-width", type=int, default=900)
    ap.add_argument("--panel-height", type=int, default=520)
    ap.add_argument(
        "--exclude-app",
        action="append",
        default=[],
        help="Exclude app dir name(s). Can be repeated; supports comma-separated values.",
    )
    args = ap.parse_args()

    task_dir: Path = args.task_dir
    explore_dir: Path = args.explore_dir
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    task_apps = {p.name: p for p in task_dir.iterdir() if p.is_dir()} if task_dir.exists() else {}
    explore_apps = {p.name: p for p in explore_dir.iterdir() if p.is_dir()} if explore_dir.exists() else {}
    app_names = sorted(set(task_apps.keys()) | set(explore_apps.keys()))

    exclude = _parse_exclude_apps(args.exclude_app)
    if exclude:
        app_names = [n for n in app_names if n not in exclude]

    if not app_names:
        print("No apps found after filtering.", file=sys.stderr)
        return 2

    style = PlotStyle()
    agg_task: dict[str, list[list[int]]] = {name: [] for name, _ in DEDUP_RULES}
    agg_explore: dict[str, list[list[int]]] = {name: [] for name, _ in DEDUP_RULES}

    for app in app_names:
        task_run = load_run_data(task_apps[app]) if app in task_apps else RunData(total_steps=0, events=[])
        explore_run = load_run_data(explore_apps[app]) if app in explore_apps else RunData(total_steps=0, events=[])

        panels: list[Image.Image] = []
        for dedup_name, key_fn in DEDUP_RULES:
            x_t, y_t = _series_from_run(task_run, key_fn=key_fn)
            x_e, y_e = _series_from_run(explore_run, key_fn=key_fn)

            agg_task[dedup_name].append(y_t)
            agg_explore[dedup_name].append(y_e)

            panels.append(
                multi_line_chart_image(
                    series=[
                        {"label": f"task ({task_run.total_steps} steps)", "xs": x_t, "ys": y_t, "color": style.bar},
                        {"label": f"explore ({explore_run.total_steps} steps)", "xs": x_e, "ys": y_e, "color": style.bar2},
                    ],
                    title=f"dedup={dedup_name}",
                    xlabel="step",
                    ylabel="issues",
                    width=int(args.panel_width),
                    height=int(args.panel_height),
                    style=style,
                )
            )

        stitch_2x2(images=panels, title=app, style=style).save(out_dir / f"{app}.png")

    # ALL_APPS_SUM: sum per-app cumulative issues at each step (forward-filled to longest app)
    panels_sum: list[Image.Image] = []
    for dedup_name, _ in DEDUP_RULES:
        x_t, y_t = _sum_forward_fill(agg_task.get(dedup_name, []))
        x_e, y_e = _sum_forward_fill(agg_explore.get(dedup_name, []))
        panels_sum.append(
            multi_line_chart_image(
                series=[
                    {"label": f"task (apps={len(app_names)})", "xs": x_t, "ys": y_t, "color": style.bar},
                    {"label": f"explore (apps={len(app_names)})", "xs": x_e, "ys": y_e, "color": style.bar2},
                ],
                title=f"dedup={dedup_name}",
                xlabel="step",
                ylabel="sum cumulative issues",
                width=int(args.panel_width),
                height=int(args.panel_height),
                style=style,
            )
        )
    stitch_2x2(images=panels_sum, title="ALL_APPS_SUM", style=style).save(out_dir / "ALL_APPS_SUM.png")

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

    print(f"Wrote {len(app_names)} app plot(s) to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
