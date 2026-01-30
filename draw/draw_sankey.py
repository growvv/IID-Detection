from __future__ import annotations

import argparse
import csv
import colorsys
import re
import sys
from pathlib import Path


DEFAULT_EXCLUDED_SCENES: tuple[str, ...] = (
    "(Other scenes)",
    "(Other scences)",
    "（Other scenes）",
    "（Other scences）",
    "其他(社区)",
    "其他(微博搜索结页)",
    "其他(微博搜索结果页)",
    "其他(微信应用界面)",
    "其他(更多服务)",
)

# Match "Other" / "其他/其它" buckets within each column.
OTHER_REGEX = re.compile(r"(?i)other|^(?:其他|其它)|::(?:其他|其它)|(?:其他|其它)[(（]")


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        raise ValueError(f"Expected 6-digit hex color, got: {hex_color!r}")
    red = int(hex_color[0:2], 16)
    green = int(hex_color[2:4], 16)
    blue = int(hex_color[4:6], 16)
    return f"rgba({red},{green},{blue},{alpha})"


def _generate_palette(num_colors: int, *, saturation: float, lightness: float) -> list[str]:
    if num_colors <= 0:
        return []
    colors: list[str] = []
    for i in range(num_colors):
        hue = i / num_colors
        red, green, blue = colorsys.hls_to_rgb(hue, lightness, saturation)
        colors.append(f"#{int(red * 255):02x}{int(green * 255):02x}{int(blue * 255):02x}")
    return colors


def _resolve_path(repo_root: Path, path_str: str) -> Path:
    path = Path(path_str)
    if path.is_absolute():
        return path
    return repo_root / path


def _merge_other_labels(series, *, other_label: str):
    mask = series.astype(str).str.contains(OTHER_REGEX, regex=True, na=False)
    return series.where(~mask, other_label)


def _compute_stacked_y_positions(
    node_values: list[float],
    *,
    inner_height_px: float,
    scale_px_per_unit: float,
    min_pad_px: float,
) -> list[float]:
    if not node_values:
        return []

    n_nodes = len(node_values)
    if n_nodes == 1:
        # Plotly's node.y is the *center* position (normalized).
        return [0.5]

    node_heights_px = [float(v) * scale_px_per_unit for v in node_values]
    total_nodes_px = float(sum(node_heights_px))
    if total_nodes_px > inner_height_px + 1e-6:
        raise ValueError(
            f"Nodes exceed available height. total_nodes_px={total_nodes_px:.3f}, inner_height_px={inner_height_px:.3f}"
        )

    # Distribute remaining space as padding so each column spans the full height.
    # Keep at least min_pad_px between adjacent nodes.
    remaining_px = float(inner_height_px - total_nodes_px)
    effective_pad_px = remaining_px / (n_nodes - 1)
    if effective_pad_px < min_pad_px:
        # Shouldn't happen if scale_px_per_unit matches Plotly's global scale selection,
        # but clamp defensively for floating point drift.
        effective_pad_px = float(min_pad_px)

    ys: list[float] = []
    cursor_px = 0.0
    for i, node_height_px in enumerate(node_heights_px):
        ys.append((cursor_px + node_height_px / 2) / inner_height_px)
        cursor_px += node_height_px
        if i < n_nodes - 1:
            cursor_px += effective_pad_px

    return ys


def _load_translation_map(csv_path: Path) -> dict[tuple[str, str], str]:
    mapping: dict[tuple[str, str], str] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            return mapping
        expected = {"type", "zh", "en"}
        if not expected.issubset({name.strip() for name in reader.fieldnames}):
            raise ValueError(f"Expected CSV header containing {sorted(expected)}, got: {reader.fieldnames}")
        for row in reader:
            node_type = str(row.get("type", "")).strip()
            zh = str(row.get("zh", "")).strip()
            en = str(row.get("en", "")).strip()
            if not node_type or not zh:
                continue
            if en:
                mapping[(node_type, zh)] = en
    return mapping


def _node_type_from_key(node_key: str) -> str:
    if node_key.startswith("app_type:"):
        return "app_type"
    if node_key.startswith("scene:"):
        return "scene"
    if node_key.startswith("rc:"):
        return "region_component"
    return "common"


def _translate_labels(node_labels: list[str], node_keys: list[str], mapping: dict[tuple[str, str], str]) -> list[str]:
    translated: list[str] = []
    missing: set[tuple[str, str]] = set()

    for label, key in zip(node_labels, node_keys, strict=False):
        node_type = _node_type_from_key(key)
        en = mapping.get((node_type, label)) or mapping.get(("common", label))
        if en:
            translated.append(en)
        else:
            translated.append(label)
            missing.add((node_type, label))

    if missing:
        sample = ", ".join([f"{t}:{z}" for t, z in sorted(missing)[:12]])
        print(
            f"Warning: missing {len(missing)} zh->en mappings; leaving labels as-is. Sample: {sample}",
            file=sys.stderr,
        )

    return translated


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Draw a Sankey diagram and export as SVG/PDF.")
    parser.add_argument("--data-dir", default="draw/data", help="Data directory containing links CSV.")
    parser.add_argument("--out-dir", default="plot", help="Output directory.")
    parser.add_argument("--basename", default="sankey_chart", help="Output filename without extension.")
    parser.add_argument("--format", default="both", choices=["svg", "pdf", "both"], help="Export format.")
    parser.add_argument("--lang", default="both", choices=["zh", "en", "both"], help="Output language(s).")
    parser.add_argument("--node-map", default="draw/node_zh_en.csv", help="CSV mapping for zh->en node labels.")
    parser.add_argument("--width", type=int, default=2000, help="Figure width.")
    parser.add_argument("--height", type=int, default=1200, help="Figure height.")
    parser.add_argument("--min-value", type=float, default=0.0, help="Drop links smaller than this value.")
    parser.add_argument("--alpha", type=float, default=0.35, help="Link transparency in [0, 1].")
    parser.add_argument("--node-color", default="#f3f4f6", help="Node fill color (hex).")
    parser.add_argument("--node-line-color", default="#111827", help="Node border color (hex).")
    parser.add_argument(
        "--exclude-scenes",
        default="|".join(DEFAULT_EXCLUDED_SCENES),
        help="Pipe-separated scene labels to exclude.",
    )
    parser.add_argument(
        "--merge-other",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Merge 'Other/其他' categories within each column.",
    )
    parser.add_argument("--other-label", default="其他", help="Label for merged 'other' nodes.")
    parser.add_argument(
        "--font-family",
        default="Times New Roman, Times, STIX Two Text, DejaVu Serif, Liberation Serif, SimSun, Songti SC, Noto Serif CJK SC, serif",
        help="Font family fallback chain.",
    )
    parser.add_argument("--font-family-zh", default=None, help="Override font family for zh outputs.")
    parser.add_argument("--font-family-en", default=None, help="Override font family for en outputs.")
    parser.add_argument("--font-size", type=int, default=32, help="Font size.")
    parser.add_argument("--node-pad", type=int, default=20, help="Node vertical padding.")
    parser.add_argument("--node-thickness", type=int, default=48, help="Node thickness.")
    parser.add_argument("--show", action="store_true", help="Open an interactive window (browser).")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    data_dir = _resolve_path(repo_root, args.data_dir)
    out_dir = _resolve_path(repo_root, args.out_dir)

    links_app_scene_path = data_dir / "links_app_type_to_scene.csv"
    links_scene_component_path = data_dir / "links_scene_to_region_component.csv"

    if not links_app_scene_path.exists() or not links_scene_component_path.exists():
        print(
            "Missing input files. Expected:\n"
            f"  {links_app_scene_path}\n"
            f"  {links_scene_component_path}\n"
            "You can also pass --data-dir to point at another folder.\n",
            file=sys.stderr,
        )
        return 1

    try:
        import pandas as pd
        import plotly.graph_objects as go
    except ImportError:
        print("Missing dependencies. Install with:\n  pip install pandas plotly kaleido\n", file=sys.stderr)
        return 2

    excluded_scenes = {s.strip() for s in args.exclude_scenes.split("|") if s.strip()}
    other_label = str(args.other_label).strip() or "其他"

    df01 = pd.read_csv(links_app_scene_path, encoding="utf-8").copy()
    df12 = pd.read_csv(links_scene_component_path, encoding="utf-8").copy()

    for col in ["app_type", "scene"]:
        df01[col] = df01[col].astype(str).str.strip()
    for col in ["scene", "region_component"]:
        df12[col] = df12[col].astype(str).str.strip()

    if excluded_scenes:
        df01 = df01[~df01["scene"].isin(excluded_scenes)]
        df12 = df12[~df12["scene"].isin(excluded_scenes)]

    if args.merge_other:
        df01["app_type"] = _merge_other_labels(df01["app_type"], other_label=other_label)
        df01["scene"] = _merge_other_labels(df01["scene"], other_label=other_label)
        df12["scene"] = _merge_other_labels(df12["scene"], other_label=other_label)
        df12["region_component"] = _merge_other_labels(df12["region_component"], other_label=other_label)

        df01 = df01.groupby(["app_type", "scene"], as_index=False)["value"].sum()
        df12 = df12.groupby(["scene", "region_component"], as_index=False)["value"].sum()

    if args.min_value > 0:
        df01 = df01[df01["value"] >= args.min_value]
        df12 = df12[df12["value"] >= args.min_value]

    if df01.empty or df12.empty:
        print("No links to draw after filtering.", file=sys.stderr)
        return 1

    sum01 = float(df01["value"].sum())
    sum12 = float(df12["value"].sum())
    if abs(sum01 - sum12) > 1e-6:
        print(
            f"Warning: totals differ after filtering: app->scene={sum01:.6f}, scene->rc={sum12:.6f}.",
            file=sys.stderr,
        )

    app_total = df01.groupby("app_type")["value"].sum().sort_values(ascending=False)
    scene_in_total = df01.groupby("scene")["value"].sum()
    scene_out_total = df12.groupby("scene")["value"].sum()
    scene_total = (
        pd.concat([scene_in_total.rename("in"), scene_out_total.rename("out")], axis=1)
        .fillna(0.0)
        .max(axis=1)
        .sort_values(ascending=False)
    )
    rc_total = df12.groupby("region_component")["value"].sum().sort_values(ascending=False)

    apps = list(app_total.index)
    scenes = list(scene_total.index)
    rcs = list(rc_total.index)

    node_labels = apps + scenes + rcs
    node_keys = [f"app_type:{a}" for a in apps] + [f"scene:{s}" for s in scenes] + [f"rc:{r}" for r in rcs]
    key_to_index = {k: i for i, k in enumerate(node_keys)}

    # Link colors: distinguish by source in col0 and col1; keep medium contrast.
    app_palette = _generate_palette(len(apps), saturation=0.52, lightness=0.52)
    scene_palette = _generate_palette(len(scenes), saturation=0.48, lightness=0.56)
    app_color_by_label = dict(zip(apps, app_palette, strict=False))
    scene_color_by_label = dict(zip(scenes, scene_palette, strict=False))

    sources: list[int] = []
    targets: list[int] = []
    link_values: list[float] = []
    link_colors: list[str] = []

    def add_link(source_key: str, target_key: str, value: float, color_hex: str) -> None:
        sources.append(key_to_index[source_key])
        targets.append(key_to_index[target_key])
        link_values.append(float(value))
        link_colors.append(_hex_to_rgba(color_hex, args.alpha))

    for row in df01.itertuples(index=False):
        app_label = str(getattr(row, "app_type"))
        scene_label = str(getattr(row, "scene"))
        v = float(getattr(row, "value"))
        add_link(f"app_type:{app_label}", f"scene:{scene_label}", v, app_color_by_label.get(app_label, "#60a5fa"))

    for row in df12.itertuples(index=False):
        scene_label = str(getattr(row, "scene"))
        rc_label = str(getattr(row, "region_component"))
        v = float(getattr(row, "value"))
        add_link(f"scene:{scene_label}", f"rc:{rc_label}", v, scene_color_by_label.get(scene_label, "#34d399"))

    # Make 3 columns the same height by setting fixed positions.
    margin = dict(l=40, r=40, t=60, b=40)
    inner_height_px = float(max(1, args.height - margin["t"] - margin["b"]))

    def column_scale_candidate(values: list[float], num_nodes: int) -> float:
        total = float(sum(values))
        if total <= 0:
            return float("inf")
        if num_nodes <= 1:
            return inner_height_px / total
        available = inner_height_px - float(args.node_pad) * (num_nodes - 1)
        return available / total

    app_values = [float(v) for v in app_total.values]
    scene_values = [float(v) for v in scene_total.values]
    rc_values = [float(v) for v in rc_total.values]

    scale_px_per_unit = min(
        column_scale_candidate(app_values, len(app_values)),
        column_scale_candidate(scene_values, len(scene_values)),
        column_scale_candidate(rc_values, len(rc_values)),
    )
    if scale_px_per_unit <= 0:
        print(
            "Figure height too small for the number of nodes + padding. Increase --height or decrease --node-pad.",
            file=sys.stderr,
        )
        return 1

    y_apps = _compute_stacked_y_positions(
        app_values,
        inner_height_px=inner_height_px,
        scale_px_per_unit=scale_px_per_unit,
        min_pad_px=float(args.node_pad),
    )
    y_scenes = _compute_stacked_y_positions(
        scene_values,
        inner_height_px=inner_height_px,
        scale_px_per_unit=scale_px_per_unit,
        min_pad_px=float(args.node_pad),
    )
    y_rcs = _compute_stacked_y_positions(
        rc_values,
        inner_height_px=inner_height_px,
        scale_px_per_unit=scale_px_per_unit,
        min_pad_px=float(args.node_pad),
    )

    node_x = [0.02] * len(apps) + [0.5] * len(scenes) + [0.98] * len(rcs)
    node_y = y_apps + y_scenes + y_rcs

    langs = ["zh", "en"] if args.lang == "both" else [args.lang]
    translation_map: dict[tuple[str, str], str] = {}
    node_map_path = _resolve_path(repo_root, args.node_map)
    if "en" in langs:
        if not node_map_path.exists():
            print(f"Missing node map CSV for --lang en: {node_map_path}", file=sys.stderr)
            return 1
        try:
            translation_map = _load_translation_map(node_map_path)
        except Exception as e:
            print(f"Failed to read node map CSV: {node_map_path}\n{e}", file=sys.stderr)
            return 1
        node_labels_en = _translate_labels(node_labels, node_keys, translation_map)
    else:
        node_labels_en = []

    out_dir.mkdir(parents=True, exist_ok=True)

    for lang in langs:
        labels = node_labels if lang == "zh" else node_labels_en
        font_family = args.font_family
        if lang == "zh" and args.font_family_zh:
            font_family = args.font_family_zh
        if lang == "en" and args.font_family_en:
            font_family = args.font_family_en

        fig = go.Figure(
            data=[
                go.Sankey(
                    arrangement="fixed",
                    textfont=dict(size=args.font_size, color="#111827", family=font_family, shadow="none"),
                    node=dict(
                        pad=args.node_pad,
                        thickness=args.node_thickness,
                        line=dict(color=args.node_line_color, width=1.6),
                        x=node_x,
                        y=node_y,
                        label=labels,
                        color=args.node_color,
                        hovertemplate="%{label}<extra></extra>",
                    ),
                    link=dict(
                        source=sources,
                        target=targets,
                        value=link_values,
                        color=link_colors,
                        hovertemplate="%{source.label} -> %{target.label}<br>%{value:.2f}<extra></extra>",
                    ),
                )
            ]
        )

        fig.update_layout(
            font=dict(size=args.font_size, family=font_family, color="#111827", shadow="none"),
            paper_bgcolor="white",
            plot_bgcolor="white",
            width=args.width,
            height=args.height,
            margin=margin,
        )

        suffix = "" if args.lang != "both" else f"_{lang}"
        basename = f"{args.basename}{suffix}"

        try:
            if args.format in {"svg", "both"}:
                fig.write_image(out_dir / f"{basename}.svg")
            if args.format in {"pdf", "both"}:
                fig.write_image(out_dir / f"{basename}.pdf")
        except Exception:
            print("Failed to export image. Ensure kaleido is installed:\n  pip install kaleido\n", file=sys.stderr)
            return 3

        if args.show:
            fig.show()

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
