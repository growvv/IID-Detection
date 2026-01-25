#!/usr/bin/env python3
"""
Batch rename task folders under app subfolders.

Directory structure:
  <root>/
    <appA>/task01/
    <appA>/task02/
    <appB>/task01/
    ...
"""

from __future__ import annotations

import argparse
from collections import Counter
import os
import re
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path


TASK_RE = re.compile(r"^task(?P<num>\d+)$")


@dataclass(frozen=True)
class TaskDir:
    path: Path
    name: str
    num: int
    digits: int


def normcase_resolved(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def collect_task_dirs(app_dir: Path) -> list[TaskDir]:
    tasks: list[TaskDir] = []
    for child in app_dir.iterdir():
        if not child.is_dir():
            continue
        m = TASK_RE.match(child.name)
        if not m:
            continue
        num_text = m.group("num")
        try:
            num = int(num_text)
        except Exception:
            continue
        tasks.append(TaskDir(path=child, name=child.name, num=num, digits=len(num_text)))
    return tasks


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Batch rename task folders under app subfolders. "
            "Example: docs/deploy/web_runs/<batch_ts>/<app>/taskXX/"
        )
    )
    p.add_argument("--root-dir", required=True, help="Root dir containing app subfolders.")
    p.add_argument("--start-index", type=int, required=True, help="New start task index, e.g. 11.")
    p.add_argument(
        "--pad",
        type=int,
        default=2,
        help="Minimum zero padding width for task numbers (default: 2).",
    )
    p.add_argument(
        "--sequential",
        action="store_true",
        help="Renumber tasks as a contiguous sequence starting from --start-index.",
    )
    p.add_argument("--dry-run", action="store_true", help="Print planned changes without renaming.")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    root_dir = Path(args.root_dir).expanduser()
    if not root_dir.is_dir():
        print(f"Root dir not found: {root_dir}", file=sys.stderr)
        return 2

    start_index = int(args.start_index)
    if start_index < 1:
        print("--start-index must be >= 1", file=sys.stderr)
        return 2

    pad = int(args.pad)
    if pad < 0:
        print("--pad must be >= 0", file=sys.stderr)
        return 2

    app_dirs = sorted([p for p in root_dir.iterdir() if p.is_dir()], key=lambda p: p.name)
    if not app_dirs:
        print(f"No app subfolders found under: {root_dir}")
        return 0

    for app_dir in app_dirs:
        task_dirs = collect_task_dirs(app_dir)
        if not task_dirs:
            continue

        ordered = sorted(task_dirs, key=lambda t: (t.num, t.name))
        mapping: list[tuple[TaskDir, int]] = []
        if args.sequential:
            for i, t in enumerate(ordered):
                mapping.append((t, start_index + i))
        else:
            min_old = min(t.num for t in ordered)
            offset = start_index - min_old
            for t in ordered:
                mapping.append((t, t.num + offset))

        existing_max_digits = max(t.digits for t in task_dirs)
        new_max = max(new_num for _, new_num in mapping)
        digits_width = max(pad, existing_max_digits, len(str(new_max)))

        full_mapping: list[tuple[TaskDir, int, str]] = []
        for t, new_num in mapping:
            new_name = f"task{new_num:0{digits_width}d}"
            full_mapping.append((t, new_num, new_name))

        to_rename = [(t, new_name) for (t, _new_num, new_name) in full_mapping if t.name != new_name]
        if not to_rename:
            continue

        new_names = [new_name for (_t, _new_num, new_name) in full_mapping]
        dupes = sorted([n for n, c in Counter(new_names).items() if c > 1])
        if dupes:
            print(
                f"Duplicate target names in app '{app_dir.name}': {', '.join(dupes)}",
                file=sys.stderr,
            )
            return 3

        task_paths_set = {normcase_resolved(t.path) for t in task_dirs}
        for _t, _new_num, new_name in full_mapping:
            target_path = app_dir / new_name
            if target_path.exists() and normcase_resolved(target_path) not in task_paths_set:
                print(f"Target already exists and is not a task dir to be renamed: {target_path}", file=sys.stderr)
                return 3

        print(
            f"[app] {app_dir.name} tasks={len(task_dirs)} start={start_index} "
            f"sequential={args.sequential} pad={digits_width}"
        )
        for t, new_name in to_rename:
            print(f"  {t.name} -> {new_name}")

        if args.dry_run:
            print("  (dry-run) skipped renaming.")
            continue

        tmp_prefix = f"__tmp_rename_task_{uuid.uuid4().hex}__"
        temp_pairs: list[tuple[Path, Path]] = []
        for t, new_name in to_rename:
            tmp_name = tmp_prefix + t.name
            tmp_path = app_dir / tmp_name
            if tmp_path.exists():
                print(f"Temp path already exists: {tmp_path}", file=sys.stderr)
                return 3
            final_path = app_dir / new_name
            temp_pairs.append((tmp_path, final_path))
            t.path.rename(tmp_path)

        for tmp_path, final_path in temp_pairs:
            tmp_path.rename(final_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
