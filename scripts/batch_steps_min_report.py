#!/usr/bin/env python3
"""
Compute per-app total step counts across multiple batch web_runs directories and
report the per-app minimum total among the batches.

It scans each batch directory like:
  docs/deploy/web_runs/<batch_id>/<app_dir>/taskXX/meta.json

For each app_dir, it sums the step count from each meta.json. The script uses:
  - "step" (preferred, if present)
  - otherwise "steps"

Outputs a Markdown table to a file.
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
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return json.loads(path.read_text(encoding="utf-8-sig"))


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


def extract_step(meta: dict[str, Any]) -> int | None:
    # Prefer "step" if present (per request), fall back to "steps".
    v = meta.get("step")
    out = safe_int(v)
    if out is not None:
        return out
    return safe_int(meta.get("steps"))


@dataclass(frozen=True)
class AppTotals:
    app: str
    sum_steps: int
    meta_files: int
    missing_steps: int


def collect_app_totals(batch_dir: Path) -> dict[str, AppTotals]:
    """Return per-app summed steps for a batch directory."""
    out: dict[str, AppTotals] = {}
    for app_dir in sorted([p for p in batch_dir.iterdir() if p.is_dir()]):
        sum_steps = 0
        meta_files = 0
        missing_steps = 0

        for meta_path in app_dir.rglob("meta.json"):
            meta_files += 1
            try:
                meta = read_json(meta_path)
            except Exception:
                missing_steps += 1
                continue
            if not isinstance(meta, dict):
                missing_steps += 1
                continue
            steps = extract_step(meta)
            if steps is None:
                missing_steps += 1
                continue
            sum_steps += steps

        out[app_dir.name] = AppTotals(
            app=app_dir.name,
            sum_steps=sum_steps,
            meta_files=meta_files,
            missing_steps=missing_steps,
        )
    return out


def format_md_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt_row(row: list[str]) -> str:
        return "| " + " | ".join(row[i].ljust(widths[i]) for i in range(len(headers))) + " |"

    lines = [fmt_row(headers)]
    lines.append("| " + " | ".join("-" * w for w in widths) + " |")
    for row in rows:
        lines.append(fmt_row(row))
    return "\n".join(lines)


def default_out_path(batch_ids: list[str]) -> Path:
    cmp_id = "_vs_".join(batch_ids) if batch_ids else "comparison"
    return (REPO_ROOT / "docs" / "deploy" / "batch_app_test" / f"min_steps_sum_{cmp_id}.md").resolve()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Compare per-app total steps across multiple batch web_runs directories and report per-app minimum totals."
    )
    p.add_argument(
        "batch_dirs",
        nargs="*",
        help="Batch dirs (or ids), e.g. docs/deploy/web_runs/20260105_175023",
    )
    p.add_argument(
        "--out",
        default="",
        help="Output Markdown file path. Default: docs/deploy/batch_app_test/min_steps_sum_<batches>.md",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    raw_dirs = args.batch_dirs or [
        "docs/deploy/web_runs/20260122_034712-monkey",
        "docs/deploy/web_runs/20260123_235824_606992-ktask",
        "docs/deploy/web_runs/20260124_151204-explore30",
    ]
    batch_dirs = [resolve_batch_dir(d) for d in raw_dirs]
    batch_ids = [d.name for d in batch_dirs]

    out_path = Path(args.out).expanduser() if args.out else default_out_path(batch_ids)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    per_batch: list[tuple[str, dict[str, AppTotals]]] = [(bid, collect_app_totals(bdir)) for bid, bdir in zip(batch_ids, batch_dirs)]

    all_apps: set[str] = set()
    for _, totals in per_batch:
        all_apps.update(totals.keys())

    headers = ["app"]
    for bid in batch_ids:
        headers.append(f"{bid} (sum_steps)")
    headers += ["min_sum_steps", "min_batch"]

    rows: list[list[str]] = []
    for app in sorted(all_apps):
        sums: list[tuple[int, str]] = []
        cells: list[str] = [app]
        for bid, totals in per_batch:
            t = totals.get(app)
            if t is None:
                sum_steps = 0
                meta_files = 0
                missing_steps = 0
            else:
                sum_steps = t.sum_steps
                meta_files = t.meta_files
                missing_steps = t.missing_steps
            cell = f"{sum_steps} (meta {meta_files}"
            if missing_steps:
                cell += f", miss {missing_steps}"
            cell += ")"
            cells.append(cell)
            sums.append((sum_steps, bid))
        min_sum, min_bid = min(sums, key=lambda x: x[0]) if sums else (0, "")
        cells += [str(min_sum), min_bid]
        rows.append(cells)

    md_lines: list[str] = []
    md_lines.append("# Batch Per-App Minimum Step Totals\n")
    md_lines.append(f"- generated_at: {iso_now()}")
    md_lines.append("- batches:")
    for bid, bdir in zip(batch_ids, batch_dirs):
        md_lines.append(f"  - {bid}: `{bdir}`")
    md_lines.append("")
    md_lines.append("- step field: prefer `step`, fallback to `steps`")
    md_lines.append("")
    md_lines.append(format_md_table(headers, rows))
    md_lines.append("")

    out_path.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"wrote: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
