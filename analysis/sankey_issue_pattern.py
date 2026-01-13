#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import PlotStyle  # noqa: E402


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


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


def _load_font(size: int = 16) -> ImageFont.ImageFont:
    # Prefer fonts that often exist on Windows/macOS/Linux; fallback to default.
    candidates = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyh.ttf",
        "C:/Windows/Fonts/simhei.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for fp in candidates:
        try:
            if Path(fp).exists():
                return ImageFont.truetype(fp, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def _norm_label(v: Any, default: str = "其他/未知") -> str:
    s = str(v or "").strip()
    return s if s else default


def _safe_float(v: Any) -> float | None:
    try:
        if isinstance(v, bool):
            return None
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _truncate(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: max(0, n - 1)] + "…"


def _color_from_label(label: str, *, alpha: int = 140) -> tuple[int, int, int, int]:
    h = hashlib.md5(label.encode("utf-8")).hexdigest()
    x = int(h[:8], 16)
    # Spread in a pleasant range
    r = 40 + (x & 0xFF) % 180
    g = 40 + ((x >> 8) & 0xFF) % 180
    b = 40 + ((x >> 16) & 0xFF) % 180
    return (int(r), int(g), int(b), int(alpha))


def _bezier(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], t: float) -> tuple[float, float]:
    u = 1.0 - t
    tt = t * t
    uu = u * u
    uuu = uu * u
    ttt = tt * t
    x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0]
    y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1]
    return (x, y)


def _ribbon_polygon(
    *,
    x1: float,
    x2: float,
    y1_top: float,
    y1_bot: float,
    y2_top: float,
    y2_bot: float,
    curve: float = 0.45,
    steps: int = 24,
) -> list[tuple[int, int]]:
    dx = x2 - x1
    c = max(20.0, abs(dx) * curve)

    p0t = (x1, y1_top)
    p1t = (x1 + c, y1_top)
    p2t = (x2 - c, y2_top)
    p3t = (x2, y2_top)

    p0b = (x1, y1_bot)
    p1b = (x1 + c, y1_bot)
    p2b = (x2 - c, y2_bot)
    p3b = (x2, y2_bot)

    top = [_bezier(p0t, p1t, p2t, p3t, i / steps) for i in range(steps + 1)]
    bot = [_bezier(p0b, p1b, p2b, p3b, i / steps) for i in range(steps + 1)]
    pts = top + list(reversed(bot))
    return [(int(round(x)), int(round(y))) for x, y in pts]


@dataclass(frozen=True)
class Node:
    key: str
    label: str
    col: int
    total: float


def _top_k(keys_and_vals: list[tuple[str, float]], k: int) -> set[str]:
    keys_and_vals.sort(key=lambda t: t[1], reverse=True)
    return set([k1 for k1, _ in keys_and_vals[: max(0, int(k))]])


def _resolve_input(path_str: str) -> Path:
    p = Path(path_str)
    if p.exists():
        return p
    raise FileNotFoundError(str(p))


def _draw_sankey_three_cols(
    *,
    nodes_by_col: list[list[Node]],
    links01: list[tuple[str, str, float]],
    links12: list[tuple[str, str, float]],
    out_path: Path,
    title: str,
    col_titles: list[str],
    style: PlotStyle = PlotStyle(),
    width: int = 1600,
    height: int = 900,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)

    font_title = _load_font(26)
    font = _load_font(14)
    font_small = _load_font(12)

    img = Image.new("RGBA", (width, height), (*style.bg, 255))
    draw = ImageDraw.Draw(img)

    pad = 24
    top = pad + 36
    bottom = height - pad - 24
    left = pad + 24
    right = width - pad - 24

    draw.text((pad, pad), title, fill=(*style.fg, 255), font=font_title)

    col_w = 260
    gap = 240
    x_cols = [left, left + col_w + gap, left + 2 * (col_w + gap)]
    if x_cols[-1] + col_w > right:
        # Auto-tighten if needed
        gap = max(140, int((right - left - 3 * col_w) / 2))
        x_cols = [left, left + col_w + gap, left + 2 * (col_w + gap)]

    # Compute node rectangles
    node_rects: dict[str, tuple[float, float, float, float]] = {}
    node_totals: dict[str, float] = {}
    for col_idx, col_nodes in enumerate(nodes_by_col):
        # Sort by total desc for stable stacking
        col_nodes = sorted(col_nodes, key=lambda n: n.total, reverse=True)
        nodes_by_col[col_idx] = col_nodes
        col_total = sum(max(0.0, n.total) for n in col_nodes) or 1.0
        n = len(col_nodes)
        avail_h = max(1.0, float(bottom - top))
        gap_y = 10.0
        usable = max(1.0, avail_h - gap_y * max(0, n - 1))
        y = float(top)
        for node in col_nodes:
            h = usable * (max(0.0, node.total) / col_total)
            h = max(6.0, h)
            x0 = float(x_cols[col_idx])
            x1 = x0 + float(col_w)
            y0 = y
            y1 = y + h
            node_rects[node.key] = (x0, y0, x1, y1)
            node_totals[node.key] = float(node.total)
            y = y1 + gap_y

    def _node_y0(key: str) -> float:
        return node_rects[key][1]

    def _node_y1(key: str) -> float:
        return node_rects[key][3]

    def _node_x1(key: str) -> float:
        return node_rects[key][2]

    def _node_x0(key: str) -> float:
        return node_rects[key][0]

    # Allocate offsets for link stacking inside nodes
    out_off: dict[str, float] = {k: _node_y0(k) for k in node_rects}
    in_off: dict[str, float] = {k: _node_y0(k) for k in node_rects}

    def _draw_links(links: list[tuple[str, str, float]]) -> None:
        # Sort by value desc for nicer layering
        links2 = [t for t in links if t[2] > 0]
        links2.sort(key=lambda t: t[2], reverse=True)
        for src, dst, v in links2:
            if src not in node_rects or dst not in node_rects:
                continue
            src_total = node_totals.get(src, 0.0) or 1.0
            dst_total = node_totals.get(dst, 0.0) or 1.0
            src_h = _node_y1(src) - _node_y0(src)
            dst_h = _node_y1(dst) - _node_y0(dst)
            thick_src = (v / src_total) * src_h
            thick_dst = (v / dst_total) * dst_h
            thick = min(thick_src, thick_dst)
            if thick < 1.2:
                continue

            y1t = out_off[src]
            y1b = y1t + thick
            out_off[src] = y1b

            y2t = in_off[dst]
            y2b = y2t + thick
            in_off[dst] = y2b

            x1 = _node_x1(src)
            x2 = _node_x0(dst)
            poly = _ribbon_polygon(x1=x1, x2=x2, y1_top=y1t, y1_bot=y1b, y2_top=y2t, y2_bot=y2b)
            draw.polygon(poly, fill=_color_from_label(src, alpha=110))

    # Draw ribbons first
    _draw_links(links01)
    _draw_links(links12)

    # Draw nodes on top
    for col_idx, col_nodes in enumerate(nodes_by_col):
        for node in col_nodes:
            x0, y0, x1, y1 = node_rects[node.key]
            fill = (*style.grid, 255)
            draw.rectangle([x0, y0, x1, y1], fill=fill, outline=(*style.muted, 255), width=1)
            label = _truncate(node.label, 26)
            val = node.total
            draw.text((x0 + 8, y0 + 6), label, fill=(*style.fg, 255), font=font)
            draw.text((x0 + 8, y0 + 24), f"{val:.0f}", fill=(*style.muted, 255), font=font_small)

        # Column titles
        col_name = col_titles[col_idx] if col_idx < len(col_titles) else f"col{col_idx+1}"
        draw.text((x_cols[col_idx], top - 22), col_name, fill=(*style.muted, 255), font=font_small)

    img.convert("RGB").save(out_path)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Build app_type -> scene -> region_component Sankey from issues_labeled.json"
    )
    ap.add_argument(
        "--input",
        default="analysis/20260105_175023/ai_scene_qwen/data/issues_labeled.json",
        help="issues_labeled.json path",
    )
    ap.add_argument(
        "--out-dir",
        default="analysis/20260105_175023/ai_scene_qwen/sankey_app_type_scene_region_component",
        help="Output directory (data/ + plots/)",
    )
    ap.add_argument("--metric", choices=["count", "excess_mb_sum"], default="count", help="Link weight metric")
    ap.add_argument("--top-app-types", type=int, default=12)
    ap.add_argument("--top-scenes", type=int, default=20)
    ap.add_argument("--top-region-components", type=int, default=30)
    ap.add_argument("--min-value", type=float, default=0.0, help="Drop links smaller than this value")
    args = ap.parse_args()

    in_path = _resolve_input(args.input)
    out_dir = Path(args.out_dir)

    issues = _read_json(in_path)
    if not isinstance(issues, list):
        raise TypeError(f"Unexpected JSON root: {type(issues)}")

    rows_raw: list[dict[str, Any]] = []
    for it in issues:
        if not isinstance(it, dict):
            continue
        app_type = _norm_label(it.get("app_type"))
        scene = _norm_label(it.get("scene"))
        region = _norm_label(it.get("region"))
        component = _norm_label(it.get("component"))
        rc = f"{region}::{component}"
        w = 1.0
        if args.metric == "excess_mb_sum":
            w = float(_safe_float(it.get("excess_mb")) or 0.0)
        rows_raw.append({"app_type": app_type, "scene": scene, "region_component": rc, "weight": w})

    # Top-k mapping with "Other" buckets to keep Sankey readable.
    app_tot: dict[str, float] = defaultdict(float)
    for r in rows_raw:
        app_tot[r["app_type"]] += float(r["weight"])
    keep_apps = _top_k(list(app_tot.items()), args.top_app_types)

    rows2: list[dict[str, Any]] = []
    for r in rows_raw:
        a = r["app_type"] if r["app_type"] in keep_apps else "(Other app_types)"
        rows2.append({**r, "app_type": a})

    scene_tot: dict[str, float] = defaultdict(float)
    for r in rows2:
        scene_tot[r["scene"]] += float(r["weight"])
    keep_scenes = _top_k(list(scene_tot.items()), args.top_scenes)

    rows3: list[dict[str, Any]] = []
    for r in rows2:
        s = r["scene"] if r["scene"] in keep_scenes else "(Other scenes)"
        rows3.append({**r, "scene": s})

    rc_tot: dict[str, float] = defaultdict(float)
    for r in rows3:
        rc_tot[r["region_component"]] += float(r["weight"])
    keep_rc = _top_k(list(rc_tot.items()), args.top_region_components)

    rows: list[dict[str, Any]] = []
    for r in rows3:
        rc = r["region_component"] if r["region_component"] in keep_rc else "(Other region/components)"
        rows.append({**r, "region_component": rc})

    # Aggregate links
    link01: dict[tuple[str, str], float] = defaultdict(float)
    link12: dict[tuple[str, str], float] = defaultdict(float)
    triple: dict[tuple[str, str, str], float] = defaultdict(float)
    for r in rows:
        a = r["app_type"]
        s = r["scene"]
        rc = r["region_component"]
        w = float(r["weight"])
        if w < float(args.min_value):
            continue
        link01[(a, s)] += w
        link12[(s, rc)] += w
        triple[(a, s, rc)] += w

    # Node totals (from links to preserve conservation)
    app_total = defaultdict(float)
    scene_total = defaultdict(float)
    rc_total = defaultdict(float)
    for (a, s), w in link01.items():
        app_total[a] += w
        scene_total[s] += w
    for (s, rc), w in link12.items():
        rc_total[rc] += w
        # scene_total already accumulated via link01

    nodes0 = [Node(key=f"app_type:{k}", label=k, col=0, total=v) for k, v in app_total.items()]
    nodes1 = [Node(key=f"scene:{k}", label=k, col=1, total=v) for k, v in scene_total.items()]
    nodes2 = [Node(key=f"rc:{k}", label=k, col=2, total=v) for k, v in rc_total.items()]

    # Key lookup
    app_key = {n.label: n.key for n in nodes0}
    scene_key = {n.label: n.key for n in nodes1}
    rc_key = {n.label: n.key for n in nodes2}

    links01 = [(app_key[a], scene_key[s], w) for (a, s), w in link01.items()]
    links12 = [(scene_key[s], rc_key[rc], w) for (s, rc), w in link12.items()]

    # Export
    _write_json(out_dir / "data" / "nodes.json", [n.__dict__ for n in (nodes0 + nodes1 + nodes2)])
    _write_csv(
        out_dir / "data" / "links_app_type_to_scene.csv",
        [
            {"app_type": a, "scene": s, "value": v}
            for (a, s), v in sorted(link01.items(), key=lambda t: t[1], reverse=True)
        ],
        ["app_type", "scene", "value"],
    )
    _write_csv(
        out_dir / "data" / "links_scene_to_region_component.csv",
        [{"scene": s, "region_component": rc, "value": v} for (s, rc), v in sorted(link12.items(), key=lambda t: t[1], reverse=True)],
        ["scene", "region_component", "value"],
    )
    _write_csv(
        out_dir / "data" / "triples.csv",
        [
            {"app_type": a, "scene": s, "region_component": rc, "value": v}
            for (a, s, rc), v in sorted(triple.items(), key=lambda t: t[1], reverse=True)
        ],
        ["app_type", "scene", "region_component", "value"],
    )

    metric_label = "count" if args.metric == "count" else "excess_mb_sum"
    title = f"Sankey: app_type -> scene -> region_component ({metric_label})"
    _draw_sankey_three_cols(
        nodes_by_col=[nodes0, nodes1, nodes2],
        links01=links01,
        links12=links12,
        out_path=out_dir / "plots" / f"sankey_app_type_scene_region_component_{metric_label}.png",
        title=title,
        col_titles=["app_type", "scene", "region_component"],
    )

    total_val = sum(float(r["weight"]) for r in rows)
    print(f"input={in_path}")
    print(f"out_dir={out_dir}")
    print(
        f"issues={len(issues)} apps={len(app_total)} scenes={len(scene_total)} rc={len(rc_total)} metric={metric_label} total={total_val:.2f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
