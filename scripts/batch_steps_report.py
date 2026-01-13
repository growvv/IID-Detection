#!/usr/bin/env python3
"""
Summarize batch run step counts from Web UI-compatible runs.

Reads `meta.json` under a batch directory like:
  docs/deploy/web_runs/<batch_ts>/<app_dir>/taskXX/meta.json

Outputs a JSON + Markdown report that focuses on:
  - configured `max_steps`
  - actual `steps`
per app (`bundle_name`).

Supports multiple directories for comparison with combined charts.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def safe_int(v: Any) -> int | None:
    try:
        if v is None:
            return None
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            return int(v)
        s = str(v).strip()
        if not s:
            return None
        return int(float(s))
    except Exception:
        return None


def percentile(sorted_vals: list[int], p: float) -> int | None:
    if not sorted_vals:
        return None
    p = max(0.0, min(1.0, float(p)))
    # nearest-rank
    k = int((len(sorted_vals) * p + 0.999999999) - 1)
    k = max(0, min(len(sorted_vals) - 1, k))
    return sorted_vals[k]


def median(sorted_vals: list[int]) -> int | None:
    if not sorted_vals:
        return None
    n = len(sorted_vals)
    mid = n // 2
    if n % 2 == 1:
        return sorted_vals[mid]
    return int(round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2))


@dataclass
class RunRow:
    run_id: str
    bundle_name: str
    task_index: int | None
    status: str
    max_steps: int | None
    steps: int | None
    run_dir: str


def resolve_batch_dir(raw: str) -> Path:
    p = Path(raw).expanduser()
    if p.is_dir():
        return p
    # Allow passing "web_runs/<batch_id>".
    if str(p).replace("\\", "/").startswith("web_runs/"):
        alt = REPO_ROOT / "docs" / "deploy" / str(p)
        if alt.is_dir():
            return alt
    # Allow passing only batch id like "20260105_175023".
    alt2 = REPO_ROOT / "docs" / "deploy" / "web_runs" / str(raw)
    if alt2.is_dir():
        return alt2
    raise SystemExit(f"Batch dir not found: {raw}")


def collect_rows(batch_dir: Path) -> list[RunRow]:
    """Collect all run rows from a batch directory."""
    meta_paths = sorted(batch_dir.rglob("meta.json"))
    rows: list[RunRow] = []
    for mp in meta_paths:
        try:
            meta = read_json(mp)
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue
        bundle = str(meta.get("bundle_name") or meta.get("bundle") or "").strip()
        if not bundle:
            continue
        rows.append(
            RunRow(
                run_id=str(meta.get("run_id") or "").strip() or mp.parent.as_posix(),
                bundle_name=bundle,
                task_index=safe_int(meta.get("task_index")),
                status=str(meta.get("status") or "").strip() or "UNKNOWN",
                max_steps=safe_int(meta.get("max_steps")),
                steps=safe_int(meta.get("steps")),
                run_dir=str(mp.parent),
            )
        )
    return rows


def compute_stats(rows: list[RunRow]) -> dict[str, Any]:
    """Compute statistics for a list of rows."""
    by_bundle: dict[str, list[RunRow]] = {}
    for r in rows:
        by_bundle.setdefault(r.bundle_name, []).append(r)

    apps: list[dict[str, Any]] = []
    total_runs = len(rows)
    total_steps: list[int] = [r.steps for r in rows if isinstance(r.steps, int)]
    total_steps_sorted = sorted(total_steps)

    overall = {
        "runs": total_runs,
        "steps_known": len(total_steps_sorted),
        "steps_min": min(total_steps_sorted) if total_steps_sorted else None,
        "steps_p50": median(total_steps_sorted),
        "steps_p95": percentile(total_steps_sorted, 0.95),
        "steps_max": max(total_steps_sorted) if total_steps_sorted else None,
        "steps_avg": round(sum(total_steps_sorted) / len(total_steps_sorted), 3) if total_steps_sorted else None,
    }

    for bundle, items in sorted(by_bundle.items(), key=lambda kv: kv[0]):
        steps = [r.steps for r in items if isinstance(r.steps, int)]
        steps_sorted = sorted(steps)
        max_steps_vals = [r.max_steps for r in items if isinstance(r.max_steps, int)]
        max_steps_mode: int | None = None
        if max_steps_vals:
            counts: dict[int, int] = {}
            for v in max_steps_vals:
                counts[v] = counts.get(v, 0) + 1
            max_steps_mode = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

        status_counts: dict[str, int] = {}
        hit_max = 0
        for r in items:
            status_counts[r.status] = status_counts.get(r.status, 0) + 1
            if isinstance(r.steps, int) and isinstance(r.max_steps, int) and r.steps >= r.max_steps:
                hit_max += 1

        apps.append(
            {
                "bundle_name": bundle,
                "runs": len(items),
                "max_steps": max_steps_mode,
                "hit_max_steps_runs": hit_max,
                "status_counts": status_counts,
                "steps": {
                    "known": len(steps_sorted),
                    "min": min(steps_sorted) if steps_sorted else None,
                    "p50": median(steps_sorted),
                    "p95": percentile(steps_sorted, 0.95),
                    "max": max(steps_sorted) if steps_sorted else None,
                    "avg": round(sum(steps_sorted) / len(steps_sorted), 3) if steps_sorted else None,
                },
                "runs_detail": [
                    {
                        "task_index": r.task_index,
                        "run_id": r.run_id,
                        "status": r.status,
                        "max_steps": r.max_steps,
                        "steps": r.steps,
                        "run_dir": r.run_dir,
                    }
                    for r in sorted(items, key=lambda x: (x.task_index or 0, x.run_id))
                ],
            }
        )

    return {"overall": overall, "apps": apps, "total_steps_sorted": total_steps_sorted}


def plot_comparison(batches_data: list[tuple[str, list[int]]], out_path: Path) -> None:
    """Plot step distribution comparison for multiple batches."""
    try:
        import matplotlib.pyplot as plt
        import matplotlib
        matplotlib.use("Agg")
    except ImportError:
        print("matplotlib not installed, skipping chart generation")
        return

    fig, axes = plt.subplots(1, 2, figsize=(14, 5))

    # Find max step across all batches
    all_steps = [s for _, steps in batches_data for s in steps if steps]
    if not all_steps:
        plt.close()
        return
    max_step = max(all_steps)

    # Chart 1: Step distribution histogram
    ax1 = axes[0]
    for batch_id, steps in batches_data:
        if steps:
            ax1.hist(steps, bins=range(1, max_step + 2),
                     alpha=0.5, label=batch_id, edgecolor='black', linewidth=0.5)
    ax1.set_xlabel("Steps")
    ax1.set_ylabel("Count")
    ax1.set_title("Step Distribution Comparison")
    ax1.legend()
    ax1.grid(True, alpha=0.3)

    # Chart 2: CDF (Cumulative Distribution Function)
    ax2 = axes[1]
    for batch_id, steps in batches_data:
        if steps:
            sorted_steps = sorted(steps)
            cdf = [(i + 1) / len(sorted_steps) for i in range(len(sorted_steps))]
            ax2.plot(sorted_steps, cdf, marker='.', markersize=3, label=batch_id, linewidth=1.5)
    ax2.set_xlabel("Steps")
    ax2.set_ylabel("Cumulative Probability")
    ax2.set_title("Step CDF Comparison")
    ax2.legend()
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()
    print(f"wrote: {out_path}")


def plot_per_app_comparison(batches_apps: list[tuple[str, list[dict]]], out_path: Path) -> None:
    """Plot per-app step comparison across batches."""
    try:
        import matplotlib.pyplot as plt
        import matplotlib
        matplotlib.use("Agg")
    except ImportError:
        return

    # Collect all bundle names
    all_bundles: set[str] = set()
    for _, apps in batches_apps:
        for app in apps:
            all_bundles.add(app["bundle_name"])
    all_bundles_sorted = sorted(all_bundles)

    if not all_bundles_sorted:
        return

    # Prepare data
    batch_ids = [b[0] for b in batches_apps]
    x = range(len(all_bundles_sorted))
    width = 0.8 / len(batch_ids)

    fig, ax = plt.subplots(figsize=(max(12, len(all_bundles_sorted) * 0.8), 6))

    for i, (batch_id, apps) in enumerate(batches_apps):
        app_map = {a["bundle_name"]: a for a in apps}
        avgs = []
        for bundle in all_bundles_sorted:
            if bundle in app_map and app_map[bundle]["steps"]["avg"] is not None:
                avgs.append(app_map[bundle]["steps"]["avg"])
            else:
                avgs.append(0)
        offset = (i - len(batch_ids) / 2 + 0.5) * width
        ax.bar([xi + offset for xi in x], avgs, width, label=batch_id, alpha=0.8)

    ax.set_xlabel("App (bundle_name)")
    ax.set_ylabel("Average Steps")
    ax.set_title("Per-App Average Steps Comparison")
    ax.set_xticks(x)
    ax.set_xticklabels([b.split("_")[0][:15] for b in all_bundles_sorted], rotation=45, ha="right", fontsize=8)
    ax.legend()
    ax.grid(True, alpha=0.3, axis="y")

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()
    print(f"wrote: {out_path}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Summarize per-app steps in batch web_runs directories. Supports multiple directories for comparison.")
    p.add_argument("batch_dirs", nargs="+", help="Batch dirs, e.g. docs/deploy/web_runs/20260105_175023")
    p.add_argument(
        "--out-dir",
        default=str((REPO_ROOT / "docs" / "deploy" / "batch_app_test").resolve()),
        help="Output directory for report files.",
    )
    p.add_argument("--prefix", default="", help="Optional filename prefix.")
    p.add_argument("--no-chart", action="store_true", help="Skip chart generation.")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    batch_dirs = [resolve_batch_dir(d) for d in args.batch_dirs]

    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = (args.prefix or "").strip()
    if prefix and not prefix.endswith("_"):
        prefix += "_"

    all_batches_data: list[tuple[str, Path, list[RunRow], dict[str, Any]]] = []

    for batch_dir in batch_dirs:
        batch_id = batch_dir.name
        rows = collect_rows(batch_dir)
        stats = compute_stats(rows)
        all_batches_data.append((batch_id, batch_dir, rows, stats))

    # Generate individual reports
    for batch_id, batch_dir, rows, stats in all_batches_data:
        payload = {
            "generated_at": iso_now(),
            "batch_dir": str(batch_dir),
            "batch_id": batch_id,
            "overall": stats["overall"],
            "apps": stats["apps"],
        }

        out_json = out_dir / f"{prefix}steps_report_{batch_id}.json"
        out_md = out_dir / f"{prefix}steps_report_{batch_id}.md"

        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        # Markdown
        lines: list[str] = []
        lines.append(f"# Batch Steps Report: {batch_id}\n")
        lines.append(f"- generated_at: {payload['generated_at']}")
        lines.append(f"- batch_dir: `{batch_dir}`")
        lines.append(f"- total_runs: {stats['overall']['runs']} (steps_known={stats['overall']['steps_known']})\n")

        lines.append("## Overall\n")
        lines.append(
            f"- steps_min/p50/p95/max: {stats['overall']['steps_min']}/{stats['overall']['steps_p50']}/{stats['overall']['steps_p95']}/{stats['overall']['steps_max']}"
        )
        lines.append(f"- steps_avg: {stats['overall']['steps_avg']}\n")

        lines.append("## Per App\n")
        lines.append("| bundle_name | runs | max_steps | steps_avg | steps_p95 | hit_max_steps | PASS | FAIL | NEEDS_MANUAL |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")

        for app in stats["apps"]:
            sc = app.get("status_counts") if isinstance(app.get("status_counts"), dict) else {}
            def _c(k: str) -> int:
                v = sc.get(k)
                return int(v) if isinstance(v, int) else 0

            steps_info = app.get("steps") if isinstance(app.get("steps"), dict) else {}
            lines.append(
                "| "
                + " | ".join(
                    [
                        str(app.get("bundle_name") or ""),
                        str(app.get("runs") or 0),
                        str(app.get("max_steps") if app.get("max_steps") is not None else "—"),
                        str(steps_info.get("avg") if steps_info.get("avg") is not None else "—"),
                        str(steps_info.get("p95") if steps_info.get("p95") is not None else "—"),
                        str(app.get("hit_max_steps_runs") or 0),
                        str(_c("PASS")),
                        str(_c("FAIL")),
                        str(_c("NEEDS_MANUAL")),
                    ]
                )
                + " |"
            )

        out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote: {out_json}")
        print(f"wrote: {out_md}")

    # Generate comparison report if multiple batches
    if len(all_batches_data) > 1:
        comparison_id = "_vs_".join(b[0] for b in all_batches_data)

        # Comparison markdown
        cmp_lines: list[str] = []
        cmp_lines.append(f"# Batch Comparison Report\n")
        cmp_lines.append(f"- generated_at: {iso_now()}")
        cmp_lines.append(f"- batches: {len(all_batches_data)}\n")

        cmp_lines.append("## Overall Comparison\n")
        cmp_lines.append("| batch_id | runs | steps_avg | steps_p50 | steps_p95 | steps_max |")
        cmp_lines.append("|---|---:|---:|---:|---:|---:|")
        for batch_id, _, _, stats in all_batches_data:
            o = stats["overall"]
            cmp_lines.append(f"| {batch_id} | {o['runs']} | {o['steps_avg']} | {o['steps_p50']} | {o['steps_p95']} | {o['steps_max']} |")

        cmp_lines.append("\n## Per-App Comparison (steps_avg)\n")

        # Collect all bundles
        all_bundles: set[str] = set()
        for _, _, _, stats in all_batches_data:
            for app in stats["apps"]:
                all_bundles.add(app["bundle_name"])

        header = "| bundle_name | " + " | ".join(b[0] for b in all_batches_data) + " |"
        sep = "|---|" + "|".join("---:" for _ in all_batches_data) + "|"
        cmp_lines.append(header)
        cmp_lines.append(sep)

        for bundle in sorted(all_bundles):
            row = [bundle]
            for _, _, _, stats in all_batches_data:
                app_map = {a["bundle_name"]: a for a in stats["apps"]}
                if bundle in app_map:
                    avg = app_map[bundle]["steps"]["avg"]
                    row.append(str(avg) if avg is not None else "—")
                else:
                    row.append("—")
            cmp_lines.append("| " + " | ".join(row) + " |")

        out_cmp_md = out_dir / f"{prefix}comparison_{comparison_id}.md"
        out_cmp_md.write_text("\n".join(cmp_lines) + "\n", encoding="utf-8")
        print(f"wrote: {out_cmp_md}")

        # Generate charts
        if not args.no_chart:
            batches_steps = [(b[0], b[3]["total_steps_sorted"]) for b in all_batches_data]
            chart_path = out_dir / f"{prefix}comparison_{comparison_id}.png"
            plot_comparison(batches_steps, chart_path)

            batches_apps = [(b[0], b[3]["apps"]) for b in all_batches_data]
            chart_app_path = out_dir / f"{prefix}comparison_apps_{comparison_id}.png"
            plot_per_app_comparison(batches_apps, chart_app_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
