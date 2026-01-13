#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import bar_chart, histogram  # noqa: E402


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})


def _norm_space(s: str) -> str:
    return " ".join((s or "").split()).strip()


def _truncate_text(s: Any, max_chars: int = 4000) -> tuple[str | None, bool]:
    if not isinstance(s, str) or not s:
        return None, False
    if max_chars <= 0:
        return s, False
    if len(s) <= max_chars:
        return s, False
    return s[:max_chars] + f"...(truncated, {len(s)} chars)", True


def _parse_rendered_metrics(s: str) -> dict[str, int]:
    out: dict[str, int] = {}
    pats = {
        "width": r"Width:\s*(\d+)",
        "height": r"Height:\s*(\d+)",
        "row_stride": r"Row\s*Stride:\s*(\d+)",
        "row_bytes": r"Row\s*Bytes:\s*(\d+)",
        "byte_count": r"Byte\s*Count:\s*(\d+)",
    }
    for k, pat in pats.items():
        m = re.search(pat, s or "")
        if not m:
            continue
        try:
            out[k] = int(m.group(1))
        except Exception:
            pass
    return out


def issue_key(issue: dict[str, Any]) -> str:
    pm = issue.get("pixel_map_id")
    if isinstance(pm, str) and pm.strip():
        return f"pm:{pm.strip()}"
    fr = issue.get("frame_rect_str")
    ri = issue.get("rendered_image_info_str")
    if isinstance(fr, str) and isinstance(ri, str):
        metrics = _parse_rendered_metrics(ri)
        required = ("width", "height", "row_stride", "row_bytes", "byte_count")
        if all(isinstance(metrics.get(k), int) and int(metrics.get(k) or 0) > 0 for k in required):
            sig = (
                f"frame={_norm_space(fr)}"
                f"|w={metrics['width']}"
                f"|h={metrics['height']}"
                f"|rs={metrics['row_stride']}"
                f"|rb={metrics['row_bytes']}"
                f"|bc={metrics['byte_count']}"
            )
            return f"sig:{sig}"
    return "unknown"


def safe_float(v: Any) -> float | None:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def safe_int(v: Any) -> int | None:
    try:
        x = int(v)
        return x
    except Exception:
        return None


def _parse_iso_dt(s: Any) -> _dt.datetime | None:
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        return _dt.datetime.fromisoformat(s.strip())
    except Exception:
        return None


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    q = max(0.0, min(1.0, float(q)))
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = int(round((len(sorted_vals) - 1) * q))
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return float(sorted_vals[idx])


def _safe_filename(s: str, max_len: int = 120) -> str:
    s = re.sub(r"[^0-9A-Za-z._-]+", "_", (s or "").strip())
    s = re.sub(r"_+", "_", s).strip("._")
    if not s:
        s = "item"
    return s[:max_len]


@dataclass(frozen=True)
class RunInfo:
    bundle: str
    app_dir: str
    task_dir: str
    run_dir: Path
    run_id: str
    status: str
    device_id: str | None
    created_at: str | None
    ended_at: str | None


def collect_runs(batch_dir: Path) -> list[RunInfo]:
    runs: list[RunInfo] = []
    for app_dir in sorted([p for p in batch_dir.iterdir() if p.is_dir()]):
        for task_dir in sorted([p for p in app_dir.iterdir() if p.is_dir()]):
            meta_path = task_dir / "meta.json"
            if not meta_path.exists():
                continue
            try:
                meta = _read_json(meta_path)
            except Exception:
                continue
            if not isinstance(meta, dict):
                continue
            bundle = str(meta.get("bundle_name") or "")
            if not bundle:
                continue
            run_id = str(meta.get("run_id") or "")
            status = str(meta.get("status") or "")
            device_id = meta.get("device_id")
            created_at = meta.get("created_at")
            ended_at = meta.get("ended_at")
            runs.append(
                RunInfo(
                    bundle=bundle,
                    app_dir=app_dir.name,
                    task_dir=task_dir.name,
                    run_dir=task_dir,
                    run_id=run_id or f"{batch_dir.name}~{app_dir.name}~{task_dir.name}",
                    status=status,
                    device_id=str(device_id) if device_id else None,
                    created_at=str(created_at) if created_at else None,
                    ended_at=str(ended_at) if ended_at else None,
                )
            )
    return runs


def load_issues(run: RunInfo) -> list[dict[str, Any]]:
    p = run.run_dir / "image_size_all_issues.json"
    if not p.exists():
        return []

    # Optional: map step_index -> thinking from events.ndjson
    step_thinking: dict[int, str] = {}
    events_path = run.run_dir / "events.ndjson"
    if events_path.exists():
        try:
            for ln in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") != "step":
                    continue
                idx = obj.get("index")
                try:
                    idx_i = int(idx)
                except Exception:
                    continue
                th = obj.get("thinking")
                if isinstance(th, str) and th and idx_i not in step_thinking:
                    step_thinking[idx_i] = th
        except Exception:
            pass

    try:
        raw = _read_json(p)
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    issues: list[dict[str, Any]] = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        rec = dict(it)
        rec["_bundle"] = run.bundle
        rec["_run_id"] = run.run_id
        rec["_run_dir"] = str(run.run_dir)
        rec["_task_dir"] = run.task_dir
        rec["_app_dir"] = run.app_dir
        rec["_status"] = run.status

        si = rec.get("step_index")
        try:
            si_i = int(si)
        except Exception:
            si_i = None
        if si_i is not None and si_i in step_thinking:
            th, truncated = _truncate_text(step_thinking.get(si_i))
            if th is not None:
                rec["step_thinking"] = th
                if truncated:
                    rec["step_thinking_truncated"] = True
        issues.append(rec)
    return issues


def load_run_summary(run: RunInfo) -> dict[str, Any] | None:
    p = run.run_dir / "image_size_summary.json"
    if not p.exists():
        return None
    try:
        raw = _read_json(p)
    except Exception:
        return None
    return raw if isinstance(raw, dict) else None


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze batch image-size-misuse results and generate a report.")
    ap.add_argument("--batch-dir", required=True, help="Batch directory under docs/deploy/web_runs/<batch_ts>")
    ap.add_argument("--out-dir", required=True, help="Output directory under analysis/")
    ap.add_argument("--top-n", type=int, default=20, help="Top N to show in tables/plots (default 20)")
    ap.add_argument("--export-samples", type=int, default=0, help="Copy top-N issue screenshots into out-dir/samples/")
    args = ap.parse_args()

    batch_dir = Path(args.batch_dir).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_data = out_dir / "data"
    out_plots = out_dir / "plots"

    if not batch_dir.exists() or not batch_dir.is_dir():
        raise SystemExit(f"batch-dir not found: {batch_dir}")

    runs = collect_runs(batch_dir)
    all_issues: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    for r in runs:
        all_issues.extend(load_issues(r))
        s = load_run_summary(r)
        if s:
            summaries.append(
                {
                    "bundle": r.bundle,
                    "run_id": r.run_id,
                    "app_dir": r.app_dir,
                    "task_dir": r.task_dir,
                    "status": r.status,
                    "total_issues": s.get("total_issues"),
                    "total_excess_mb": s.get("total_excess_mb"),
                    "steps": len(s.get("steps") or []) if isinstance(s.get("steps"), list) else None,
                }
            )

    # Per-app unique issues (union across tasks).
    issues_by_bundle_key: dict[tuple[str, str], dict[str, Any]] = {}
    for it in all_issues:
        if not isinstance(it, dict):
            continue
        bundle = str(it.get("_bundle") or "")
        if not bundle:
            continue
        key = issue_key(it)
        if key == "unknown":
            # keep but do not dedup aggressively
            key = f"unknown:{bundle}:{len(issues_by_bundle_key)}"
        issues_by_bundle_key.setdefault((bundle, key), it)

    unique_issues = list(issues_by_bundle_key.values())

    # App summary
    app_runs: dict[str, set[str]] = defaultdict(set)
    app_tasks: dict[str, set[str]] = defaultdict(set)
    app_status: dict[str, Counter] = defaultdict(Counter)
    for r in runs:
        app_runs[r.bundle].add(r.run_id)
        app_tasks[r.bundle].add(r.task_dir)
        app_status[r.bundle][r.status or ""] += 1

    app_issue_counts: Counter[str] = Counter()
    app_excess_sums: defaultdict[str, float] = defaultdict(float)
    for it in unique_issues:
        b = str(it.get("_bundle") or "")
        app_issue_counts[b] += 1
        ex = safe_float(it.get("excess_mb")) or 0.0
        app_excess_sums[b] += ex

    app_rows: list[dict[str, Any]] = []
    for b in sorted(app_runs.keys()):
        app_rows.append(
            {
                "bundle": b,
                "runs": len(app_runs[b]),
                "tasks": len(app_tasks[b]),
                "unique_issues": int(app_issue_counts.get(b, 0)),
                "total_excess_mb": round(float(app_excess_sums.get(b, 0.0)), 3),
                "status_counts": dict(app_status[b]),
            }
        )
    app_rows.sort(key=lambda x: float(x.get("total_excess_mb") or 0.0), reverse=True)

    # Global top issues
    def issue_sort_key(it: dict[str, Any]) -> float:
        return safe_float(it.get("excess_mb")) or 0.0

    unique_issues_sorted = sorted(unique_issues, key=issue_sort_key, reverse=True)

    # Patterns
    rendered_size_counter: Counter[str] = Counter()
    frame_size_counter: Counter[str] = Counter()
    pair_counter: Counter[str] = Counter()
    ratio_vals: list[float] = []
    excess_vals: list[float] = []
    for it in unique_issues:
        rs = it.get("rendered_size")
        fs = it.get("frame_size")
        if isinstance(rs, (list, tuple)) and len(rs) == 2:
            rendered_size_counter[f"{rs[0]}x{rs[1]}"] += 1
        if isinstance(fs, (list, tuple)) and len(fs) == 2:
            frame_size_counter[f"{fs[0]}x{fs[1]}"] += 1
        if isinstance(rs, (list, tuple)) and len(rs) == 2 and isinstance(fs, (list, tuple)) and len(fs) == 2:
            pair_counter[f"{rs[0]}x{rs[1]} -> {fs[0]}x{fs[1]}"] += 1
        rv = safe_float(it.get("ratio_x"))
        ev = safe_float(it.get("excess_mb"))
        if rv is not None:
            ratio_vals.append(rv)
        if ev is not None:
            excess_vals.append(ev)

    ratio_vals_sorted = sorted(ratio_vals)
    excess_vals_sorted = sorted(excess_vals)
    total_excess_mb = float(sum(excess_vals))

    # Durations / pass rate (from meta.json)
    duration_s_vals: list[float] = []
    status_counter: Counter[str] = Counter()
    for r in runs:
        status_counter[r.status or ""] += 1
        c = _parse_iso_dt(r.created_at)
        e = _parse_iso_dt(r.ended_at)
        if c and e:
            duration_s_vals.append(max(0.0, (e - c).total_seconds()))
    duration_s_vals_sorted = sorted(duration_s_vals)

    # Write raw data
    _write_json(out_data / "runs.json", [r.__dict__ for r in runs])
    _write_json(out_data / "runs_image_size_summary.json", summaries)
    _write_json(out_data / "unique_issues.json", unique_issues_sorted)

    _write_csv(
        out_data / "apps_summary.csv",
        app_rows,
        ["bundle", "runs", "tasks", "unique_issues", "total_excess_mb", "status_counts"],
    )
    # Flatten top issues CSV
    issue_rows: list[dict[str, Any]] = []
    for it in unique_issues_sorted:
        issue_rows.append(
            {
                "bundle": it.get("_bundle"),
                "run_id": it.get("_run_id"),
                "task_dir": it.get("_task_dir"),
                "step_index": it.get("step_index"),
                "pixel_map_id": it.get("pixel_map_id"),
                "excess_mb": it.get("excess_mb"),
                "ratio_x": it.get("ratio_x"),
                "frame_rect_str": it.get("frame_rect_str"),
                "rendered_image_info_str": it.get("rendered_image_info_str"),
                "screenshot_file": it.get("screenshot_file"),
                "annotated_screenshot_file": it.get("annotated_screenshot_file"),
                "run_dir": it.get("_run_dir"),
            }
        )
    _write_csv(
        out_data / "unique_issues.csv",
        issue_rows,
        [
            "bundle",
            "run_id",
            "task_dir",
            "step_index",
            "pixel_map_id",
            "excess_mb",
            "ratio_x",
            "frame_rect_str",
            "rendered_image_info_str",
            "screenshot_file",
            "annotated_screenshot_file",
            "run_dir",
        ],
    )

    # Plots
    top_n = max(5, int(args.top_n))
    top_apps = app_rows[:top_n]
    bar_chart(
        labels=[r["bundle"] for r in top_apps],
        values=[float(r["total_excess_mb"]) for r in top_apps],
        title=f"Top {top_n} apps by total_excess_mb (unique issues)",
        ylabel="excess_mb (sum)",
        out_path=out_plots / "top_apps_total_excess_mb.png",
        max_bars=top_n,
    )
    bar_chart(
        labels=[r["bundle"] for r in top_apps],
        values=[float(r["unique_issues"]) for r in top_apps],
        title=f"Top {top_n} apps by unique issue count",
        ylabel="unique issues",
        out_path=out_plots / "top_apps_unique_issues.png",
        max_bars=top_n,
    )
    histogram(
        values=excess_vals,
        bins=24,
        title="Histogram: excess_mb per unique issue",
        xlabel="excess_mb",
        out_path=out_plots / "hist_excess_mb.png",
    )
    histogram(
        values=ratio_vals,
        bins=24,
        title="Histogram: ratio_x per unique issue",
        xlabel="ratio_x",
        out_path=out_plots / "hist_ratio_x.png",
    )

    top_rendered = rendered_size_counter.most_common(top_n)
    bar_chart(
        labels=[k for k, _ in top_rendered],
        values=[float(v) for _, v in top_rendered],
        title=f"Top {top_n} rendered sizes (count)",
        ylabel="count",
        out_path=out_plots / "top_rendered_sizes.png",
        max_bars=top_n,
    )
    top_frame = frame_size_counter.most_common(top_n)
    bar_chart(
        labels=[k for k, _ in top_frame],
        values=[float(v) for _, v in top_frame],
        title=f"Top {top_n} frame sizes (count)",
        ylabel="count",
        out_path=out_plots / "top_frame_sizes.png",
        max_bars=top_n,
    )

    top_pairs = pair_counter.most_common(top_n)
    bar_chart(
        labels=[k for k, _ in top_pairs],
        values=[float(v) for _, v in top_pairs],
        title=f"Top {top_n} rendered->frame pairs (count)",
        ylabel="count",
        out_path=out_plots / "top_rendered_frame_pairs.png",
        max_bars=top_n,
    )

    # Optional: export sample screenshots (top-N by excess_mb)
    samples_n = max(0, int(args.export_samples))
    samples_dir = out_dir / "samples"
    samples_index: list[dict[str, Any]] = []
    if samples_n > 0:
        samples_dir.mkdir(parents=True, exist_ok=True)
        for i, it in enumerate(unique_issues_sorted[:samples_n], 1):
            run_dir = Path(str(it.get("_run_dir") or ""))
            files_dir = run_dir / "files"
            anno = it.get("annotated_screenshot_file")
            raw = it.get("screenshot_file")
            bundle = str(it.get("_bundle") or "")
            pm = str(it.get("pixel_map_id") or "")
            step = it.get("step_index")
            base = _safe_filename(f"rank{i:03d}_{bundle}_{pm}_step{step}")

            copied: dict[str, str] = {}
            if isinstance(anno, str) and anno:
                src = files_dir / anno
                if src.exists():
                    dst = samples_dir / f"{base}.annotated.png"
                    dst.write_bytes(src.read_bytes())
                    copied["annotated"] = str(dst.relative_to(out_dir))
            if isinstance(raw, str) and raw:
                src = files_dir / raw
                if src.exists():
                    dst = samples_dir / f"{base}.png"
                    dst.write_bytes(src.read_bytes())
                    copied["raw"] = str(dst.relative_to(out_dir))

            samples_index.append(
                {
                    "rank": i,
                    "bundle": bundle,
                    "run_id": it.get("_run_id"),
                    "task_dir": it.get("_task_dir"),
                    "step_index": it.get("step_index"),
                    "pixel_map_id": it.get("pixel_map_id"),
                    "excess_mb": it.get("excess_mb"),
                    "ratio_x": it.get("ratio_x"),
                    "rendered_size": it.get("rendered_size"),
                    "frame_size": it.get("frame_size"),
                    "paths": copied,
                }
            )

        _write_json(samples_dir / "index.json", samples_index)

        md: list[str] = []
        md.append("# Top issues 截图样例（按 excess_mb 排序）")
        md.append("")
        md.append(f"- batch_dir: `{batch_dir}`")
        md.append(f"- samples: {len(samples_index)}")
        md.append("")
        for rec in samples_index:
            md.append(f"## #{rec['rank']} {rec.get('bundle','')}")
            md.append("")
            md.append(
                f"- excess_mb={safe_float(rec.get('excess_mb')) or 0.0:.3f} "
                f"ratio_x={safe_float(rec.get('ratio_x')) or 0.0:.2f} "
                f"pixel_map_id={rec.get('pixel_map_id') or ''} "
                f"task={rec.get('task_dir') or ''} step={rec.get('step_index') or ''}"
            )
            paths = rec.get("paths") or {}
            if isinstance(paths, dict) and paths.get("annotated"):
                md.append("")
                p = str(paths["annotated"])
                md.append(f"![]({p.removeprefix('samples/')})")
            elif isinstance(paths, dict) and paths.get("raw"):
                md.append("")
                p = str(paths["raw"])
                md.append(f"![]({p.removeprefix('samples/')})")
            md.append("")
        (samples_dir / "index.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # Markdown report
    report_md: list[str] = []
    report_md.append("# 批量测试：大图小用统计分析")
    report_md.append("")
    report_md.append(f"- batch_dir: `{batch_dir}`")
    report_md.append(f"- runs: {len(runs)}")
    report_md.append(f"- apps: {len(app_runs)}")
    report_md.append(f"- unique issues (by key): {len(unique_issues_sorted)}")
    report_md.append(f"- total_excess_mb (unique issues sum): {total_excess_mb:.3f}")
    if duration_s_vals_sorted:
        report_md.append(
            f"- run duration (s): p50={(_quantile(duration_s_vals_sorted,0.5) or 0.0):.1f} "
            f"p90={(_quantile(duration_s_vals_sorted,0.9) or 0.0):.1f} "
            f"max={max(duration_s_vals_sorted):.1f}"
        )
    if status_counter:
        report_md.append(f"- run status: {dict(status_counter)}")
    report_md.append("")
    report_md.append("## 0. 分析方法（数据来源与去重规则）")
    report_md.append("")
    report_md.append("- 数据来源：逐个读取 `meta.json`（run 信息）与 `image_size_all_issues.json` / `image_size_summary.json`（检测结果）。")
    report_md.append("- 去重目标：同一 app 跨任务去重（避免同一 Image 在多个步骤/任务重复出现导致统计膨胀）。")
    report_md.append("- 去重 key：优先 `pixel_map_id`；若缺失，则使用 `frame_rect_str` + `RenderedImageInfo` 的 Width/Height/RowStride/RowBytes/ByteCount 组合签名。")
    report_md.append("")
    report_md.append("## 1. 总览图表")
    report_md.append("")
    report_md.append("![](plots/top_apps_total_excess_mb.png)")
    report_md.append("")
    report_md.append("![](plots/top_apps_unique_issues.png)")
    report_md.append("")
    report_md.append("![](plots/hist_excess_mb.png)")
    report_md.append("")
    report_md.append("![](plots/hist_ratio_x.png)")
    report_md.append("")
    report_md.append("![](plots/top_rendered_sizes.png)")
    report_md.append("")
    report_md.append("![](plots/top_frame_sizes.png)")
    report_md.append("")
    report_md.append("![](plots/top_rendered_frame_pairs.png)")
    report_md.append("")

    report_md.append("## 1.1 分布统计（全局，unique issues）")
    report_md.append("")

    def _fmt(x: float | None) -> str:
        return "-" if x is None else f"{x:.3f}"

    report_md.append("| metric | p50 | p90 | p99 | max |")
    report_md.append("|---|---:|---:|---:|---:|")
    report_md.append(
        f"| excess_mb | {_fmt(_quantile(excess_vals_sorted,0.5))} | {_fmt(_quantile(excess_vals_sorted,0.9))} | {_fmt(_quantile(excess_vals_sorted,0.99))} | {_fmt(max(excess_vals_sorted) if excess_vals_sorted else None)} |"
    )
    report_md.append(
        f"| ratio_x | {_fmt(_quantile(ratio_vals_sorted,0.5))} | {_fmt(_quantile(ratio_vals_sorted,0.9))} | {_fmt(_quantile(ratio_vals_sorted,0.99))} | {_fmt(max(ratio_vals_sorted) if ratio_vals_sorted else None)} |"
    )
    report_md.append("")

    def _count_ge(vals: list[float], th: float) -> int:
        return sum(1 for v in vals if v >= th)

    report_md.append("| threshold | issues >= threshold |")
    report_md.append("|---:|---:|")
    for th in (0.1, 0.5, 1.0, 5.0, 10.0, 50.0, 100.0):
        report_md.append(f"| {th:.1f}MB | {_count_ge(excess_vals, th)} |")
    report_md.append("")

    report_md.append("## 1.2 高频尺寸/配对（Top）")
    report_md.append("")
    report_md.append("### Rendered size（Top）")
    report_md.append("")
    report_md.append("| rank | rendered_size | count |")
    report_md.append("|---:|---|---:|")
    for i, (k, v) in enumerate(top_rendered[: min(10, len(top_rendered))], 1):
        report_md.append(f"| {i} | {k} | {v} |")
    report_md.append("")

    report_md.append("### Frame size（Top）")
    report_md.append("")
    report_md.append("| rank | frame_size | count |")
    report_md.append("|---:|---|---:|")
    for i, (k, v) in enumerate(top_frame[: min(10, len(top_frame))], 1):
        report_md.append(f"| {i} | {k} | {v} |")
    report_md.append("")

    report_md.append("### Rendered -> Frame（Top）")
    report_md.append("")
    report_md.append("| rank | pair | count |")
    report_md.append("|---:|---|---:|")
    for i, (k, v) in enumerate(top_pairs[: min(10, len(top_pairs))], 1):
        report_md.append(f"| {i} | {k} | {v} |")
    report_md.append("")

    report_md.append("## 2. Top apps（按浪费内存）")
    report_md.append("")
    report_md.append("| rank | bundle | runs | tasks | unique_issues | total_excess_mb |")
    report_md.append("|---:|---|---:|---:|---:|---:|")
    for i, r in enumerate(app_rows[:top_n], 1):
        report_md.append(
            f"| {i} | {r['bundle']} | {r['runs']} | {r['tasks']} | {r['unique_issues']} | {r['total_excess_mb']} |"
        )
    report_md.append("")

    report_md.append("## 3. Top issues（全局，按单个 issue 浪费）")
    report_md.append("")
    report_md.append("| rank | bundle | excess_mb | ratio_x | pixel_map_id | run_id | task | step |")
    report_md.append("|---:|---|---:|---:|---|---|---:|---:|")
    for i, it in enumerate(unique_issues_sorted[:top_n], 1):
        report_md.append(
            f"| {i} | {it.get('_bundle','')} | {safe_float(it.get('excess_mb')) or 0.0:.3f} | "
            f"{safe_float(it.get('ratio_x')) or 0.0:.2f} | {it.get('pixel_map_id') or ''} | "
            f"{it.get('_run_id') or ''} | {safe_int(it.get('_task_dir')[-2:]) if isinstance(it.get('_task_dir'), str) and it.get('_task_dir','').startswith('task') else ''} | "
            f"{it.get('step_index') or ''} |"
        )
    report_md.append("")

    report_md.append("## 4. 规律与观察（基于统计结果）")
    report_md.append("")
    report_md.append("- `hist_excess_mb.png` 通常呈明显长尾：少数大问题贡献了大部分浪费，优先从 Top issues 入手收益最高。")
    report_md.append("- `top_rendered_sizes.png` 常出现接近屏幕尺寸或超大正方形（4k/6k）解码，随后在 UI 中以小尺寸展示。")
    report_md.append("- `top_rendered_frame_pairs.png` 直接展示“哪个大尺寸被缩略成哪个常见控件尺寸”，便于回到资源/代码定位来源。")
    report_md.append("- 若同一 `pixel_map_id` 在同一 app 多步骤/多任务复现，通常意味着资源被复用（或缓存未释放），应重点排查缩放策略与缓存生命周期。")
    if samples_n > 0:
        report_md.append(f"- 截图样例：`samples/index.md`（Top {samples_n}，按单个 issue 浪费排序）。")
    report_md.append("")

    report_md.append("## 5. 数据文件")
    report_md.append("")
    report_md.append("- `data/apps_summary.csv`：每个 app 的 runs/tasks/unique_issues/total_excess_mb")
    report_md.append("- `data/unique_issues.csv`：全局去重后的 issues 明细（含 run_id、截图文件名等引用）")
    report_md.append("- `data/unique_issues.json`：同上 JSON")
    report_md.append("")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text("\n".join(report_md) + "\n", encoding="utf-8")

    # Small console summary
    print(f"Wrote: {out_dir/'report.md'}")
    print(f"Wrote plots: {out_plots}")
    print(f"Wrote data: {out_data}")
    if samples_n > 0:
        print(f"Wrote samples: {samples_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
