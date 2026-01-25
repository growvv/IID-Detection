#!/usr/bin/env python3
"""
Merge two task directories by app, appending task ids.

Directory structure:
  <root>/
    <appA>/task01/
    <appA>/task02/
    <appB>/task01/
    ...

For each app in src_dir, tasks are appended into dest_dir/<app>/ as:
  task{dest_max+1}, task{dest_max+2}, ...
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


TASK_RE = re.compile(r"^task(?P<num>\d+)$")


@dataclass(frozen=True)
class TaskDir:
    path: Path
    name: str
    num: int
    digits: int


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
            "Merge two task directories by app. "
            "Tasks from src are appended to dest with new task ids."
        )
    )
    p.add_argument("--dest-dir", required=True, help="Destination root dir (dir1).")
    p.add_argument("--src-dir", required=True, help="Source root dir (dir2).")
    p.add_argument(
        "--pad",
        type=int,
        default=2,
        help="Minimum zero padding width for task numbers (default: 2).",
    )
    p.add_argument("--move", action="store_true", help="Move tasks instead of copying.")
    p.add_argument("--dry-run", action="store_true", help="Print planned changes without copying/moving.")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    dest_root = Path(args.dest_dir).expanduser()
    src_root = Path(args.src_dir).expanduser()

    if not dest_root.is_dir():
        print(f"Dest dir not found: {dest_root}", file=sys.stderr)
        return 2
    if not src_root.is_dir():
        print(f"Src dir not found: {src_root}", file=sys.stderr)
        return 2

    pad = int(args.pad)
    if pad < 0:
        print("--pad must be >= 0", file=sys.stderr)
        return 2

    src_apps = sorted([p for p in src_root.iterdir() if p.is_dir()], key=lambda p: p.name)
    if not src_apps:
        print(f"No app subfolders found under SrcDir: {src_root}")
        return 0

    mode = "move" if args.move else "copy"
    for src_app_dir in src_apps:
        app_name = src_app_dir.name
        dest_app_dir = dest_root / app_name

        if not dest_app_dir.exists():
            if args.dry_run:
                print(f"[app] {app_name} (create) {dest_app_dir}")
            else:
                dest_app_dir.mkdir(parents=True, exist_ok=True)
        elif not dest_app_dir.is_dir():
            print(f"Dest app path exists but is not a directory: {dest_app_dir}", file=sys.stderr)
            return 3

        dest_tasks = collect_task_dirs(dest_app_dir) if dest_app_dir.exists() else []
        dest_max = max((t.num for t in dest_tasks), default=0)
        dest_max_digits = max((t.digits for t in dest_tasks), default=0)

        src_tasks = sorted(collect_task_dirs(src_app_dir), key=lambda t: (t.num, t.name))
        if not src_tasks:
            continue

        new_max = dest_max + len(src_tasks)
        digits_width = max(pad, dest_max_digits, len(str(new_max)))

        print(f"[app] {app_name} dest_max={dest_max} add={len(src_tasks)} mode={mode} pad={digits_width}")

        for idx, t in enumerate(src_tasks, start=1):
            new_num = dest_max + idx
            new_name = f"task{new_num:0{digits_width}d}"
            dest_task_path = dest_app_dir / new_name

            print(f"  {t.name} -> {new_name}")
            if dest_task_path.exists():
                print(f"Destination task already exists: {dest_task_path}", file=sys.stderr)
                return 3

            if args.dry_run:
                continue

            if args.move:
                shutil.move(str(t.path), str(dest_task_path))
            else:
                shutil.copytree(t.path, dest_task_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

