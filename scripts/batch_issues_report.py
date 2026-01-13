#!/usr/bin/env python3
"""
Analyze image size issues discovered per step across batch runs.

Reads step-*.image_issues.json files and plots cumulative issue count curves.
Supports multiple directories for comparison.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_batch_dir(raw: str) -> Path:
    p = Path(raw).expanduser()
    if p.is_dir():
        return p
    if str(p).replace("\\", "/").startswith("web_runs/"):
        alt = REPO_ROOT / "docs" / "deploy" / str(p)
        if alt.is_dir():
            return alt
    alt2 = REPO_ROOT / "docs" / "deploy" / "web_runs" / str(raw)
    if alt2.is_dir():
        return alt2
    raise SystemExit(f"Batch dir not found: {raw}")


@dataclass
class RunIssueData:
    run_dir: Path
    bundle_name: str
    task_index: int | None
    max_steps: int
    issues_per_step: dict[int, int]  # step_index -> issue_count
    total_excess_mb_per_step: dict[int, float]  # step_index -> total_excess_mb


def collect_run_issues(run_dir: Path) -> RunIssueData | None:
    """Collect issue data from a single run directory."""
    meta_path = run_dir / "meta.json"
    if not meta_path.exists():
        return None

    try:
        meta = read_json(meta_path)
    except Exception:
        return None

    bundle = str(meta.get("bundle_name") or meta.get("bundle") or "").strip()
    if not bundle:
        return None

    max_steps = int(meta.get("max_steps") or meta.get("steps") or 20)
    task_index = meta.get("task_index")

    files_dir = run_dir / "files"
    issues_per_step: dict[int, int] = defaultdict(int)
    excess_mb_per_step: dict[int, float] = defaultdict(float)

    # Read step-*.image_issues.json files
    if files_dir.exists():
        for f in files_dir.glob("step-*.image_issues.json"):
            match = re.match(r"step-(\d+)\.image_issues\.json", f.name)
            if not match:
                continue
            step_idx = int(match.group(1))
            try:
                issues = read_json(f)
                if isinstance(issues, list):
                    issues_per_step[step_idx] = len(issues)
                    excess_mb_per_step[step_idx] = sum(
                        float(i.get("excess_mb") or 0) for i in issues if isinstance(i, dict)
                    )
            except Exception:
                continue

    return RunIssueData(
        run_dir=run_dir,
        bundle_name=bundle,
        task_index=task_index,
        max_steps=max_steps,
        issues_per_step=dict(issues_per_step),
        total_excess_mb_per_step=dict(excess_mb_per_step),
    )


def collect_batch_issues(batch_dir: Path) -> list[RunIssueData]:
    """Collect issue data from all runs in a batch directory."""
    runs: list[RunIssueData] = []
    for meta_path in sorted(batch_dir.rglob("meta.json")):
        run_dir = meta_path.parent
        data = collect_run_issues(run_dir)
        if data:
            runs.append(data)
    return runs


def compute_total_cumulative_issues(runs: list[RunIssueData], max_step: int = 20) -> list[tuple[int, int]]:
    """Compute total cumulative issue counts per step across all runs."""
    step_totals: dict[int, int] = defaultdict(int)

    for run in runs:
        for step, count in run.issues_per_step.items():
            if step <= max_step:
                step_totals[step] += count

    # Build cumulative
    result = []
    cumulative = 0
    for step in range(1, max_step + 1):
        cumulative += step_totals.get(step, 0)
        result.append((step, cumulative))
    return result


def compute_total_cumulative_excess(runs: list[RunIssueData], max_step: int = 20) -> list[tuple[int, float]]:
    """Compute total cumulative excess MB per step across all runs."""
    step_totals: dict[int, float] = defaultdict(float)

    for run in runs:
        for step, excess in run.total_excess_mb_per_step.items():
            if step <= max_step:
                step_totals[step] += excess

    # Build cumulative
    result = []
    cumulative = 0.0
    for step in range(1, max_step + 1):
        cumulative += step_totals.get(step, 0)
        result.append((step, cumulative))
    return result


def plot_issues_comparison(
    batches_data: list[tuple[str, list[tuple[int, int]]]],
    out_path: Path,
) -> None:
    """Plot cumulative issue curves for multiple batches."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed, skipping chart generation")
        return

    fig, ax = plt.subplots(figsize=(10, 6))

    for batch_id, cumulative in batches_data:
        if cumulative:
            steps = [x[0] for x in cumulative]
            values = [x[1] for x in cumulative]
            ax.plot(steps, values, marker='o', markersize=4, label=batch_id, linewidth=2)

    ax.set_xlabel("Step")
    ax.set_ylabel("Total Cumulative Issues")
    ax.set_title("Cumulative Image Size Issues per Step")
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_xticks(range(1, 21))

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()
    print(f"wrote: {out_path}")


def plot_excess_mb_comparison(
    batches_data: list[tuple[str, list[tuple[int, float]]]],
    out_path: Path,
) -> None:
    """Plot cumulative excess MB curves for multiple batches."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return

    fig, ax = plt.subplots(figsize=(10, 6))

    for batch_id, avg_cumulative in batches_data:
        if avg_cumulative:
            steps = [x[0] for x in avg_cumulative]
            values = [x[1] for x in avg_cumulative]
            ax.plot(steps, values, marker='o', markersize=4, label=batch_id, linewidth=2)

    ax.set_xlabel("Step")
    ax.set_ylabel("Average Cumulative Excess MB")
    ax.set_title("Cumulative Excess Memory per Step")
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_xticks(range(1, 21))

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()
    print(f"wrote: {out_path}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Analyze image size issues per step. Supports multiple directories for comparison."
    )
    p.add_argument("batch_dirs", nargs="+", help="Batch dirs to analyze")
    p.add_argument(
        "--out-dir",
        default=str((REPO_ROOT / "docs" / "deploy" / "batch_app_test").resolve()),
        help="Output directory for report files.",
    )
    p.add_argument("--prefix", default="", help="Optional filename prefix.")
    p.add_argument("--max-step", type=int, default=20, help="Max step to analyze (default 20).")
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

    all_batches: list[tuple[str, list[RunIssueData]]] = []
    for batch_dir in batch_dirs:
        batch_id = batch_dir.name
        runs = collect_batch_issues(batch_dir)
        all_batches.append((batch_id, runs))
        print(f"[{batch_id}] collected {len(runs)} runs")

    # Compute stats and generate reports
    batches_total_issues: list[tuple[str, list[tuple[int, int]]]] = []
    batches_total_excess: list[tuple[str, list[tuple[int, float]]]] = []

    report_lines: list[str] = []
    report_lines.append("# Image Size Issues Report\n")
    report_lines.append(f"- generated_at: {iso_now()}")
    report_lines.append(f"- batches: {len(all_batches)}\n")

    report_lines.append("## Summary\n")
    report_lines.append("| batch_id | runs | total_issues | total_excess_mb |")
    report_lines.append("|---|---:|---:|---:|")

    for batch_id, runs in all_batches:
        cumulative_issues = compute_total_cumulative_issues(runs, args.max_step)
        batches_total_issues.append((batch_id, cumulative_issues))

        cumulative_excess = compute_total_cumulative_excess(runs, args.max_step)
        batches_total_excess.append((batch_id, cumulative_excess))

        # Summary stats
        total_issues = sum(sum(r.issues_per_step.values()) for r in runs)
        total_excess = sum(sum(r.total_excess_mb_per_step.values()) for r in runs)

        report_lines.append(
            f"| {batch_id} | {len(runs)} | {total_issues} | {total_excess:.1f} |"
        )

    report_lines.append("\n## Total Cumulative Issues per Step\n")
    header = "| step | " + " | ".join(b[0] for b in batches_total_issues) + " |"
    sep = "|---:|" + "|".join("---:" for _ in batches_total_issues) + "|"
    report_lines.append(header)
    report_lines.append(sep)

    for step in range(1, args.max_step + 1):
        row = [str(step)]
        for _, cumulative in batches_total_issues:
            val = next((v for s, v in cumulative if s == step), 0)
            row.append(str(val))
        report_lines.append("| " + " | ".join(row) + " |")

    # Write report
    comparison_id = "_vs_".join(b[0] for b in all_batches)
    out_md = out_dir / f"{prefix}issues_report_{comparison_id}.md"
    out_md.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    print(f"wrote: {out_md}")

    # Generate charts
    if not args.no_chart and len(all_batches) > 0:
        chart_path = out_dir / f"{prefix}issues_cumulative_{comparison_id}.png"
        plot_issues_comparison(batches_total_issues, chart_path)

        chart_excess_path = out_dir / f"{prefix}excess_mb_cumulative_{comparison_id}.png"
        plot_excess_mb_comparison(batches_total_excess, chart_excess_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
