"""Hidumper utilities for HarmonyOS (via HDC)."""

from __future__ import annotations

import time
import re
from dataclasses import dataclass
import os
import subprocess

from phone_agent.hdc.connection import _run_hdc_command


@dataclass(frozen=True)
class HidumperDump:
    """A hidumper dump result."""

    window_id: str
    content: str


def _get_hdc_prefix(device_id: str | None) -> list[str]:
    if device_id:
        return ["hdc", "-t", device_id]
    return ["hdc"]


def get_focus_window_id(device_id: str | None = None, timeout: int = 10) -> str | None:
    """
    Get the current focus window id from WindowManagerService.

    Runs:
      hdc [-t <device>] shell hidumper -s WindowManagerService -a -a
    """
    hdc_prefix = _get_hdc_prefix(device_id)
    result = _run_hdc_command(
        hdc_prefix + ["shell", "hidumper", "-s", "WindowManagerService", "-a", "-a"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    output = (result.stdout or "") + (result.stderr or "")

    match = re.search(r"Focus window:\s*(\d+)", output)
    if match:
        return match.group(1)

    return None


def dump_window_tree(
    window_id: str, device_id: str | None = None, timeout: int = 60
) -> str | None:
    """
    Dump the ArkUI window tree text for the given window id.

    Runs:
      hdc [-t <device>] shell hidumper -s WindowManagerService -a "-w <id> -default"
    """
    hdc_prefix = _get_hdc_prefix(device_id)
    result = _run_hdc_command(
        hdc_prefix
        + [
            "shell",
            "hidumper",
            "-s",
            "WindowManagerService",
            "-a",
            f"-w {window_id} -default",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    if result.returncode != 0:
        return None

    output = (result.stdout or "").strip()
    return output or None


def dump_focus_window_tree(
    device_id: str | None = None, timeout: int = 60
) -> HidumperDump | None:
    """Convenience helper: resolve focus window id then dump its component tree."""
    window_id = get_focus_window_id(device_id=device_id, timeout=min(timeout, 15))
    if not window_id:
        return None
    content = dump_window_tree(window_id=window_id, device_id=device_id, timeout=timeout)
    if not content:
        return None
    return HidumperDump(window_id=window_id, content=content)


# Backward-compatible API (used by phone_agent.hdc.image_size_misuse)
def dump_focused_window_tree(
    *, device_id: str | None = None, timeout_s: int = 30
) -> HidumperDump | None:
    return dump_focus_window_tree(device_id=device_id, timeout=timeout_s)


def _safe_remote_path_component(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", s).strip("_") or "dump"


def write_dump_reference_on_device(
    *,
    device_id: str | None,
    remote_dir: str,
    name_prefix: str,
    window_id: str | None,
    remote_zip_path: str,
    timeout_s: int = 5,
) -> bool:
    """
    Best-effort: write a small reference file on device with a stable name.

    This is used when the actual hidumper zip is created under /data/log/hidumper (timestamped and often un-renameable).
    The reference file lives under a writable dir (e.g. /data/local/tmp/autoglm_hidumper/<run_id>/).
    """
    remote_dir = remote_dir.rstrip("/")
    safe_prefix = _safe_remote_path_component(name_prefix)
    hdc_prefix = _get_hdc_prefix(device_id)
    path_file = f"{remote_dir}/{safe_prefix}.zip.path"
    wid_file = f"{remote_dir}/{safe_prefix}.window_id"
    cmd = (
        "mkdir -p "
        + remote_dir
        + " && "
        + "echo '"
        + remote_zip_path.replace("'", "'\"'\"'")
        + "' > "
        + path_file
        + " && "
        + "echo '"
        + (window_id or "").replace("'", "'\"'\"'")
        + "' > "
        + wid_file
    )
    try:
        r = _run_hdc_command(
            hdc_prefix + ["shell", "sh", "-c", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=max(1, int(timeout_s)),
        )
        return r.returncode == 0
    except Exception:
        return False


def start_dump_focus_window_tree_to_device(
    *,
    device_id: str | None,
    remote_dir: str,
    name_prefix: str,
    timeout_s: int = 10,
    background: bool = False,
    details: dict[str, object] | None = None,
) -> tuple[str, str] | None:
    """
    Dump the focus window tree to a file on the device.

    Returns:
      (window_id, remote_final_path)

    Notes:
    - When `background=True`, it starts hidumper in background and returns immediately, but some devices may kill
      background jobs when the shell session ends; prefer the default (`background=False`) for reliability.
    - Use `wait_and_pull_device_file(...)` to retrieve the file.
    """
    t0 = time.time()
    try:
        window_id = get_focus_window_id(device_id=device_id, timeout=min(timeout_s, 15))
    except subprocess.TimeoutExpired:
        if details is not None:
            details["stage"] = "get_focus_window_id"
            details["error"] = f"timeout_{min(timeout_s, 15)}s"
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    except Exception as e:
        if details is not None:
            details["stage"] = "get_focus_window_id"
            details["error"] = f"exception:{type(e).__name__}:{e}"
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    if not window_id:
        if details is not None:
            details["stage"] = "get_focus_window_id"
            details["error"] = "focus_window_not_found"
            details["duration_s"] = round(time.time() - t0, 3)
        return None

    remote_dir = remote_dir.rstrip("/")
    safe_prefix = _safe_remote_path_component(name_prefix)
    hdc_prefix = _get_hdc_prefix(device_id)
    # Use `--zip` so the device writes a file first (required), then we can `hdc file recv` it.
    # Note: `--zip` always writes to /data/log/hidumper (permission-restricted for shell ops on some devices),
    # but `hdc file recv` can still pull the file.
    cmd = (
        hdc_prefix
        + [
            "shell",
            "hidumper",
            "-s",
            "WindowManagerService",
            "-a",
            f"-w {window_id} -default",
            "--zip",
        ]
    )
    if details is not None:
        details["stage"] = "hidumper_zip"
        details["window_id"] = window_id
        details["cmd"] = cmd

    try:
        result = _run_hdc_command(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=max(1, int(timeout_s)),
        )
    except subprocess.TimeoutExpired:
        if details is not None:
            details["stage"] = "hidumper_zip"
            details["error"] = f"timeout_{timeout_s}s"
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    except Exception as e:
        if details is not None:
            details["stage"] = "hidumper_zip"
            details["error"] = f"exception:{type(e).__name__}:{e}"
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    if result.returncode != 0:
        if details is not None:
            details["stage"] = "hidumper_zip"
            details["returncode"] = result.returncode
            details["stdout_tail"] = (result.stdout or "")[-400:]
            details["stderr_tail"] = (result.stderr or "")[-400:]
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    output = (result.stdout or "") + (result.stderr or "")
    m = re.search(r"The result is:(/[^ \t\r\n]+[.]zip)", output)
    if not m:
        if details is not None:
            details["stage"] = "hidumper_zip"
            details["error"] = "zip_path_not_found"
            details["stdout_tail"] = (result.stdout or "")[-400:]
            details["stderr_tail"] = (result.stderr or "")[-400:]
            details["duration_s"] = round(time.time() - t0, 3)
        return None
    remote_zip = m.group(1)
    if details is not None:
        details["remote_zip"] = remote_zip
        details["duration_s"] = round(time.time() - t0, 3)

    # Best-effort: create a stable, named reference under /data/local/tmp for debugging/progress tracking.
    try:
        write_dump_reference_on_device(
            device_id=device_id,
            remote_dir=remote_dir,
            name_prefix=safe_prefix,
            window_id=window_id,
            remote_zip_path=remote_zip,
            timeout_s=5,
        )
    except Exception:
        pass

    return window_id, remote_zip


def wait_and_pull_device_file(
    *,
    device_id: str | None,
    remote_path: str,
    local_path: str,
    timeout_s: int = 60,
    poll_interval_s: float = 0.5,
    skip_stat: bool = False,
    details: dict[str, object] | None = None,
) -> bool:
    """
    Wait until `remote_path` exists (best-effort) then `hdc file recv` it to `local_path`.
    """
    t0 = time.time()
    hdc_prefix = _get_hdc_prefix(device_id)
    deadline = time.time() + max(1, int(timeout_s))

    if not skip_stat:
        remote_ok = False
        while time.time() < deadline:
            stat = _run_hdc_command(
                hdc_prefix + ["shell", "ls", "-l", remote_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=min(10, max(1, int(timeout_s))),
            )
            if stat.returncode == 0:
                remote_ok = True
                break
            time.sleep(max(0.05, poll_interval_s))

        if not remote_ok:
            if details is not None:
                details["stage"] = "stat"
                details["error"] = "remote_not_found"
                details["duration_s"] = round(time.time() - t0, 3)
            return False

    try:
        recv = _run_hdc_command(
            hdc_prefix + ["file", "recv", remote_path, local_path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=max(10, int(timeout_s)),
        )
    except subprocess.TimeoutExpired:
        if details is not None:
            details["stage"] = "recv"
            details["error"] = f"timeout_{timeout_s}s"
            details["duration_s"] = round(time.time() - t0, 3)
        return False
    except Exception as e:
        if details is not None:
            details["stage"] = "recv"
            details["error"] = f"exception:{type(e).__name__}:{e}"
            details["duration_s"] = round(time.time() - t0, 3)
        return False
    if recv.returncode != 0:
        if details is not None:
            details["stage"] = "recv"
            details["returncode"] = recv.returncode
            details["stdout_tail"] = (recv.stdout or "")[-400:]
            details["stderr_tail"] = (recv.stderr or "")[-400:]
            details["duration_s"] = round(time.time() - t0, 3)
        return False
    try:
        ok = os.path.exists(local_path) and os.path.getsize(local_path) > 0
        if details is not None:
            details["stage"] = "recv"
            details["local_exists"] = os.path.exists(local_path)
            details["local_size"] = os.path.getsize(local_path) if os.path.exists(local_path) else 0
            details["duration_s"] = round(time.time() - t0, 3)
        return ok
    except Exception:
        if details is not None:
            details["stage"] = "recv"
            details["error"] = "local_stat_failed"
            details["duration_s"] = round(time.time() - t0, 3)
        return False
