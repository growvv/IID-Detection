#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import line_chart  # noqa: E402


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def safe_float(v: Any) -> float | None:
    try:
        x = float(v)
    except Exception:
        return None
    return x if math.isfinite(x) else None


def safe_int(v: Any) -> int | None:
    try:
        return int(v)
    except Exception:
        return None


def norm_pixel_map_id(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip().lower()
    return s or None


def norm_frame_rect_str(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = " ".join(v.split()).strip()
    return s or None


def norm_path(v: Any) -> str | None:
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
        f = safe_float(it)
        if f is None:
            return None
        out.append(int(round(f)))
    return (out[0], out[1], out[2], out[3])


def rect_within_tol(a: Rect, b: Rect, tol: int) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def collect_app_bundle_name(app_dir: Path) -> str | None:
    for task_dir in sorted([p for p in app_dir.iterdir() if p.is_dir()]):
        meta = task_dir / "meta.json"
        if not meta.exists():
            continue
        try:
            obj = _read_json(meta)
        except Exception:
            continue
        if isinstance(obj, dict):
            bn = obj.get("bundle_name")
            if isinstance(bn, str) and bn.strip():
                return bn.strip()
    return None


def load_app_issues(app_dir: Path, *, bundle_name: str | None = None) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for task_dir in sorted([p for p in app_dir.iterdir() if p.is_dir()]):
        p = task_dir / "image_size_all_issues.json"
        if not p.exists():
            continue
        try:
            raw = _read_json(p)
        except Exception:
            continue
        if not isinstance(raw, list):
            continue
        for it in raw:
            if not isinstance(it, dict):
                continue
            rec = dict(it)
            rec["_app_dir"] = app_dir.name
            rec["_task_dir"] = task_dir.name
            if bundle_name:
                rec["_bundle_name"] = bundle_name
            issues.append(rec)
    return issues


def _issue_value(issue: dict[str, Any], field: str) -> float:
    v = safe_float(issue.get(field))
    return float(v) if v is not None else 0.0


def _pick_representative(occ: list[dict[str, Any]]) -> dict[str, Any]:
    if not occ:
        return {}
    return max(occ, key=lambda it: (_issue_value(it, "excess_mb"), _issue_value(it, "ratio_x")))


def _compact_occurrence(it: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_dir": it.get("_task_dir"),
        "step_index": it.get("step_index"),
        "screenshot_file": it.get("screenshot_file"),
        "annotated_screenshot_file": it.get("annotated_screenshot_file"),
        "bounds_rect": it.get("bounds_rect"),
        "pixel_map_id": it.get("pixel_map_id"),
        "node_id": it.get("node_id"),
        "frame_rect_str": it.get("frame_rect_str")
        or ((it.get("node_attributes") or {}) if isinstance(it.get("node_attributes"), dict) else {}).get("frameRectStr"),
        "excess_mb": it.get("excess_mb"),
        "ratio_x": it.get("ratio_x"),
        "path": it.get("path"),
    }


def build_unique_issue_entry(
    *,
    rep: dict[str, Any],
    key: str,
    occurrences: list[dict[str, Any]],
    max_examples: int,
) -> dict[str, Any]:
    ex = safe_float(rep.get("excess_mb"))
    rx = safe_float(rep.get("ratio_x"))
    entry: dict[str, Any] = {
        "key": key,
        "pixel_map_id": rep.get("pixel_map_id"),
        "node_id": rep.get("node_id"),
        "bounds_rect": rep.get("bounds_rect"),
        "frame_rect_str": rep.get("frame_rect_str")
        or ((rep.get("node_attributes") or {}) if isinstance(rep.get("node_attributes"), dict) else {}).get("frameRectStr"),
        "excess_mb": ex,
        "ratio_x": rx,
        "occurrences": len(occurrences),
        "examples": [],
    }
    if max_examples > 0 and occurrences:
        occ_sorted = sorted(occurrences, key=lambda it: (_issue_value(it, "excess_mb"), _issue_value(it, "ratio_x")), reverse=True)
        entry["examples"] = [_compact_occurrence(x) for x in occ_sorted[:max_examples]]
    return entry


def dedup_by_simple_key(
    issues: list[dict[str, Any]],
    *,
    key_name: str,
    key_func: Callable[[dict[str, Any]], str | int | None],
    max_examples: int,
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for idx, it in enumerate(issues):
        k = key_func(it)
        if k is None or (isinstance(k, str) and not k.strip()):
            gk = f"{key_name}:missing:{idx}"
        else:
            gk = f"{key_name}:{k}"
        groups[gk].append(it)
    out: list[dict[str, Any]] = []
    for gk, occ in groups.items():
        rep = _pick_representative(occ)
        out.append(build_unique_issue_entry(rep=rep, key=gk, occurrences=occ, max_examples=max_examples))
    out.sort(key=lambda it: _issue_value(it, "excess_mb"), reverse=True)
    return out


def dedup_by_id_and_bounds_rect(
    issues: list[dict[str, Any]],
    *,
    id_name: str,
    id_func: Callable[[dict[str, Any]], str | int | None],
    tol_px: int,
    max_examples: int,
) -> list[dict[str, Any]]:
    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for idx, it in enumerate(issues):
        ident = id_func(it)
        if ident is None or (isinstance(ident, str) and not ident.strip()):
            by_id[f"{id_name}:missing:{idx}"].append(it)
        else:
            by_id[f"{id_name}:{ident}"].append(it)

    out: list[dict[str, Any]] = []
    for ident_key, items in by_id.items():
        if ident_key.startswith(f"{id_name}:missing:"):
            rep = _pick_representative(items)
            out.append(
                build_unique_issue_entry(rep=rep, key=f"{ident_key}|bounds:missing", occurrences=items, max_examples=max_examples)
            )
            continue

        def _sort_key(it: dict[str, Any]) -> tuple[int, int, int, int, int, str, int]:
            r = parse_bounds_rect(it.get("bounds_rect"))
            if r is None:
                r = (1_000_000_000, 1_000_000_000, 1_000_000_000, 1_000_000_000)
            task = str(it.get("_task_dir") or "")
            step = safe_int(it.get("step_index")) or 0
            return (r[0], r[1], r[2], r[3], step, task, safe_int(it.get("node_id")) or 0)

        items_sorted = sorted(items, key=_sort_key)

        reps: list[Rect | None] = []
        clusters: list[list[dict[str, Any]]] = []

        for it in items_sorted:
            r = parse_bounds_rect(it.get("bounds_rect"))
            if r is None:
                clusters.append([it])
                reps.append(None)
                continue

            hit_idx: int | None = None
            for ci, rr in enumerate(reps):
                if rr is None:
                    continue
                if rect_within_tol(r, rr, tol_px):
                    hit_idx = ci
                    break
            if hit_idx is None:
                clusters.append([it])
                reps.append(r)
            else:
                clusters[hit_idx].append(it)

        for ci, occ in enumerate(clusters, 1):
            rep = _pick_representative(occ)
            rep_rect = parse_bounds_rect(rep.get("bounds_rect"))
            rect_key = "bounds:missing" if rep_rect is None else f"bounds:{rep_rect[0]},{rep_rect[1]},{rep_rect[2]},{rep_rect[3]}"
            key = f"{ident_key}|{rect_key}|tol:{tol_px}px|cluster:{ci:04d}"
            out.append(build_unique_issue_entry(rep=rep, key=key, occurrences=occ, max_examples=max_examples))

    out.sort(key=lambda it: _issue_value(it, "excess_mb"), reverse=True)
    return out


def summarize_app(unique_issues: list[dict[str, Any]]) -> dict[str, Any]:
    ex_vals: list[float] = []
    rx_vals: list[float] = []
    for it in unique_issues:
        ex = safe_float(it.get("excess_mb"))
        if ex is not None:
            ex_vals.append(ex)
        rx = safe_float(it.get("ratio_x"))
        if rx is not None:
            rx_vals.append(rx)

    total_ex = float(sum(ex_vals)) if ex_vals else 0.0
    avg_rx = (float(sum(rx_vals)) / float(len(rx_vals))) if rx_vals else None
    return {
        "unique_issue_count": len(unique_issues),
        "total_excess_mb": total_ex,
        "avg_ratio_x": avg_rx,
    }


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    q = max(0.0, min(1.0, float(q)))
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = int(round((len(sorted_vals) - 1) * q))
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return float(sorted_vals[idx])


def _compute_stats(values: list[float]) -> dict[str, Any]:
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    n = len(vals)
    if n == 0:
        return {
            "count": 0,
            "sum": 0.0,
            "mean": None,
            "std": None,
            "min": None,
            "p50": None,
            "p55": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
        }

    vals_sorted = sorted(vals)
    s = float(sum(vals_sorted))
    mean = s / n
    var = float(sum((x - mean) ** 2 for x in vals_sorted)) / n
    std = math.sqrt(var)
    return {
        "count": n,
        "sum": s,
        "mean": mean,
        "std": std,
        "min": float(vals_sorted[0]),
        "p50": _quantile(vals_sorted, 0.5),
        "p55": _quantile(vals_sorted, 0.55),
        "p90": _quantile(vals_sorted, 0.9),
        "p95": _quantile(vals_sorted, 0.95),
        "p99": _quantile(vals_sorted, 0.99),
        "max": float(vals_sorted[-1]),
    }


def build_cdf(values: list[float]) -> tuple[list[float], list[float]]:
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    vals.sort()
    n = len(vals)
    if n == 0:
        return ([], [])
    xs = vals
    ys = [(i + 1) / n for i in range(n)]
    return xs, ys


def write_method_outputs(
    *,
    method: str,
    method_label: str,
    out_dir: Path,
    batch_dir: Path,
    per_app: list[dict[str, Any]],
    all_issue_excess: list[float],
    all_issue_ratio: list[float],
) -> None:
    out_plots = out_dir / "plots"
    out_plots.mkdir(parents=True, exist_ok=True)

    xs, ys = build_cdf(all_issue_excess)
    line_chart(
        xs=xs,
        ys=ys,
        title=f"CDF: excess_mb (dedup={method})",
        xlabel="excess_mb",
        ylabel="cdf",
        out_path=out_plots / f"cdf_excess_mb_{method}.png",
        draw_points=False,
    )
    xs, ys = build_cdf(all_issue_ratio)
    line_chart(
        xs=xs,
        ys=ys,
        title=f"CDF: ratio_x (dedup={method})",
        xlabel="ratio_x",
        ylabel="cdf",
        out_path=out_plots / f"cdf_ratio_x_{method}.png",
        draw_points=False,
    )

    # Report
    now = _dt.datetime.now().replace(microsecond=0).isoformat()
    total_issues = int(sum(int(a.get("unique_issue_count") or 0) for a in per_app))
    total_excess_mb = float(sum(float(a.get("total_excess_mb") or 0.0) for a in per_app))

    excess_stats = _compute_stats(all_issue_excess)
    ratio_stats = _compute_stats(all_issue_ratio)
    sum_ratio = float(ratio_stats.get("sum") or 0.0)
    per_app_unique_issue_count_stats = _compute_stats([float(a.get("unique_issue_count") or 0) for a in per_app])

    def _fmt(x: Any, digits: int = 3) -> str:
        if x is None:
            return "-"
        try:
            return f"{float(x):.{digits}f}"
        except Exception:
            return "-"

    def _fmt_int(x: Any) -> str:
        if x is None:
            return "-"
        try:
            return str(int(round(float(x))))
        except Exception:
            return "-"

    median_excess_s = "-" if excess_stats.get("p50") is None else f"{float(excess_stats['p50']):.3f} MB"
    p99_excess_s = "-" if excess_stats.get("p99") is None else f"{float(excess_stats['p99']):.3f} MB"
    median_ratio_s = "-" if ratio_stats.get("p50") is None else f"{float(ratio_stats['p50']):.3f}"
    p99_ratio_s = "-" if ratio_stats.get("p99") is None else f"{float(ratio_stats['p99']):.3f}"
    max_excess_s = "-" if excess_stats.get("max") is None else f"{float(excess_stats['max']):.3f} MB"
    max_ratio_s = "-" if ratio_stats.get("max") is None else f"{float(ratio_stats['max']):.3f}"
    per_app_unique_issue_stats_s = (
        f"sum={_fmt_int(per_app_unique_issue_count_stats.get('sum'))}, "
        f"p55={_fmt_int(per_app_unique_issue_count_stats.get('p55'))}, "
        f"p99={_fmt_int(per_app_unique_issue_count_stats.get('p99'))}, "
        f"max={_fmt_int(per_app_unique_issue_count_stats.get('max'))}"
    )

    # Global top cases (after per-app dedup)
    flat_cases: list[dict[str, Any]] = []
    for a in per_app:
        app_dir = a.get("app_dir")
        bundle = a.get("bundle_name")
        for it in (a.get("issues") or []):
            if not isinstance(it, dict):
                continue
            flat_cases.append({"app_dir": app_dir, "bundle_name": bundle, **it})

    top10_by_excess = sorted(flat_cases, key=lambda it: _issue_value(it, "excess_mb"), reverse=True)[:10]
    top10_by_ratio = sorted(flat_cases, key=lambda it: _issue_value(it, "ratio_x"), reverse=True)[:10]

    report: list[str] = []
    report.append(f"# Image size issues report ({method_label})")
    report.append("")
    report.append(f"- batch_dir: `{batch_dir}`")
    report.append(f"- generated_at: `{now}`")
    report.append("")
    report.append("## Summary")
    report.append("")
    report.append(f"- Tested applications: {len(per_app)}")
    report.append(f"- Unique inefficient-image issues: {total_issues}")
    report.append(f"- Unique issues per app (count): {per_app_unique_issue_stats_s}")
    report.append(f"- Aggregate potential excess memory (sum across unique issues): {total_excess_mb:.3f} MB")
    report.append(f"- Aggregate potential ratio_x (sum across unique issues): {sum_ratio:.3f}")
    report.append(f"- Median potential excess per issue: {median_excess_s}")
    report.append(f"- 99th percentile potential excess: {p99_excess_s}")
    report.append(f"- Median potential ratio_x per issue: {median_ratio_s}")
    report.append(f"- 99th percentile potential ratio_x: {p99_ratio_s}")
    report.append(f"- Maximum single issue (excess_mb): {max_excess_s}")
    report.append(f"- Maximum ratio_x (single issue): {max_ratio_s}")
    report.append("")
    report.append("### More stats (unique issues, per-app dedup)")
    report.append("")
    report.append("| metric | count | sum | mean | std | min | p50 | p55 | p90 | p95 | p99 | max |")
    report.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    report.append(
        "| excess_mb (MB) | {count} | {sum} | {mean} | {std} | {min} | {p50} | {p55} | {p90} | {p95} | {p99} | {max} |".format(
            count=int(excess_stats.get("count") or 0),
            sum=_fmt(excess_stats.get("sum")),
            mean=_fmt(excess_stats.get("mean")),
            std=_fmt(excess_stats.get("std")),
            min=_fmt(excess_stats.get("min")),
            p50=_fmt(excess_stats.get("p50")),
            p55=_fmt(excess_stats.get("p55")),
            p90=_fmt(excess_stats.get("p90")),
            p95=_fmt(excess_stats.get("p95")),
            p99=_fmt(excess_stats.get("p99")),
            max=_fmt(excess_stats.get("max")),
        )
    )
    report.append(
        "| ratio_x | {count} | {sum} | {mean} | {std} | {min} | {p50} | {p55} | {p90} | {p95} | {p99} | {max} |".format(
            count=int(ratio_stats.get("count") or 0),
            sum=_fmt(ratio_stats.get("sum")),
            mean=_fmt(ratio_stats.get("mean")),
            std=_fmt(ratio_stats.get("std")),
            min=_fmt(ratio_stats.get("min")),
            p50=_fmt(ratio_stats.get("p50")),
            p55=_fmt(ratio_stats.get("p55")),
            p90=_fmt(ratio_stats.get("p90")),
            p95=_fmt(ratio_stats.get("p95")),
            p99=_fmt(ratio_stats.get("p99")),
            max=_fmt(ratio_stats.get("max")),
        )
    )
    report.append("")

    report.append("## CDF")
    report.append("")
    report.append(f"![](plots/cdf_excess_mb_{method}.png)")
    report.append("")
    report.append(f"![](plots/cdf_ratio_x_{method}.png)")
    report.append("")
    report.append("## Apps (sorted by unique issue count)")
    report.append("")
    report.append("| rank | app_dir | bundle_name | unique_issues | total_excess_mb | avg_ratio_x | raw_records | tasks |")
    report.append("|---:|---|---|---:|---:|---:|---:|---:|")
    for i, a in enumerate(
        sorted(
            per_app,
            key=lambda x: (int(x.get("unique_issue_count") or 0), float(x.get("total_excess_mb") or 0.0)),
            reverse=True,
        ),
        1,
    ):
        report.append(
            "| {rank} | {app_dir} | {bundle} | {issues} | {ex:.3f} | {rx} | {raw} | {tasks} |".format(
                rank=i,
                app_dir=str(a.get("app_dir") or ""),
                bundle=str(a.get("bundle_name") or ""),
                issues=int(a.get("unique_issue_count") or 0),
                ex=float(a.get("total_excess_mb") or 0.0),
                rx="-" if a.get("avg_ratio_x") is None else f"{float(a.get('avg_ratio_x')):.3f}",
                raw=int(a.get("raw_issue_records") or 0),
                tasks=int(a.get("tasks") or 0),
            )
        )
    report.append("")

    def _first_example(it: dict[str, Any]) -> dict[str, Any] | None:
        ex = it.get("examples")
        if not isinstance(ex, list) or not ex:
            return None
        return ex[0] if isinstance(ex[0], dict) else None

    report.append("## Top 10 cases (by excess_mb)")
    report.append("")
    report.append("| rank | app_dir | bundle_name | excess_mb | ratio_x | pixel_map_id | node_id | task_dir | step_index |")
    report.append("|---:|---|---|---:|---:|---|---:|---|---:|")
    for i, it in enumerate(top10_by_excess, 1):
        ex0 = _first_example(it) or {}
        report.append(
            "| {rank} | {app_dir} | {bundle} | {ex_mb:.3f} | {rx:.3f} | {pm} | {nid} | {task} | {step} |".format(
                rank=i,
                app_dir=str(it.get("app_dir") or ""),
                bundle=str(it.get("bundle_name") or ""),
                ex_mb=_issue_value(it, "excess_mb"),
                rx=_issue_value(it, "ratio_x"),
                pm=str(it.get("pixel_map_id") or ""),
                nid=safe_int(it.get("node_id")) or 0,
                task=str(ex0.get("task_dir") or ""),
                step=safe_int(ex0.get("step_index")) or 0,
            )
        )
    report.append("")

    report.append("## Top 10 cases (by ratio_x)")
    report.append("")
    report.append("| rank | app_dir | bundle_name | ratio_x | excess_mb | pixel_map_id | node_id | task_dir | step_index |")
    report.append("|---:|---|---|---:|---:|---|---:|---|---:|")
    for i, it in enumerate(top10_by_ratio, 1):
        ex0 = _first_example(it) or {}
        report.append(
            "| {rank} | {app_dir} | {bundle} | {rx:.3f} | {ex_mb:.3f} | {pm} | {nid} | {task} | {step} |".format(
                rank=i,
                app_dir=str(it.get("app_dir") or ""),
                bundle=str(it.get("bundle_name") or ""),
                rx=_issue_value(it, "ratio_x"),
                ex_mb=_issue_value(it, "excess_mb"),
                pm=str(it.get("pixel_map_id") or ""),
                nid=safe_int(it.get("node_id")) or 0,
                task=str(ex0.get("task_dir") or ""),
                step=safe_int(ex0.get("step_index")) or 0,
            )
        )
    report.append("")

    report.append("## Data files")
    report.append("")
    report.append(f"- `stats_{method}.json`")
    report.append(f"- `plots/cdf_excess_mb_{method}.png`")
    report.append(f"- `plots/cdf_ratio_x_{method}.png`")
    report.append("")

    _write_text(out_dir / f"report_{method}.md", "\n".join(report) + "\n")

    payload = {
        "batch_dir": str(batch_dir),
        "generated_at": now,
        "dedup_method": method,
        "global_stats": {
            "tested_applications": len(per_app),
            "unique_issues": total_issues,
            "unique_issues_per_app": per_app_unique_issue_count_stats,
            "excess_mb": excess_stats,
            "ratio_x": ratio_stats,
        },
        "top10_by_excess_mb": top10_by_excess,
        "top10_by_ratio_x": top10_by_ratio,
        "apps": per_app,
    }
    _write_json(out_dir / f"stats_{method}.json", payload)


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze image_size_all_issues.json per-app with multiple dedup rules.")
    ap.add_argument("--batch-dir", required=True, help="Batch directory, e.g. docs/deploy/web_runs/20260105_175023-all")
    ap.add_argument("--out-dir", required=True, help="Output directory under analysis/")
    ap.add_argument("--tol-px", type=int, default=1, help="bounds_rect tolerance in px (default 1)")
    ap.add_argument("--max-examples", type=int, default=3, help="Per-unique-issue example occurrences to keep (default 3)")
    args = ap.parse_args()

    batch_dir = Path(args.batch_dir).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    tol_px = max(0, int(args.tol_px))
    max_examples = max(0, int(args.max_examples))

    if not batch_dir.exists() or not batch_dir.is_dir():
        raise SystemExit(f"batch-dir not found: {batch_dir}")

    apps = sorted([p for p in batch_dir.iterdir() if p.is_dir()])
    if not apps:
        raise SystemExit(f"no app directories under: {batch_dir}")

    # Pre-load issues per app once.
    app_data: list[dict[str, Any]] = []
    for app_dir in apps:
        bundle = collect_app_bundle_name(app_dir) or app_dir.name
        issues = load_app_issues(app_dir, bundle_name=bundle)
        app_data.append(
            {
                "app_dir": app_dir.name,
                "bundle_name": bundle,
                "issues": issues,
                "tasks": len([p for p in app_dir.iterdir() if p.is_dir()]),
            }
        )

    out_dir.mkdir(parents=True, exist_ok=True)

    methods: list[tuple[str, str, Callable[[list[dict[str, Any]]], list[dict[str, Any]]]]] = []
    methods.append(
        (
            "pixel_map_id",
            'dedup by "pixel_map_id"',
            lambda issues: dedup_by_simple_key(
                issues,
                key_name="pixel_map_id",
                key_func=lambda it: norm_pixel_map_id(it.get("pixel_map_id")),
                max_examples=max_examples,
            ),
        )
    )
    methods.append(
        (
            "node_id",
            'dedup by "node_id"',
            lambda issues: dedup_by_simple_key(
                issues,
                key_name="node_id",
                key_func=lambda it: safe_int(it.get("node_id")),
                max_examples=max_examples,
            ),
        )
    )
    methods.append(
        (
            "frame_rect_str",
            'dedup by "frameRectStr"',
            lambda issues: dedup_by_simple_key(
                issues,
                key_name="frameRectStr",
                key_func=lambda it: norm_frame_rect_str(
                    it.get("frame_rect_str")
                    or ((it.get("node_attributes") or {}) if isinstance(it.get("node_attributes"), dict) else {}).get("frameRectStr")
                ),
                max_examples=max_examples,
            ),
        )
    )
    methods.append(
        (
            "path",
            'dedup by "path"',
            lambda issues: dedup_by_simple_key(
                issues,
                key_name="path",
                key_func=lambda it: norm_path(it.get("path")),
                max_examples=max_examples,
            ),
        )
    )
    methods.append(
        (
            "pixel_map_id_bounds_rect",
            f'dedup by "pixel_map_id" + bounds_rect (±{tol_px}px)',
            lambda issues: dedup_by_id_and_bounds_rect(
                issues,
                id_name="pixel_map_id",
                id_func=lambda it: norm_pixel_map_id(it.get("pixel_map_id")),
                tol_px=tol_px,
                max_examples=max_examples,
            ),
        )
    )
    methods.append(
        (
            "node_id_bounds_rect",
            f'dedup by "node_id" + bounds_rect (±{tol_px}px)',
            lambda issues: dedup_by_id_and_bounds_rect(
                issues,
                id_name="node_id",
                id_func=lambda it: safe_int(it.get("node_id")),
                tol_px=tol_px,
                max_examples=max_examples,
            ),
        )
    )

    for method, label, fn in methods:
        per_app: list[dict[str, Any]] = []
        all_excess: list[float] = []
        all_ratio: list[float] = []

        for ad in app_data:
            raw_issues = list(ad["issues"])
            unique = fn(raw_issues)
            s = summarize_app(unique)
            ex_vals = [safe_float(x.get("excess_mb")) for x in unique]
            rx_vals = [safe_float(x.get("ratio_x")) for x in unique]
            all_excess.extend([x for x in ex_vals if x is not None])
            all_ratio.extend([x for x in rx_vals if x is not None])

            per_app.append(
                {
                    "app_dir": ad["app_dir"],
                    "bundle_name": ad["bundle_name"],
                    "tasks": ad["tasks"],
                    "raw_issue_records": len(raw_issues),
                    **s,
                    "issues": unique,
                }
            )

        write_method_outputs(
            method=method,
            method_label=label,
            out_dir=out_dir,
            batch_dir=batch_dir,
            per_app=per_app,
            all_issue_excess=all_excess,
            all_issue_ratio=all_ratio,
        )

    print(f"Wrote: {out_dir}")
    print("Files:")
    for m, _, _ in methods:
        print(f"  - {out_dir / f'report_{m}.md'}")
        print(f"  - {out_dir / f'stats_{m}.json'}")
    print(f"Plots: {out_dir / 'plots'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
