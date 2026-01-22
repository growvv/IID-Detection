#!/usr/bin/env python3
"""
Manual tester for Taobao share-screenshot popup dismissal (Back-only).

Why this exists
--------------
Some Taobao pages show a "分享截屏" overlay after a screenshot is taken, which can
block subsequent taps. This script reproduces the sequence and verifies that the
popup can be detected and dismissed.

Implementation notes
--------------------
- Screenshot is taken via `phone_agent.hdc.get_screenshot` (this may trigger the popup).
- Popup presence is detected via *lightweight* `uitest dumpLayout` JSON, not hidumper.
- Dismiss strategy: Back (reliable on Taobao).

Artifacts are written to:
  logs/share_popup_test/<timestamp>/
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


def ensure_repo_on_syspath() -> None:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def now_tag() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _hdc_prefix(device_id: str | None) -> list[str]:
    return ["hdc", "-t", device_id] if device_id else ["hdc"]


def _run(cmd: list[str], *, timeout_s: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=max(1, int(timeout_s)),
        encoding="utf-8",
        errors="ignore",
    )


def decode_b64_png_to_file(b64: str, out_path: Path) -> None:
    out_path.write_bytes(base64.b64decode(b64))


def _iter_layout_attrs(node: Any):
    if isinstance(node, dict):
        attrs = node.get("attributes") if isinstance(node.get("attributes"), dict) else {}
        yield attrs
        children = node.get("children")
        if isinstance(children, list):
            for ch in children:
                yield from _iter_layout_attrs(ch)
        return
    if isinstance(node, list):
        for it in node:
            yield from _iter_layout_attrs(it)


def _parse_bounds(bounds: Any) -> tuple[int, int, int, int] | None:
    try:
        s = str(bounds or "").strip()
        if not s.startswith("["):
            return None
        # format: [l,t][r,b]
        parts = s.replace("][", ",").replace("[", "").replace("]", "").split(",")
        nums = [int(float(x)) for x in parts]
        if len(nums) != 4:
            return None
        l, t, r, b = nums
        return (l, t, r, b)
    except Exception:
        return None


def dump_uitest_layout_json(
    *,
    device_id: str | None,
    out_dir: Path,
    tag: str,
    timeout_s: int,
    include_unfiltered: bool = True,
) -> tuple[Path | None, str, dict[str, float]]:
    """
    Dump layout JSON on the device (uitest) and pull it to `out_dir`.

    Returns:
      (local_path, stderr_tail_or_empty, timings_s)
    """
    timings: dict[str, float] = {}
    t_all = time.perf_counter()
    remote = f"/data/local/tmp/autoglm_layout_{tag}_{time.time_ns()}.json"
    cmd = _hdc_prefix(device_id) + ["shell", "uitest", "dumpLayout"]
    if include_unfiltered:
        cmd.append("-i")
    cmd += ["-p", remote]
    t0 = time.perf_counter()
    r = _run(cmd, timeout_s=timeout_s)
    timings["dumpLayout_s"] = round(time.perf_counter() - t0, 3)
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    if r.returncode != 0:
        timings["total_s"] = round(time.perf_counter() - t_all, 3)
        return None, out.strip()[-400:], timings

    local = out_dir / f"layout_{tag}.json"
    t1 = time.perf_counter()
    rr = _run(_hdc_prefix(device_id) + ["file", "recv", remote, str(local)], timeout_s=max(10, timeout_s))
    timings["file_recv_s"] = round(time.perf_counter() - t1, 3)
    recv_ok = rr.returncode == 0 and local.exists() and local.is_file()
    if recv_ok:
        try:
            recv_ok = local.stat().st_size > 0
        except Exception:
            pass

    # Some HDC builds may ignore the provided filename and instead write to the destination
    # directory with the remote basename. Recover that file if present.
    recovered_from: Path | None = None
    if not recv_ok:
        remote_name = remote.rsplit("/", 1)[-1]
        candidates: list[Path] = []
        candidates.append(out_dir / remote_name)
        candidates.append(local.parent / remote_name)
        if local.exists() and local.is_dir():
            candidates.append(local / remote_name)
        for cand in candidates:
            try:
                if cand.exists() and cand.is_file() and cand.stat().st_size > 0:
                    recovered_from = cand
                    break
            except Exception:
                continue
        if recovered_from:
            try:
                recovered_from.replace(local)
            except Exception:
                try:
                    local.write_bytes(recovered_from.read_bytes())
                    recovered_from.unlink(missing_ok=True)
                except Exception:
                    pass
            recv_ok = local.exists() and local.is_file()

    # Fallback: read file content via `cat` if pull failed.
    if not recv_ok:
        t_cat = time.perf_counter()
        cr = _run(_hdc_prefix(device_id) + ["shell", "cat", remote], timeout_s=max(10, timeout_s))
        timings["cat_fallback_s"] = round(time.perf_counter() - t_cat, 3)
        if cr.returncode == 0 and (cr.stdout or "").strip():
            try:
                local.write_text(cr.stdout, encoding="utf-8", errors="replace")
                recv_ok = local.exists() and local.is_file()
            except Exception:
                recv_ok = False

    if not recv_ok:
        t2 = time.perf_counter()
        try:
            _run(_hdc_prefix(device_id) + ["shell", "rm", remote], timeout_s=3)
        except Exception:
            pass
        timings["rm_s"] = round(time.perf_counter() - t2, 3)

        out_dir_tail = ""
        try:
            names = sorted([p.name for p in out_dir.iterdir()])
            out_dir_tail = f" out_dir_files={names[-20:]}"
        except Exception:
            pass
        msg = (out + "\n" + (rr.stdout or "") + "\n" + (rr.stderr or "")).strip()
        msg = f"remote={remote} local={local}{out_dir_tail} :: {msg}"
        timings["total_s"] = round(time.perf_counter() - t_all, 3)
        return None, msg[-800:], timings

    t2 = time.perf_counter()
    try:
        _run(_hdc_prefix(device_id) + ["shell", "rm", remote], timeout_s=3)
    except Exception:
        pass
    timings["rm_s"] = round(time.perf_counter() - t2, 3)
    try:
        timings["local_bytes"] = float(local.stat().st_size)
    except Exception:
        pass
    timings["total_s"] = round(time.perf_counter() - t_all, 3)
    return local, "", timings


@dataclass
class DetectResult:
    present: bool
    hits: list[str]
    method: str
    layout_file: str | None = None
    sheet_top: int | None = None
    suggested_tap: tuple[int, int] | None = None
    suggested_bounds: tuple[int, int, int, int] | None = None
    candidate_tap: tuple[int, int] | None = None
    error: str | None = None
    timings_s: dict[str, float] | None = None


def detect_taobao_share_popup_via_layout(
    *,
    device_id: str | None,
    out_dir: Path,
    tag: str,
    timeout_s: int,
    screen_width: int,
    screen_height: int,
    tap_x_ratio: float,
    tap_y_ratio: float,
    min_clickable_bg_cells: int = 2,
) -> DetectResult:
    """
    Detect Taobao "share screenshot" overlay via `uitest dumpLayout` JSON.

    Current Taobao versions do NOT reliably expose the visible Chinese texts (e.g. "分享截屏")
    in dumpLayout. Instead we detect a stable marker node: `id/key == shareGenImageRoot`.

    For dismissal, Back is used (recommended) so we only need to detect presence.
    """
    layout_path, err, dump_timings = dump_uitest_layout_json(
        device_id=device_id,
        out_dir=out_dir,
        tag=tag,
        timeout_s=timeout_s,
        include_unfiltered=True,
    )
    if not layout_path:
        return DetectResult(
            present=False,
            hits=[],
            method="layout",
            layout_file=None,
            error=f"dumpLayout_failed:{err}",
            timings_s=dump_timings or None,
        )

    timings: dict[str, float] = dict(dump_timings or {})
    try:
        t0 = time.perf_counter()
        data = json.loads(layout_path.read_text(encoding="utf-8", errors="replace"))
        timings["json_parse_s"] = round(time.perf_counter() - t0, 3)
    except Exception as e:
        return DetectResult(
            present=False,
            hits=[],
            method="layout",
            layout_file=str(layout_path),
            error=f"layout_json_parse_error:{type(e).__name__}:{e}",
            timings_s=timings or None,
        )

    def _is_true(v: Any) -> bool:
        return str(v or "").strip().lower() == "true"

    expected_x = int(round(float(screen_width) * float(tap_x_ratio)))
    expected_y = int(round(float(screen_height) * float(tap_y_ratio)))

    t_detect = time.perf_counter()
    share_root_bounds: tuple[int, int, int, int] | None = None
    share_root_seen = False
    for a in _iter_layout_attrs(data):
        idv = str(a.get("id") or "")
        key = str(a.get("key") or "")
        if idv == "shareGenImageRoot" or key == "shareGenImageRoot":
            share_root_seen = True
            share_root_bounds = _parse_bounds(a.get("bounds"))
            break

    if not share_root_seen:
        timings["detect_s"] = round(time.perf_counter() - t_detect, 3)
        return DetectResult(
            present=False,
            hits=[],
            method="layout",
            layout_file=str(layout_path),
            sheet_top=None,
            suggested_tap=None,
            suggested_bounds=None,
            candidate_tap=None,
            error=None,
            timings_s=timings or None,
        )

    sheet_top = share_root_bounds[3] if share_root_bounds else int(screen_height * 0.75)
    sheet_top = int(max(0, min(int(screen_height), int(sheet_top))))
    sheet_h = max(1, int(screen_height) - sheet_top)

    # Prefer tapping the close "X" near the top-right of the bottom sheet.
    close_tap_default: tuple[int, int] | None = None
    if share_root_seen:
        close_tap_default = (
            int(round(float(screen_width) * 0.92)),
            int(sheet_top + min(120, max(60, int(round(sheet_h * 0.2))))),
        )

    # In practice the close button sits near the top-right of the bottom sheet.
    # Limit to the top band so we don't accidentally pick an action icon.
    top_band_h = min(260, max(120, int(round(sheet_h * 0.6))))
    right_edge_min = int(round(float(screen_width) * 0.75))

    close_candidates: list[tuple[int, tuple[int, int, int, int]]] = []
    fallback_point_candidates: list[tuple[int, tuple[int, int, int, int]]] = []

    for a in _iter_layout_attrs(data):
        if not _is_true(a.get("clickable")):
            continue
        if not _is_true(a.get("visible")):
            continue
        if not _is_true(a.get("enabled")):
            continue

        bounds = _parse_bounds(a.get("bounds"))
        if not bounds:
            continue

        l, t, r, b = bounds
        area = max(1, (r - l)) * max(1, (b - t))

        # Candidate under the configured ratio point (fallback).
        if l <= expected_x <= r and t <= expected_y <= b:
            fallback_point_candidates.append((area, bounds))

        # Candidate close button.
        if r < right_edge_min:
            continue
        if t < sheet_top:
            continue
        if b > sheet_top + top_band_h:
            continue
        close_candidates.append((area, bounds))

    present = bool(share_root_seen)
    hits: list[str] = []
    if share_root_seen:
        hits.append("id:shareGenImageRoot")
    if share_root_bounds:
        hits.append(f"sheet_top:{sheet_top}")
    if close_candidates:
        hits.append(f"close_candidates:{len(close_candidates)}")

    suggested_tap = None
    suggested_bounds = None
    candidate_tap = None
    if close_tap_default:
        suggested_tap = close_tap_default

    if close_candidates:
        close_candidates.sort(key=lambda x: x[0])  # smallest area first
        _, bb = close_candidates[0]
        suggested_bounds = bb
        l, t, r, bt = bb
        candidate_tap = (int((l + r) / 2), int((t + bt) / 2))
        if suggested_tap is None:
            suggested_tap = (int((l + r) / 2), int((t + bt) / 2))
    elif fallback_point_candidates and suggested_tap is None:
        fallback_point_candidates.sort(key=lambda x: x[0])  # smallest area first
        _, bb = fallback_point_candidates[0]
        l, t, r, bt = bb
        suggested_bounds = bb
        suggested_tap = (int((l + r) / 2), int((t + bt) / 2))

    timings["detect_s"] = round(time.perf_counter() - t_detect, 3)
    return DetectResult(
        present=present,
        hits=hits,
        method="layout",
        layout_file=str(layout_path),
        sheet_top=sheet_top,
        suggested_tap=suggested_tap,
        suggested_bounds=suggested_bounds,
        candidate_tap=candidate_tap,
        error=None,
        timings_s=timings or None,
    )


def dismiss_share_popup(
    *,
    device_id: str | None,
    out_dir: Path,
    phase: str,
    screen_width: int,
    screen_height: int,
    timeout_s: int,
    max_attempts: int,
    tap_x_ratio: float,
    tap_y_ratio: float,
    strategies: list[str],
    delay_s: float,
    verbose: bool,
) -> dict[str, Any]:
    used = False
    attempts: list[dict[str, Any]] = []

    def _log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    wait_s = max(0.05, float(delay_s))

    for attempt in range(1, max_attempts + 1):
        t_db = time.perf_counter()
        det_before = detect_taobao_share_popup_via_layout(
            device_id=device_id,
            out_dir=out_dir,
            tag=f"{phase}_a{attempt:02d}_before",
            timeout_s=timeout_s,
            screen_width=screen_width,
            screen_height=screen_height,
            tap_x_ratio=tap_x_ratio,
            tap_y_ratio=tap_y_ratio,
        )
        det_before_call_s = round(time.perf_counter() - t_db, 3)
        if not det_before.present:
            return {"used": used, "ok": True, "attempts": attempts, "final": asdict(det_before)}

        used = True
        _log(
            f"[dismiss:{phase}] attempt={attempt}/{max_attempts} hits={det_before.hits or []} "
            f"sheet_top={det_before.sheet_top} suggested={det_before.suggested_tap} candidate={det_before.candidate_tap}"
        )
        _log(f"[dismiss:{phase}] detect_before_call_s={det_before_call_s} detect_before_timings={det_before.timings_s}")

        step_actions: list[dict[str, Any]] = []

        for strat in [s.strip() for s in (strategies or []) if str(s).strip()]:
            rec: dict[str, Any] = {"strategy": strat}
            if strat != "back":
                rec["skipped"] = True
                rec["reason"] = "only_back_supported"
                step_actions.append(rec)
                continue

            t_action = time.perf_counter()
            try:
                from phone_agent.hdc.device import back as hdc_back

                t0 = time.perf_counter()
                hdc_back(device_id=device_id, delay=0.0)
                rec["cmd_s"] = round(time.perf_counter() - t0, 3)
                rec["action"] = "back"
            except Exception as e:
                rec["error"] = f"back_error:{type(e).__name__}:{e}"
                rec["action"] = "back"
                step_actions.append(rec)
                continue

            rec["wait_s"] = round(wait_s, 3)
            time.sleep(wait_s)
            t_da = time.perf_counter()
            det_after = detect_taobao_share_popup_via_layout(
                device_id=device_id,
                out_dir=out_dir,
                tag=f"{phase}_a{attempt:02d}_after_{strat}",
                timeout_s=timeout_s,
                screen_width=screen_width,
                screen_height=screen_height,
                tap_x_ratio=tap_x_ratio,
                tap_y_ratio=tap_y_ratio,
            )
            rec["detect_after_call_s"] = round(time.perf_counter() - t_da, 3)
            rec["after"] = asdict(det_after)
            rec["ok"] = not det_after.present
            rec["total_s"] = round(time.perf_counter() - t_action, 3)
            step_actions.append(rec)
            _log(
                f"[dismiss:{phase}] attempt={attempt} strategy={strat} ok={bool(rec.get('ok'))} "
                f"cmd_s={rec.get('cmd_s')} wait_s={rec.get('wait_s')} after_present={det_after.present}"
            )
            _log(f"[dismiss:{phase}] attempt={attempt} strategy={strat} detect_after_timings={det_after.timings_s}")
            if not det_after.present:
                attempts.append(
                    {
                        "attempt": attempt,
                        "detect_before_call_s": det_before_call_s,
                        "before": asdict(det_before),
                        "actions": step_actions,
                        "cleared_by": strat,
                    }
                )
                return {"used": used, "ok": True, "attempts": attempts, "final": asdict(det_after), "cleared_by": strat}

        attempts.append(
            {
                "attempt": attempt,
                "detect_before_call_s": det_before_call_s,
                "before": asdict(det_before),
                "actions": step_actions,
            }
        )

    det_final = detect_taobao_share_popup_via_layout(
        device_id=device_id,
        out_dir=out_dir,
        tag=f"{phase}_final",
        timeout_s=timeout_s,
        screen_width=screen_width,
        screen_height=screen_height,
        tap_x_ratio=tap_x_ratio,
        tap_y_ratio=tap_y_ratio,
    )
    return {"used": used, "ok": not det_final.present, "attempts": attempts, "final": asdict(det_final)}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Manual Taobao share-screenshot popup tester (layout-based).")
    p.add_argument("--device-id", default=os.getenv("PHONE_AGENT_DEVICE_ID"))
    p.add_argument("--no-screenshot", action="store_true", help="Do not take a screenshot (assume popup already present).")
    p.add_argument("--timeout-s", type=int, default=int(os.getenv("PHONE_AGENT_GUARD_TIMEOUT_S", "12") or 12))
    p.add_argument("--attempts", type=int, default=int(os.getenv("PHONE_AGENT_GUARD_ATTEMPTS", "3") or 3))
    # Kept for backward compatibility (unused in Back-only mode).
    p.add_argument("--tap-x-ratio", type=float, default=float(os.getenv("PHONE_AGENT_GUARD_TAP_X", "0.92") or 0.92))
    p.add_argument("--tap-y-ratio", type=float, default=float(os.getenv("PHONE_AGENT_GUARD_TAP_Y", "0.87") or 0.87))
    p.add_argument("--delay-s", type=float, default=float(os.getenv("PHONE_AGENT_GUARD_DELAY_S", "0.2") or 0.2))
    p.add_argument("--detect-wait-s", type=float, default=float(os.getenv("PHONE_AGENT_GUARD_DETECT_WAIT_S", "0.3") or 0.3))
    p.add_argument(
        "--eval-back",
        action="store_true",
        help="Benchmark Back-only dismissal over multiple trials.",
    )
    p.add_argument(
        "--trials",
        type=int,
        default=int(os.getenv("PHONE_AGENT_GUARD_TRIALS", "3") or 3),
        help="Trials for --eval-back (default 3).",
    )
    p.add_argument(
        "--phase2-wait-s",
        type=float,
        default=float(os.getenv("PHONE_AGENT_GUARD_PHASE2_WAIT_S", "0.8") or 0.8),
        help="Second-pass wait time to catch delayed popups (set 0 to disable).",
    )
    p.add_argument("--out-dir", default="", help="Output dir for artifacts (default: logs/share_popup_test/<ts>).")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


def main() -> int:
    ensure_repo_on_syspath()
    args = parse_args()

    from phone_agent.hdc import get_screenshot, list_devices, set_hdc_verbose

    # Keep stdout readable.
    set_hdc_verbose(False)

    device_id = (args.device_id or "").strip() or None
    if not device_id:
        devices = list_devices()
        if not devices:
            print("[error] No HDC devices found (hdc list targets is empty).", file=sys.stderr)
            return 2
        device_id = devices[0].device_id

    out_dir = Path(args.out_dir).expanduser() if str(args.out_dir).strip() else None
    if out_dir is None:
        out_dir = Path(__file__).resolve().parents[1] / "logs" / "share_popup_test" / now_tag()
    out_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "device_id": device_id,
        "timeout_s": int(args.timeout_s),
        "attempts": int(args.attempts),
        "tap_x_ratio": float(args.tap_x_ratio),
        "tap_y_ratio": float(args.tap_y_ratio),
        "delay_s": float(args.delay_s),
        "detect_wait_s": float(args.detect_wait_s),
        "phase2_wait_s": float(args.phase2_wait_s),
        "out_dir": str(out_dir),
        "steps": [],
    }

    print(f"[info] device_id={device_id}", flush=True)
    print(f"[info] out_dir={out_dir}", flush=True)

    strategies = ["back"]

    screen_w = 1216
    screen_h = 2688

    t_run = time.perf_counter()
    timings_s: dict[str, float] = {}

    report["eval_back"] = bool(getattr(args, "eval_back", False))
    report["trials"] = int(getattr(args, "trials", 0) or 0)
    report["timings_s"] = timings_s

    def _log(msg: str) -> None:
        if args.verbose:
            print(msg, flush=True)

    if getattr(args, "eval_back", False):
        bench: list[dict[str, Any]] = []
        trials = max(1, int(getattr(args, "trials", 1) or 1))
        print(f"[bench] back-only trials={trials}", flush=True)
        for trial in range(1, trials + 1):
            trial_tag = f"eval_back_t{trial:02d}"
            trial_rec: dict[str, Any] = {"trial": trial, "tag": trial_tag}
            t_trial = time.perf_counter()

            # 1) Trigger popup (usually via screenshot)
            if not args.no_screenshot:
                t0 = time.perf_counter()
                screenshot = get_screenshot(device_id=device_id, timeout=int(args.timeout_s))
                trial_rec["screenshot_s"] = round(time.perf_counter() - t0, 3)
                screen_w = int(getattr(screenshot, "width", screen_w) or screen_w)
                screen_h = int(getattr(screenshot, "height", screen_h) or screen_h)
                png_path = out_dir / f"capture_{trial_tag}.png"
                decode_b64_png_to_file(screenshot.base64_data, png_path)
                trial_rec["screenshot_file"] = str(png_path)
            else:
                trial_rec["screenshot_s"] = 0.0

            time.sleep(max(0.0, float(args.detect_wait_s)))

            # 2) Detect popup
            t1 = time.perf_counter()
            det_before = detect_taobao_share_popup_via_layout(
                device_id=device_id,
                out_dir=out_dir,
                tag=f"{trial_tag}_before",
                timeout_s=int(args.timeout_s),
                screen_width=screen_w,
                screen_height=screen_h,
                tap_x_ratio=float(args.tap_x_ratio),
                tap_y_ratio=float(args.tap_y_ratio),
            )
            trial_rec["detect_before_call_s"] = round(time.perf_counter() - t1, 3)
            trial_rec["detect_before"] = asdict(det_before)
            trial_rec["triggered"] = bool(det_before.present)
            print(
                f"[bench] {trial_tag} present={det_before.present} hits={det_before.hits or []} "
                f"timings={det_before.timings_s} error={det_before.error or ''}",
                flush=True,
            )
            if not det_before.present:
                trial_rec["trial_total_s"] = round(time.perf_counter() - t_trial, 3)
                bench.append(trial_rec)
                continue

            # 3) Back
            action: dict[str, Any] = {"action": "back"}
            wait_s = max(0.05, float(args.delay_s))
            try:
                from phone_agent.hdc.device import back as hdc_back

                t0 = time.perf_counter()
                hdc_back(device_id=device_id, delay=0.0)
                action["cmd_s"] = round(time.perf_counter() - t0, 3)
            except Exception as e:
                action["error"] = f"{type(e).__name__}:{e}"
            action["wait_s"] = round(wait_s, 3)
            time.sleep(wait_s)
            trial_rec["action"] = action

            # 4) Detect again
            t2 = time.perf_counter()
            det_after = detect_taobao_share_popup_via_layout(
                device_id=device_id,
                out_dir=out_dir,
                tag=f"{trial_tag}_after",
                timeout_s=int(args.timeout_s),
                screen_width=screen_w,
                screen_height=screen_h,
                tap_x_ratio=float(args.tap_x_ratio),
                tap_y_ratio=float(args.tap_y_ratio),
            )
            trial_rec["detect_after_call_s"] = round(time.perf_counter() - t2, 3)
            trial_rec["detect_after"] = asdict(det_after)
            trial_rec["ok"] = not det_after.present
            trial_rec["trial_total_s"] = round(time.perf_counter() - t_trial, 3)
            print(
                f"[bench] {trial_tag} ok={bool(trial_rec['ok'])} action={action} "
                f"after_timings={det_after.timings_s} after_error={det_after.error or ''}",
                flush=True,
            )
            bench.append(trial_rec)

        report["benchmark"] = bench
        timings_s["total_s"] = round(time.perf_counter() - t_run, 3)
        report_path = out_dir / "report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[done] report={report_path}", flush=True)

        triggered = [b for b in bench if bool(b.get("triggered"))]
        any_ok = any(bool(b.get("ok")) for b in triggered)
        return 0 if any_ok else (2 if not triggered else 1)

    if not args.no_screenshot:
        print("[1/4] capture screenshot (may trigger popup)", flush=True)
        t0 = time.perf_counter()
        screenshot = get_screenshot(device_id=device_id, timeout=int(args.timeout_s))
        timings_s["screenshot_s"] = round(time.perf_counter() - t0, 3)
        screen_w = int(getattr(screenshot, "width", screen_w) or screen_w)
        screen_h = int(getattr(screenshot, "height", screen_h) or screen_h)
        before_png = out_dir / "capture_before.png"
        decode_b64_png_to_file(screenshot.base64_data, before_png)
        print(f"[info] screenshot={screen_w}x{screen_h} saved={before_png}", flush=True)
    else:
        print("[1/4] skip screenshot (--no-screenshot)", flush=True)
        timings_s["screenshot_s"] = 0.0

    time.sleep(max(0.0, float(args.detect_wait_s)))
    t1 = time.perf_counter()
    det1 = detect_taobao_share_popup_via_layout(
        device_id=device_id,
        out_dir=out_dir,
        tag="detect_before",
        timeout_s=int(args.timeout_s),
        screen_width=screen_w,
        screen_height=screen_h,
        tap_x_ratio=float(args.tap_x_ratio),
        tap_y_ratio=float(args.tap_y_ratio),
    )
    timings_s["detect_before_call_s"] = round(time.perf_counter() - t1, 3)
    print(
        f"[2/4] detect present={det1.present} hits={det1.hits or []} method={det1.method} error={det1.error or ''}",
        flush=True,
    )
    _log(f"[timing] detect_before timings={det1.timings_s}")
    report["steps"].append({"phase": "detect_before", **asdict(det1)})

    print("[3/4] dismiss (phase=post_screenshot)", flush=True)
    t2 = time.perf_counter()
    res1 = dismiss_share_popup(
        device_id=device_id,
        out_dir=out_dir,
        phase="post_screenshot",
        screen_width=screen_w,
        screen_height=screen_h,
        timeout_s=int(args.timeout_s),
        max_attempts=max(1, int(args.attempts)),
        tap_x_ratio=float(args.tap_x_ratio),
        tap_y_ratio=float(args.tap_y_ratio),
        strategies=strategies,
        delay_s=float(args.delay_s),
        verbose=bool(args.verbose),
    )
    timings_s["dismiss_post_screenshot_call_s"] = round(time.perf_counter() - t2, 3)
    report["steps"].append({"phase": "dismiss_post_screenshot", "result": res1})
    print(
        f"[info] dismiss used={bool(res1.get('used'))} ok={bool(res1.get('ok'))} cleared_by={res1.get('cleared_by') or ''}",
        flush=True,
    )

    if float(args.phase2_wait_s) > 0:
        time.sleep(float(args.phase2_wait_s))
        print("[3b/4] dismiss (phase=pre_action)", flush=True)
        t3 = time.perf_counter()
        res2 = dismiss_share_popup(
            device_id=device_id,
            out_dir=out_dir,
            phase="pre_action",
            screen_width=screen_w,
            screen_height=screen_h,
            timeout_s=int(args.timeout_s),
            max_attempts=max(1, int(args.attempts)),
            tap_x_ratio=float(args.tap_x_ratio),
            tap_y_ratio=float(args.tap_y_ratio),
            strategies=strategies,
            delay_s=float(args.delay_s),
            verbose=bool(args.verbose),
        )
        timings_s["dismiss_pre_action_call_s"] = round(time.perf_counter() - t3, 3)
        report["steps"].append({"phase": "dismiss_pre_action", "result": res2})
        print(
            f"[info] phase2 dismiss used={bool(res2.get('used'))} ok={bool(res2.get('ok'))} cleared_by={res2.get('cleared_by') or ''}",
            flush=True,
        )

    time.sleep(max(0.0, float(args.detect_wait_s)))
    t4 = time.perf_counter()
    det2 = detect_taobao_share_popup_via_layout(
        device_id=device_id,
        out_dir=out_dir,
        tag="detect_after",
        timeout_s=int(args.timeout_s),
        screen_width=screen_w,
        screen_height=screen_h,
        tap_x_ratio=float(args.tap_x_ratio),
        tap_y_ratio=float(args.tap_y_ratio),
    )
    timings_s["detect_after_call_s"] = round(time.perf_counter() - t4, 3)
    print(
        f"[4/4] detect present={det2.present} hits={det2.hits or []} method={det2.method} error={det2.error or ''}",
        flush=True,
    )
    _log(f"[timing] detect_after timings={det2.timings_s}")
    report["steps"].append({"phase": "detect_after", **asdict(det2)})

    timings_s["total_s"] = round(time.perf_counter() - t_run, 3)
    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[done] report={report_path}", flush=True)

    return 0 if not det2.present else 1


if __name__ == "__main__":
    raise SystemExit(main())
