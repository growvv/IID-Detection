#!/usr/bin/env python3
"""
Convenience wrapper to batch-run multiple traversal modes.

Typical usage:
  python scripts/batch_traversal_modes.py --base-url http://localhost:8000/v1 --model autoglm-phone-9b --apps com.sankuai.hmeituan --tasks-per-app 2 --max-steps 20 --modes explore,monkey
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run batch_harmony_app_tester.py in multiple modes.")
    p.add_argument("--base-url", default=os.getenv("PHONE_AGENT_BASE_URL", ""))
    p.add_argument("--model", default=os.getenv("PHONE_AGENT_MODEL", "autoglm-phone-9b"))
    p.add_argument("--apikey", default=os.getenv("PHONE_AGENT_API_KEY", "EMPTY"))
    p.add_argument("--device-id", default=os.getenv("PHONE_AGENT_DEVICE_ID", ""))
    p.add_argument("--apps", nargs="*", default=None)
    p.add_argument("--max-apps", type=int, default=0)
    p.add_argument("--tasks-per-app", type=int, default=3)
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument("--delays", "--delay", dest="delay_s", type=float, default=0.0)
    p.add_argument("--shuffle-tasks", action="store_true")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--runs-root", default=str((REPO_ROOT / "docs/deploy/web_runs").resolve()))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--modes",
        default="explore,monkey",
        help="Comma-separated modes to run: task,explore,monkey (default: explore,monkey).",
    )
    p.add_argument("--image-size-analyze", action="store_true")
    p.add_argument("--no-image-size-analyze", action="store_true")
    p.add_argument("--image-size-excess-mb", type=float, default=None)
    p.add_argument("--image-size-max-issues", type=int, default=None)
    p.add_argument("--image-size-hidumper-timeout-s", type=int, default=None)
    p.add_argument(
        "--no-write-task-plan",
        dest="write_task_plan",
        action="store_false",
        help="Do not write docs/deploy/batch_app_test/tasks-<batch_id>.json.",
    )
    p.set_defaults(write_task_plan=True)
    return p.parse_args()


def main() -> int:
    args = parse_args()
    modes = [m.strip() for m in str(args.modes).split(",") if m.strip()]
    if not modes:
        print("No modes specified.", file=sys.stderr)
        return 2

    script = REPO_ROOT / "scripts" / "batch_harmony_app_tester.py"
    py = sys.executable or "python"

    rc = 0
    for mode in modes:
        cmd: list[str] = [
            py,
            str(script),
            "--mode",
            mode,
            "--runs-root",
            str(args.runs_root),
            "--tasks-per-app",
            str(args.tasks_per_app),
            "--max-steps",
            str(args.max_steps),
            "--delays",
            str(args.delay_s),
        ]

        if args.seed:
            cmd += ["--seed", str(args.seed)]
        if args.max_apps and args.max_apps > 0:
            cmd += ["--max-apps", str(args.max_apps)]
        if args.apps:
            cmd += ["--apps", *args.apps]
        if args.device_id:
            cmd += ["--device-id", str(args.device_id)]
        if args.shuffle_tasks:
            cmd += ["--shuffle-tasks"]
        if args.dry_run:
            cmd += ["--dry-run"]

        if mode in ("task", "explore"):
            if not args.base_url:
                print("Missing --base-url for model-based mode.", file=sys.stderr)
                return 2
            cmd += ["--base-url", str(args.base_url).rstrip("/"), "--model", str(args.model), "--apikey", str(args.apikey)]

        if args.image_size_analyze:
            cmd += ["--image-size-analyze"]
        if args.no_image_size_analyze:
            cmd += ["--no-image-size-analyze"]
        if args.image_size_excess_mb is not None:
            cmd += ["--image-size-excess-mb", str(args.image_size_excess_mb)]
        if args.image_size_max_issues is not None:
            cmd += ["--image-size-max-issues", str(args.image_size_max_issues)]
        if args.image_size_hidumper_timeout_s is not None:
            cmd += ["--image-size-hidumper-timeout-s", str(args.image_size_hidumper_timeout_s)]

        if not args.write_task_plan:
            cmd += ["--no-write-task-plan"]

        print(f"[batch_traversal_modes] mode={mode} cmd={' '.join(cmd)}", flush=True)
        p = subprocess.run(cmd, cwd=str(REPO_ROOT))
        rc = max(rc, int(p.returncode))

    return rc


if __name__ == "__main__":
    raise SystemExit(main())
