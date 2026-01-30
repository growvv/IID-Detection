#!/usr/bin/env python3
"""
Merge two WebRuns batch folders (base + reruns) into a new batch folder.

Expected directory structure:
  <batch_dir>/
    <app_dir>/
      task01/
        meta.json
        events.ndjson
        files/
      task02/
      ...

Default merge rule:
  - If a task exists only in one dir -> keep it.
  - If a task exists in both:
      - keep dir1 if dir1/meta.json has status == PASS
      - otherwise use dir2 (rerun)

This matches the common workflow:
  - dir1 contains the first full batch
  - dir2 contains reruns for tasks that didn't PASS in dir1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal


TASK_RE = re.compile(r"^task\d+$")
PASS_STATUS = "PASS"


def _iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_status(task_dir: Path) -> str:
    meta_path = task_dir / "meta.json"
    if not meta_path.exists():
        return "NO_META"
    try:
        meta = _read_json(meta_path)
    except Exception:
        return "BAD_META"
    if not isinstance(meta, dict):
        return "BAD_META"
    status = str(meta.get("status") or "").strip()
    return status or "UNKNOWN"


def _iter_tasks(batch_dir: Path) -> dict[tuple[str, str], Path]:
    tasks: dict[tuple[str, str], Path] = {}
    if not batch_dir.exists():
        return tasks
    for app_dir in batch_dir.iterdir():
        if not app_dir.is_dir():
            continue
        for task_dir in app_dir.iterdir():
            if not task_dir.is_dir():
                continue
            if not TASK_RE.match(task_dir.name):
                continue
            tasks[(app_dir.name, task_dir.name)] = task_dir
    return tasks


@dataclass(frozen=True)
class Pick:
    app: str
    task: str
    picked: Literal["dir1", "dir2"]
    status_dir1: str | None
    status_dir2: str | None
    src_path: Path
    dest_path: Path


def _default_out_dir(dir1: Path, dir2: Path) -> Path:
    parent = dir1.parent if dir1.parent.exists() else Path(".")
    base_name = f"merged_{dir1.name}__{dir2.name}"
    candidate = parent / base_name
    if not candidate.exists():
        return candidate
    # Avoid clobbering: add a timestamp suffix.
    return parent / f"{base_name}__{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Merge two batch folders under docs/deploy/web_runs into a new folder, "
            "keeping PASS tasks from dir1 and replacing non-PASS with dir2 when present."
        )
    )
    p.add_argument("--dir1", required=True, help="Base batch dir (first run).")
    p.add_argument("--dir2", required=True, help="Rerun batch dir (retries for failures).")
    p.add_argument("--out-dir", default="", help="Output batch dir (default: auto under dir1 parent).")
    p.add_argument(
        "--prefer-dir2",
        action="store_true",
        help="If set, always pick dir2 when the task exists in both dirs.",
    )
    p.add_argument(
        "--pass-status",
        default=PASS_STATUS,
        help=f"Status considered PASS (default: {PASS_STATUS}).",
    )
    p.add_argument("--overwrite", action="store_true", help="Delete out-dir first if it already exists.")
    p.add_argument("--dry-run", action="store_true", help="Print planned changes without copying.")
    return p.parse_args(argv)


def _rm_tree(path: Path) -> None:
    # shutil.rmtree can choke on readonly files on Windows unless we clear the flag.
    def onerror(func, p, exc_info):  # type: ignore[no-untyped-def]
        try:
            os.chmod(p, 0o666)
        except Exception:
            pass
        func(p)

    shutil.rmtree(path, onerror=onerror)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)
    dir1 = Path(args.dir1).expanduser()
    dir2 = Path(args.dir2).expanduser()

    if not dir1.is_dir():
        print(f"dir1 not found or not a directory: {dir1}", file=sys.stderr)
        return 2
    if not dir2.is_dir():
        print(f"dir2 not found or not a directory: {dir2}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir).expanduser() if args.out_dir else _default_out_dir(dir1, dir2)
    out_dir = out_dir.resolve()

    if out_dir.exists():
        if not args.overwrite:
            print(f"out-dir already exists (use --overwrite): {out_dir}", file=sys.stderr)
            return 2
        if not args.dry_run:
            _rm_tree(out_dir)

    pass_status = str(args.pass_status or PASS_STATUS).strip() or PASS_STATUS

    dir1_tasks = _iter_tasks(dir1)
    dir2_tasks = _iter_tasks(dir2)
    all_keys = sorted(set(dir1_tasks) | set(dir2_tasks), key=lambda k: (k[0], k[1]))

    picks: list[Pick] = []
    counts: dict[str, int] = {"picked_dir1": 0, "picked_dir2": 0, "both_exist": 0, "only_dir1": 0, "only_dir2": 0}
    for app, task in all_keys:
        t1 = dir1_tasks.get((app, task))
        t2 = dir2_tasks.get((app, task))

        s1: str | None = _read_status(t1) if t1 else None
        s2: str | None = _read_status(t2) if t2 else None

        if t1 and not t2:
            picked: Literal["dir1", "dir2"] = "dir1"
            src = t1
            counts["only_dir1"] += 1
        elif t2 and not t1:
            picked = "dir2"
            src = t2
            counts["only_dir2"] += 1
        else:
            counts["both_exist"] += 1
            assert t1 is not None and t2 is not None
            if args.prefer_dir2:
                picked = "dir2"
                src = t2
            else:
                if s1 == pass_status:
                    picked = "dir1"
                    src = t1
                else:
                    picked = "dir2"
                    src = t2

        dest = out_dir / app / task
        picks.append(
            Pick(
                app=app,
                task=task,
                picked=picked,
                status_dir1=s1,
                status_dir2=s2,
                src_path=src,
                dest_path=dest,
            )
        )
        counts["picked_dir1" if picked == "dir1" else "picked_dir2"] += 1

    print(f"[merge] dir1={dir1}")
    print(f"[merge] dir2={dir2}")
    print(f"[merge] out={out_dir}")
    print(
        "[merge] counts="
        + ", ".join(
            [
                f"tasks={len(picks)}",
                f"picked_dir1={counts['picked_dir1']}",
                f"picked_dir2={counts['picked_dir2']}",
                f"both_exist={counts['both_exist']}",
                f"only_dir1={counts['only_dir1']}",
                f"only_dir2={counts['only_dir2']}",
            ]
        )
    )

    for p in picks:
        if p.picked == "dir2" and p.status_dir1 == pass_status and not args.prefer_dir2:
            # This should be rare; keep it visible.
            print(
                f"[warn] picked dir2 but dir1 is PASS: {p.app}/{p.task} dir1={p.status_dir1} dir2={p.status_dir2}"
            )

    if args.dry_run:
        for p in picks:
            print(
                f"{p.app}/{p.task} <- {p.picked}"
                f" (dir1={p.status_dir1 or '-'} dir2={p.status_dir2 or '-'})"
            )
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for p in picks:
        p.dest_path.parent.mkdir(parents=True, exist_ok=True)
        if p.dest_path.exists():
            _rm_tree(p.dest_path)
        shutil.copytree(p.src_path, p.dest_path)

    report = {
        "created_at": _iso_now(),
        "dir1": str(dir1.resolve()),
        "dir2": str(dir2.resolve()),
        "out_dir": str(out_dir),
        "rules": {
            "pass_status": pass_status,
            "prefer_dir2": bool(args.prefer_dir2),
            "if_both_exist": "keep dir1 if PASS else dir2",
        },
        "counts": counts,
        "tasks": [
            {
                "app": p.app,
                "task": p.task,
                "picked": p.picked,
                "status_dir1": p.status_dir1,
                "status_dir2": p.status_dir2,
                "src_path": str(p.src_path),
            }
            for p in picks
        ],
    }
    (out_dir / "MERGE_REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[merge] done. report={out_dir / 'MERGE_REPORT.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

