#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import line_chart  # noqa: E402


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


def _safe_int(v: Any) -> int | None:
    try:
        if isinstance(v, bool):
            return None
        x = int(v)
        return x
    except Exception:
        return None


def _safe_float(v: Any) -> float | None:
    try:
        if isinstance(v, bool):
            return None
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _iter_issues(merged: dict[str, Any]) -> Iterable[dict[str, Any]]:
    apps = merged.get("apps")
    if isinstance(apps, dict):
        for _, app in apps.items():
            if not isinstance(app, dict):
                continue
            issues = app.get("issues")
            if not isinstance(issues, list):
                continue
            for issue in issues:
                if isinstance(issue, dict):
                    yield issue
        return

    if isinstance(apps, list):
        for app in apps:
            if not isinstance(app, dict):
                continue
            issues = app.get("issues")
            if not isinstance(issues, list):
                continue
            for issue in issues:
                if isinstance(issue, dict):
                    yield issue


def _resolve_input(path_str: str) -> Path:
    p = Path(path_str)
    if p.exists():
        return p
    # Common typo: merge vs merged
    if "image_size_merge_" in path_str:
        p2 = Path(path_str.replace("image_size_merge_", "image_size_merged_"))
        if p2.exists():
            return p2
    raise FileNotFoundError(str(p))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Aggregate image-size issues by step_index and plot (count + excess_mb sum)."
    )
    ap.add_argument(
        "--input",
        default="docs/deploy/batch_app_test/image_size_merge_20260105_175023.json",
        help="Merged JSON path (default points to batch_app_test).",
    )
    ap.add_argument(
        "--out-dir",
        default="analysis/batch_app_test_step_index_20260105_175023",
        help="Output directory for plots/data.",
    )
    ap.add_argument("--title-prefix", default="batch_app_test", help="Prefix used in plot titles.")
    args = ap.parse_args()

    in_path = _resolve_input(args.input)
    out_dir = Path(args.out_dir)

    merged = _read_json(in_path)
    if not isinstance(merged, dict):
        raise TypeError(f"Unexpected JSON root: {type(merged)}")

    counts: Counter[int] = Counter()
    excess_sum: dict[int, float] = defaultdict(float)

    n_issues = 0
    for issue in _iter_issues(merged):
        step_index = _safe_int(issue.get("step_index"))
        if step_index is None:
            continue
        counts[step_index] += 1
        excess = _safe_float(issue.get("excess_mb"))
        if excess is not None:
            excess_sum[step_index] += float(excess)
        n_issues += 1

    step_indices = sorted(set(counts) | set(excess_sum))
    rows: list[dict[str, Any]] = []
    for s in step_indices:
        rows.append(
            {
                "step_index": s,
                "issue_count": int(counts.get(s, 0)),
                "excess_mb_sum": float(excess_sum.get(s, 0.0)),
            }
        )

    _write_json(out_dir / "data/issues_by_step_index.json", rows)
    _write_csv(out_dir / "data/issues_by_step_index.csv", rows, ["step_index", "issue_count", "excess_mb_sum"])

    xs = [float(r["step_index"]) for r in rows]
    ys_count = [float(r["issue_count"]) for r in rows]
    ys_excess = [float(r["excess_mb_sum"]) for r in rows]

    line_chart(
        xs=xs,
        ys=ys_count,
        title=f"{args.title_prefix}: issue count by step_index (n={n_issues})",
        xlabel="step_index",
        ylabel="issue_count",
        out_path=out_dir / "plots/issues_count_by_step_index.png",
        draw_points=False,
    )
    line_chart(
        xs=xs,
        ys=ys_excess,
        title=f"{args.title_prefix}: excess_mb sum by step_index",
        xlabel="step_index",
        ylabel="excess_mb_sum",
        out_path=out_dir / "plots/issues_excess_mb_sum_by_step_index.png",
        line_color=(34, 197, 94),
        draw_points=False,
    )

    total_excess = sum(ys_excess)
    print(f"input={in_path}")
    print(f"out_dir={out_dir}")
    print(f"steps={len(step_indices)} issues={n_issues} total_excess_mb={total_excess:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

