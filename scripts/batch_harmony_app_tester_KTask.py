#!/usr/bin/env python3
"""
Batch app tester for HarmonyOS (HDC) that saves runs in the same format as the Web UI.

Output format (per run):
  docs/deploy/web_runs/<run_id>/
    meta.json
    events.ndjson
    files/step-0001.png

This script:
  - launches each app by bundleName via `hdc shell aa start ...`
  - runs K tasks per app (1..50) from a curated 50-task bank (important apps only)
  - uses PhoneAgent loop (OpenAI-compatible backend)
  - max_steps defaults to 20, delays defaults to 1.0 second
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime
from pathlib import Path
from typing import Any

HARMONY_OS_APPS_IMPORTANT: list[str] = [
    "com.alipay.mobile.client",            # 支付宝 (Alipay)
    "com.tencent.wechat",                  # 微信 (WeChat - 官方正式包名)
    "com.taobao.taobao4hmos",             # 淘宝 (Taobao)
    "com.jd.hm.mall",                     # 京东 (JD.com)
    "com.sankuai.hmeituan",               # 美团 (Meituan)
    "com.ss.hm.ugc.aweme",                # 抖音 (Douyin/TikTok)
    "com.ss.hm.article.news",             # 今日头条 (Toutiao)
    "com.xingin.xhs_hos",            # 小红书 (Xiaohongshu/Red)
    "yylx.danmaku.bili",             # 哔哩哔哩 (Bilibili)
    "com.amap.hmapp",                # 高德地图 (Amap/Gaode)
]

REPO_ROOT = Path(__file__).resolve().parents[1]


# Cache whether `aa start -W` is supported (varies by HarmonyOS version/device).
_AA_START_WAIT_SUPPORTED_BY_DEVICE: dict[str, bool] = {}


def get_builtin_bundles(apps_scope: str) -> list[str]:
    """Return built-in app bundles list for a given scope.

    apps_scope:
      - "important": HARMONY_OS_APPS_IMPORTANT
      - "all": HARMONY_OS_APPS
    """
    scope = (apps_scope or "").strip().lower()
    if scope == "all":
        return list(HARMONY_OS_APPS)
    return list(HARMONY_OS_APPS_IMPORTANT)


def _device_preference_rank(device_id: str) -> int:
    d = (device_id or "").strip()
    if d.startswith("127."):
        return 0
    if re.match(r"^\d+\.\d+\.\d+\.\d+", d):
        return 1
    return 2


def _count_installed_bundles_via_bm_dump_all(*, device_id: str, bundles: list[str], timeout_s: int = 25) -> int:
    """Best-effort score: how many bundles appear in `bm dump -a` output."""
    cmd = hdc_cmd(device_id, "shell", "bm", "dump", "-a")
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(5, int(timeout_s)),
            encoding="utf-8",
            errors="ignore",
        )
    except Exception:
        return 0
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    if not out.strip():
        return 0
    score = 0
    for b in bundles:
        if b and b in out:
            score += 1
    return score


def _redact_secret(value: str, *, keep: int = 3) -> str:
    v = str(value or "").strip()
    if not v or v == "EMPTY":
        return v
    if len(v) <= keep * 2:
        return "*" * len(v)
    return v[:keep] + "*" * (len(v) - keep * 2) + v[-keep:]


def ensure_repo_on_syspath() -> None:
    # When executed as `python scripts/batch_harmony_app_tester_KTask.py`, sys.path[0] is `scripts/`.
    # Ensure repo root is importable so local `phone_agent/` is used.
    repo_root = str(REPO_ROOT)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].lstrip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        return


def now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_bundle(bundle: str) -> str:
    return bundle.strip()


def expand_bundle_args(values: list[str]) -> list[str]:
    """Expand bundle args that may be comma-separated.

    Supports:
      - --apps com.a com.b
      - --apps com.a,com.b
      - --apps com.a，com.b (Chinese comma)
      - --apps "com.a com.b" (single arg with spaces)
    """
    out: list[str] = []
    for v in values:
        s = str(v or "").strip()
        if not s:
            continue
        parts = [p.strip() for p in re.split(r"[\s,，]+", s) if p and p.strip()]
        if parts:
            out.extend(parts)
    return out


def safe_run_id(s: str) -> str:
    # Keep compatible with web history routes: /^[a-zA-Z0-9._-]+$/
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "run"


def make_run_id(bundle: str, task_index: int) -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    rand = f"{random.randrange(0, 16**6):06x}"
    return safe_run_id(f"{ts}_{rand}_{bundle}_t{task_index:02d}")


_BATCH_ID_RE = re.compile(r"^\d{8}_\d{6}_\d+$")


def _looks_like_batch_id(value: str) -> bool:
    return bool(_BATCH_ID_RE.match((value or "").strip()))


def _extract_batch_id_from_run_id(run_id: str) -> str | None:
    if not isinstance(run_id, str) or not run_id.strip():
        return None
    prefix = run_id.split("~", 1)[0].strip()
    return prefix if _looks_like_batch_id(prefix) else None


def collect_batch_id_counts_from_runs_group_dir(runs_group_dir: Path) -> tuple[Counter[str], dict[str, dict[str, Any]]]:
    """Collect batch_id counts from all task meta.json under a runs group dir."""
    counts: Counter[str] = Counter()
    sample_meta_by_batch: dict[str, dict[str, Any]] = {}
    try:
        for meta_path in runs_group_dir.rglob("meta.json"):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(meta, dict):
                continue
            run_id = meta.get("run_id")
            batch_id = _extract_batch_id_from_run_id(run_id) if isinstance(run_id, str) else None
            if not batch_id:
                continue
            counts[batch_id] += 1
            if batch_id not in sample_meta_by_batch:
                sample_meta_by_batch[batch_id] = meta
    except Exception:
        return counts, sample_meta_by_batch
    return counts, sample_meta_by_batch


def write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def append_ndjson(path: Path, obj: Any) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def decode_base64_to_file(b64: str, out_path: Path) -> None:
    out_path.write_bytes(base64.b64decode(b64))


def hdc_cmd(device_id: str | None, *args: str) -> list[str]:
    cmd = ["hdc"]
    if device_id:
        cmd += ["-t", device_id]
    cmd += list(args)
    return cmd


_FOCUS_WINDOW_RE = re.compile(r"Focus window:\s*(\d+)", re.IGNORECASE)
_WIN_ID_RE = re.compile(r"\bWinId\s*[:=]\s*(\d+)\b", re.IGNORECASE)
_BUNDLE_NAME_RE = re.compile(r"\bbundleName\s*[:=]\s*([A-Za-z0-9._-]+)\b")
_AA_MISSION_START_RE = re.compile(r"^\s*Mission ID #", re.IGNORECASE)
_AA_BUNDLE_BRACKET_RE = re.compile(r"\bbundle name\s*\[([^\]]+)\]", re.IGNORECASE)
_AA_MAIN_NAME_RE = re.compile(r"\bmain name\s*\[([^\]]+)\]", re.IGNORECASE)
_AA_STATE_FOREGROUND_RE = re.compile(r"\bstate\s*#FOREGROUND\b", re.IGNORECASE)
_AA_MISSION_NAME_RE = re.compile(
    r"mission name\s*#\[\s*#(?P<bundle>[^:]+):(?P<module>[^:]*):(?P<ability>[^\]]+)\]",
    re.IGNORECASE,
)

_SHARE_SCREENSHOT_KEYWORDS: tuple[str, ...] = (
    "分享截屏",
    "保存图片",
    "找相似",
)

# Apps known to show "share screenshot" overlays that can block subsequent actions.
_SHARE_POPUP_GUARD_BUNDLES: set[str] = {
    "com.taobao.taobao4hmos",
}


def _parse_focus_bundle_from_wms_output(text: str) -> str | None:
    out = text or ""
    m = _FOCUS_WINDOW_RE.search(out)
    focus_id = m.group(1) if m else None

    if focus_id:
        current_win_id: str | None = None
        in_focus = False
        for line in out.splitlines():
            m_id = _WIN_ID_RE.search(line)
            if m_id:
                current_win_id = m_id.group(1)
                in_focus = current_win_id == focus_id
            if in_focus:
                m_bundle = _BUNDLE_NAME_RE.search(line)
                if m_bundle:
                    return m_bundle.group(1).strip() or None

    for line in out.splitlines():
        ll = line.lower()
        if "focus" in ll or "focused" in ll or "current" in ll:
            m_bundle = _BUNDLE_NAME_RE.search(line)
            if m_bundle:
                return m_bundle.group(1).strip() or None

    return None


def get_focus_bundle_name(*, device_id: str | None, timeout_s: int = 10) -> str | None:
    cmd = hdc_cmd(device_id, "shell", "hidumper", "-s", "WindowManagerService", "-a", "-a")
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(1, int(timeout_s)),
            encoding="utf-8",
            errors="ignore",
        )
    except subprocess.TimeoutExpired:
        return None
    except Exception:
        return None

    output = (r.stdout or "") + "\n" + (r.stderr or "")
    bundle_name = _parse_focus_bundle_from_wms_output(output)
    if isinstance(bundle_name, str) and bundle_name.strip():
        return bundle_name.strip()

    # Fallback: dump focus window tree and parse bundleName from the header (heavier).
    try:
        from phone_agent.hdc.hidumper import dump_focused_window_tree

        d = dump_focused_window_tree(
            device_id=device_id,
            timeout_s=min(30, max(5, int(timeout_s))),
        )
        if d and d.content:
            m2 = _BUNDLE_NAME_RE.search(d.content)
            if m2:
                return m2.group(1).strip()
    except Exception:
        pass
    return None


def _parse_foreground_mission_from_aa_dump_l(text: str) -> tuple[str | None, str | None, str | None]:
    current_bundle: str | None = None
    current_main: str | None = None
    current_mission_bundle: str | None = None
    current_mission_module: str | None = None
    current_mission_ability: str | None = None
    current_is_foreground = False

    def _commit() -> tuple[str | None, str | None, str | None] | None:
        if not current_is_foreground:
            return None
        bundle = current_bundle or current_mission_bundle
        if not (isinstance(bundle, str) and bundle.strip()):
            return None
        ability = current_main or current_mission_ability
        module = current_mission_module
        return bundle.strip(), (ability.strip() if isinstance(ability, str) and ability.strip() else None), (
            module.strip() if isinstance(module, str) and module.strip() else None
        )

    for raw in (text or "").splitlines():
        line = raw.rstrip("\n")
        if _AA_MISSION_START_RE.match(line):
            committed = _commit()
            if committed:
                return committed
            current_bundle = None
            current_main = None
            current_mission_bundle = None
            current_mission_module = None
            current_mission_ability = None
            current_is_foreground = False
            m = _AA_MISSION_NAME_RE.search(line)
            if m:
                current_mission_bundle = (m.group("bundle") or "").strip() or None
                current_mission_module = (m.group("module") or "").strip() or None
                current_mission_ability = (m.group("ability") or "").strip() or None
            continue

        m_bundle = _AA_BUNDLE_BRACKET_RE.search(line)
        if m_bundle:
            current_bundle = (m_bundle.group(1) or "").strip() or None
        m_main = _AA_MAIN_NAME_RE.search(line)
        if m_main:
            current_main = (m_main.group(1) or "").strip() or None
        if _AA_STATE_FOREGROUND_RE.search(line):
            current_is_foreground = True

    committed = _commit()
    if committed:
        return committed
    return None, None, None


def get_foreground_mission(*, device_id: str | None, timeout_s: int = 10) -> tuple[str | None, str | None, str | None]:
    cmd = hdc_cmd(device_id, "shell", "aa", "dump", "-l")
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(1, int(timeout_s)),
            encoding="utf-8",
            errors="ignore",
        )
    except subprocess.TimeoutExpired:
        return None, None, None
    except Exception:
        return None, None, None

    output = (r.stdout or "") + "\n" + (r.stderr or "")
    return _parse_foreground_mission_from_aa_dump_l(output)


def bm_dump_bundle_json(*, bundle: str, device_id: str | None, timeout_s: int = 20) -> tuple[dict[str, Any] | None, str]:
    cmd = hdc_cmd(device_id, "shell", "bm", "dump", "-n", bundle)
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(1, int(timeout_s)),
            encoding="utf-8",
            errors="ignore",
        )
    except subprocess.TimeoutExpired:
        return None, "bm_dump_timeout"
    except Exception as e:
        return None, f"bm_dump_exception:{type(e).__name__}:{e}"

    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    if not out:
        return None, "bm_dump_empty"
    if "error:" in out.lower() and "{" not in out:
        return None, out.splitlines()[0].strip()

    i = out.find("{")
    j = out.rfind("}")
    if i < 0 or j < 0 or j <= i:
        return None, "bm_dump_no_json"
    try:
        return json.loads(out[i : j + 1]), ""
    except Exception as e:
        return None, f"bm_dump_json_parse_error:{type(e).__name__}:{e}"


def infer_main_ability_and_module(bm_info: dict[str, Any]) -> tuple[str | None, str | None]:
    modules = bm_info.get("hapModuleInfos") if isinstance(bm_info, dict) else None
    if not isinstance(modules, list):
        modules = []

    def _clean_module_name(v: Any) -> str | None:
        return v.strip() if isinstance(v, str) and v.strip() else None

    def _ability_names(abilities: Any) -> set[str]:
        if not isinstance(abilities, list):
            return set()
        names: set[str] = set()
        for a in abilities:
            if not isinstance(a, dict):
                continue
            n = a.get("name")
            if isinstance(n, str) and n.strip():
                names.add(n.strip())
        return names

    # Prefer module's mainAbility/mainElementName only when it matches an actual ability name.
    for m in modules:
        if not isinstance(m, dict):
            continue
        abilities = m.get("abilityInfos")
        main_ability = m.get("mainAbility") or m.get("mainElementName")
        if isinstance(main_ability, str) and main_ability.strip():
            if main_ability.strip() in _ability_names(abilities):
                return main_ability.strip(), _clean_module_name(m.get("moduleName"))

    # Fallback: score candidates from abilityInfos (prefer launcher/visible/PAGE).
    scored: list[tuple[int, str, str | None]] = []
    for m in modules:
        if not isinstance(m, dict):
            continue
        module_name = _clean_module_name(m.get("moduleName"))
        abilities = m.get("abilityInfos")
        if not isinstance(abilities, list):
            continue
        for a in abilities:
            if not isinstance(a, dict):
                continue
            name = a.get("name")
            if not (isinstance(name, str) and name.strip()):
                continue
            ability_name = name.strip()

            # HarmonyOS bm dump uses "type" in some versions and "abilityType" in others.
            ability_type = a.get("type")
            if ability_type is None:
                ability_type = a.get("abilityType")

            visible = a.get("visible")
            is_launcher = a.get("isLauncherAbility") is True

            score = 0
            if is_launcher:
                score += 100
            if visible is True:
                score += 10
            if ability_type == 1:
                score += 3
            if ability_name == "EntryAbility":
                score += 5

            scored.append((score, ability_name, module_name))

    if scored:
        scored.sort(key=lambda t: (-t[0], t[1]))
        _score, best_ability, best_module = scored[0]
        return best_ability, best_module

    return None, None


def find_module_for_ability(bm_info: dict[str, Any] | None, ability: str | None) -> str | None:
    if not (isinstance(bm_info, dict) and isinstance(ability, str) and ability.strip()):
        return None
    want = ability.strip()
    modules = bm_info.get("hapModuleInfos")
    if not isinstance(modules, list):
        return None
    for m in modules:
        if not isinstance(m, dict):
            continue
        module_name = m.get("moduleName")
        abilities = m.get("abilityInfos")
        if not isinstance(abilities, list):
            continue
        for a in abilities:
            if not isinstance(a, dict):
                continue
            n = a.get("name")
            if isinstance(n, str) and n.strip() == want:
                return module_name.strip() if isinstance(module_name, str) and module_name.strip() else None
    return None


def get_running_bundles(device_id: str | None) -> list[str]:
    """Get list of running app bundle names using aa dump -a."""
    cmd = hdc_cmd(device_id, "shell", "aa", "dump", "-a")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, encoding="utf-8")
    except subprocess.TimeoutExpired:
        return []
    except Exception:
        return []

    bundles: list[str] = []
    for line in (result.stdout or "").split("\n"):
        line = line.strip()
        if line.startswith("bundle name [") and line.endswith("]"):
            bundle_name = line[len("bundle name ["):-1]
            if bundle_name and bundle_name not in bundles:
                bundles.append(bundle_name)
    return bundles


def kill_all_running_apps(device_id: str | None, exclude_bundles: list[str] | None = None, use_swipe: bool = True, screen_width: int = 1216, screen_height: int = 2688) -> dict[str, Any]:
    """Kill running apps that are in HARMONY_OS_APPS list.

    Args:
        device_id: HDC device ID.
        exclude_bundles: Bundles to skip.
        use_swipe: If True, also use swipe gesture to kill apps from recent apps view.
        screen_width: Screen width for swipe gesture.
        screen_height: Screen height for swipe gesture.
    """
    exclude_bundles = exclude_bundles or []
    # Only kill apps that are in our test list
    target_bundles = set(HARMONY_OS_APPS_IMPORTANT)

    running = get_running_bundles(device_id)
    killed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []

    for bundle in running:
        # Only kill apps in our target list
        if bundle not in target_bundles:
            skipped.append(bundle)
            continue
        # Skip excluded bundles
        if bundle in exclude_bundles:
            skipped.append(bundle)
            continue

        cmd = hdc_cmd(device_id, "shell", "aa", "force-stop", bundle)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                killed.append(bundle)
            else:
                failed.append(bundle)
        except Exception:
            failed.append(bundle)

    # Also use swipe gesture to kill apps from recent apps view
    if use_swipe:
        try:
            from phone_agent.hdc.device import kill_app_by_swipe

            kill_app_by_swipe(device_id, screen_width, screen_height)
        except Exception:
            pass

    return {
        "running_before": running,
        "killed": killed,
        "failed": failed,
        "skipped": skipped,
    }


def launch_by_bundle(bundle: str, device_id: str | None, ability: str | None = None, delay_s: float = 1.0) -> dict[str, Any]:
    def _normalize_output(stdout: str | None, stderr: str | None) -> str:
        return (stdout or "").strip() + ("\n" if (stdout or "").strip() and (stderr or "").strip() else "") + (stderr or "").strip()

    def _looks_like_wait_flag_unsupported(output: str) -> bool:
        low = (output or "").lower()
        return ("unknown option" in low) or ("unrecognized option" in low)

    preferred_ability = (ability or "EntryAbility").strip() or "EntryAbility"
    bm_info, bm_err = bm_dump_bundle_json(bundle=bundle, device_id=device_id, timeout_s=20)
    bm_main_ability, bm_main_module = (infer_main_ability_and_module(bm_info) if bm_info else (None, None))
    preferred_module = find_module_for_ability(bm_info, preferred_ability) or bm_main_module

    candidates: list[tuple[str, str | None, str]] = []
    seen: set[tuple[str, str | None]] = set()

    def _add_candidate(a: str | None, m: str | None, source: str) -> None:
        if not (isinstance(a, str) and a.strip()):
            return
        aa = a.strip()
        mm = m.strip() if isinstance(m, str) and m.strip() else None
        key = (aa, mm)
        if key in seen:
            return
        seen.add(key)
        candidates.append((aa, mm, source))

    _add_candidate(preferred_ability, preferred_module, "app_abilities")
    _add_candidate(bm_main_ability, bm_main_module, "bm_main")
    if preferred_ability != "EntryAbility":
        _add_candidate("EntryAbility", find_module_for_ability(bm_info, "EntryAbility") or bm_main_module, "fallback_entry")

    attempts: list[dict[str, Any]] = []
    last_focus: str | None = None
    last_fg_bundle: str | None = None
    last_fg_ability: str | None = None
    last_fg_module: str | None = None
    device_key = (device_id or "").strip()
    cached_wait_supported = _AA_START_WAIT_SUPPORTED_BY_DEVICE.get(device_key)
    for cand_ability, cand_module, source in candidates:
        base_cmd = hdc_cmd(device_id, "shell", "aa", "start", "-a", cand_ability, "-b", bundle) + (
            ["-m", cand_module] if cand_module else []
        )
        cmd_variants: list[list[str]]
        if cached_wait_supported is False:
            cmd_variants = [base_cmd]
        else:
            cmd_variants = [base_cmd + ["-W"], base_cmd]

        for cmd in cmd_variants:
            fg_bundle: str | None = None
            fg_ability: str | None = None
            fg_module: str | None = None
            try:
                r = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=20,
                    encoding="utf-8",
                    errors="ignore",
                )
            except subprocess.TimeoutExpired:
                attempts.append(
                    {
                        "cmd": cmd,
                        "ability": cand_ability,
                        "module": cand_module,
                        "source": source,
                        "ok": False,
                        "error": "launch_timeout_20s",
                    }
                )
                continue
            except Exception as e:
                attempts.append(
                    {
                        "cmd": cmd,
                        "ability": cand_ability,
                        "module": cand_module,
                        "source": source,
                        "ok": False,
                        "error": f"launch_exception:{type(e).__name__}:{e}",
                    }
                )
                continue

            out = _normalize_output(r.stdout, r.stderr)
            if cmd and cmd[-1] == "-W":
                if _looks_like_wait_flag_unsupported(out):
                    _AA_START_WAIT_SUPPORTED_BY_DEVICE[device_key] = False
                    cached_wait_supported = False
                    # Continue to the non-`-W` variant.
                    continue
                _AA_START_WAIT_SUPPORTED_BY_DEVICE[device_key] = True
                cached_wait_supported = True

            low = out.lower()
            ok_text = "start ability successfully" in low
            fail_text = (
                ("fail:" in low)
                or ("error:" in low)
                or ("failed to start ability" in low)
                or ("error code:" in low)
                or ("error message:" in low)
                or ("unknown option" in low)
            )

            fg_ok = False
            if not fail_text:
                for _ in range(10):
                    time.sleep(0.25)
                    fg_bundle, fg_ability, fg_module = get_foreground_mission(device_id=device_id, timeout_s=10)
                    if fg_bundle == bundle:
                        fg_ok = True
                        break

            last_fg_bundle, last_fg_ability, last_fg_module = fg_bundle, fg_ability, fg_module

            # Keep focus window as a debug signal (system dialogs may be focused instead of the app).
            last_focus = get_focus_bundle_name(device_id=device_id, timeout_s=8)
            ok = fg_ok or (not fail_text and ok_text and (fg_bundle is None)) or (not fail_text and last_focus == bundle)
            attempts.append(
                {
                    "cmd": cmd,
                    "returncode": r.returncode,
                    "stdout": (r.stdout or "").strip(),
                    "stderr": (r.stderr or "").strip(),
                    "output": out,
                    "ability": cand_ability,
                    "module": cand_module,
                    "source": source,
                    "ok_text": ok_text,
                    "fail_text": fail_text,
                    "focus_bundle": last_focus,
                    "foreground_bundle": fg_bundle,
                    "foreground_ability": fg_ability,
                    "foreground_module": fg_module,
                    "ok": ok,
                }
            )
            if ok:
                time.sleep(max(0.0, float(delay_s)))
                return {
                    "ok": True,
                    "bundle": bundle,
                    "ability": cand_ability,
                    "module": cand_module,
                    "focus_bundle": last_focus,
                    "foreground_bundle": fg_bundle,
                    "foreground_ability": fg_ability,
                    "foreground_module": fg_module,
                    "bm_main_ability": bm_main_ability,
                    "bm_main_module": bm_main_module,
                    "bm_error": bm_err,
                    "attempts": attempts,
                }

    return {
        "ok": False,
        "bundle": bundle,
        "ability": preferred_ability,
        "module": preferred_module,
        "focus_bundle": last_focus,
        "foreground_bundle": last_fg_bundle,
        "foreground_ability": last_fg_ability,
        "foreground_module": last_fg_module,
        "bm_main_ability": bm_main_ability,
        "bm_main_module": bm_main_module,
        "bm_error": bm_err,
        "attempts": attempts,
    }


def detect_hdc_device(preferred_bundles: list[str] | None = None) -> str:
    from phone_agent.hdc import list_devices as hdc_list_devices

    devices = hdc_list_devices()
    if not devices:
        raise RuntimeError("No HDC devices found (hdc list targets is empty).")

    device_ids = [d.device_id for d in devices if getattr(d, "device_id", None)]
    if not device_ids:
        raise RuntimeError("No HDC devices found (device list is empty).")
    if len(device_ids) == 1:
        return device_ids[0]

    bundles = [normalize_bundle(b) for b in (preferred_bundles or [])]
    bundles = [b for b in bundles if b]
    seen: set[str] = set()
    uniq_bundles: list[str] = []
    for b in bundles:
        if b in seen:
            continue
        seen.add(b)
        uniq_bundles.append(b)

    if uniq_bundles:
        scored: list[tuple[int, int, str]] = []
        for did in device_ids:
            score = _count_installed_bundles_via_bm_dump_all(device_id=did, bundles=uniq_bundles, timeout_s=25)
            scored.append((score, _device_preference_rank(did), did))
        scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
        return scored[0][2]

    device_ids.sort(key=lambda did: (-_device_preference_rank(did), str(did)))
    return device_ids[0]


def categorize_bundle(bundle: str) -> str:
    b = bundle.lower()
    # NOTE: simple "k in b" substring checks can be overly broad (e.g. "ting" matches "meeting").
    # Keep a tokenized view for short/ambiguous keywords.
    segments = b.replace("-", ".").replace("_", ".").split(".")
    if any(k in b for k in ("taobao", "tmall", "jd.", "pinduoduo", "vip", "dewu", "idlefish", "zhuanzhuan", "hippo", "ddmc", "samsclub", "damai", "cainiao")):
        return "ecommerce"
    if any(k in b for k in ("unionpay", "hexin", "eastmoney", "alipay", "bank", "icbc", "ccb", "cmb", "psbc", "pingan")):
        return "finance"
    if any(k in b for k in ("meituan", "lianjia", "dianping", "eleme", "wuba", "beike", "anjuke", "luckin", "kfc", "charge")):
        return "life"
    if any(k in b for k in ("chinarailway", "airchina", "amap", "mtthm", "didi", "ctrip", "qunar", "tongcheng", "fliggy", "umetrip", "htinns", "abroad", "leo", "solar", "etc")):
        return "travel"
    if any(k in b for k in ("aweme", "mgtv", "kuaishou", "bili", "videohm", "qiyi", "youku", "yangshipin", "cmvideohm", "taobaolive")):
        return "video"
    if any(k in b for k in ("qqmusic", "kugou", "music", "ximalaya", "fm", "read", "novel")) or "ting" in segments:
        return "audio_reading"
    if any(k in b for k in ("weibo", "mqq", "xhs", "zhihu", "wechat", "douban")):
        return "social"
    if any(k in b for k in ("dingtalk", "wework", "feishu", "meeting", "wps", "docs", "netdisk", "browser", "quark", "uc.", "tianyancha", "kimi")):
        return "productivity"
    if any(k in b for k in ("news", "article", "dcar", "autohome", "yiche", "hupu", "zhibo8")):
        return "news"
    if any(k in b for k in ("meitu", "beautycam", "retouch", "lemon", "camera")):
        return "photo_video_edit"
    if any(k in b for k in ("zuoyebang", "kuaiduizuoye", "baicizhan", "youdao", "ihuman", "jiaxiao", "babybus")):
        return "education"
    return "general"


def _import_taskbank_important() -> tuple[Any, Any]:
    try:
        from scripts.harmony_app_taskbank_important import IMPORTANT_APP_AREAS, IMPORTANT_APPS_TASKBANK50
    except Exception:
        from harmony_app_taskbank_important import IMPORTANT_APP_AREAS, IMPORTANT_APPS_TASKBANK50
    return IMPORTANT_APPS_TASKBANK50, IMPORTANT_APP_AREAS


def order_taskbank_items(bundle: str, *, task_select: str, seed: int) -> list[Any]:
    taskbank50, app_areas = _import_taskbank_important()
    items: list[Any] = list(taskbank50.get(bundle) or [])
    if not items:
        return []

    if task_select == "prefix":
        return list(items)

    from phone_agent.traversal_modes import stable_int_seed

    rng = random.Random(stable_int_seed("ktask_select", str(seed or 0), bundle, task_select))
    if task_select == "random":
        ordered = list(items)
        rng.shuffle(ordered)
        return ordered

    if task_select != "stratified":
        raise ValueError(f"Unknown --task-select: {task_select}")

    taxonomy: tuple[str, ...] = tuple(app_areas.get(bundle) or ())
    buckets: dict[str, list[Any]] = {a: [] for a in taxonomy}
    rest: list[Any] = []
    for it in items:
        if getattr(it, "area", None) in buckets:
            buckets[it.area].append(it)
        else:
            rest.append(it)

    for a in taxonomy:
        rng.shuffle(buckets[a])
    rng.shuffle(rest)

    ordered: list[Any] = []
    while len(ordered) < len(items):
        progressed = False
        for a in taxonomy:
            if buckets[a]:
                ordered.append(buckets[a].pop(0))
                progressed = True
        if rest:
            ordered.append(rest.pop(0))
            progressed = True
        if not progressed:
            break
    return ordered


def make_task_guard(bundle: str) -> str:
    # Stable per-bundle guard to reduce cross-app drift; core tasks should follow after "任务：".
    try:
        from phone_agent.config.apps_harmonyos import BUNDLE_TO_APP_NAME_CN as _BUNDLE_TO_APP_NAME_CN  # type: ignore
    except Exception:
        _BUNDLE_TO_APP_NAME_CN = {}
    app_name = _BUNDLE_TO_APP_NAME_CN.get(bundle)
    head = (
        f"你正在测试鸿蒙应用《{app_name}》（bundleName: {bundle}），应用已通过 bundle 启动。"
        if app_name
        else f"你正在测试鸿蒙应用（bundleName: {bundle}），应用已通过 bundle 启动。"
    )
    return (
        head
        + "请尽量探索不同页面/功能，但避免登录、支付、下单、转账、发帖/评论发布等不可逆操作。"
        + "如遇到登录/授权/定位/通知权限弹窗，优先选择取消/暂不/稍后/返回。"
        + "不要打开其他应用；即使任务描述看起来更适合其它应用，也不要切换/启动其它应用，请在当前应用内尽量完成或返回/等待后继续探索当前应用。任务："
    )


def generate_tasks(bundle: str, *, task_select: str = "stratified", seed: int = 0) -> list[str]:
    category = categorize_bundle(bundle)
    # All tasks are designed to be "read-only" and avoid irreversible actions (pay/order/post/transfer).
    base_guard = make_task_guard(bundle)

    # Important apps: use curated 50-task bank (core tasks only; guard is added here).
    taskbank50, _ = _import_taskbank_important()
    if bundle in taskbank50:
        items = order_taskbank_items(bundle, task_select=str(task_select or "stratified"), seed=int(seed or 0))
        return [base_guard + str(getattr(it, "task", "") or "").strip() for it in items]

    if category == "ecommerce":
        core = [
            "浏览首页，切换至少 3 个 Tab/频道，随机打开 2 个商品/内容详情后返回。",
            "使用搜索功能搜索“蓝牙耳机”，在结果页尝试筛选/排序，打开一个商品详情并查看图片/详情区域。",
            "进入分类/频道页，选择一个类目进入列表，滑动浏览两屏并打开一个详情后返回。",
            "进入购物车/待购清单相关入口，查看页面结构后返回（不下单）。",
            "进入“我的/个人中心”，查看订单/收藏/足迹/设置等入口（不登录可跳过）。",
            "在商品详情页尝试“收藏/关注/加入购物车”等入口，如要求登录则取消并返回。",
            "尝试打开“活动/优惠/会员”相关页面，浏览后返回首页。",
            "打开客服/帮助中心/售后规则等入口，查看常见问题后返回。",
            "尝试分享入口（分享到系统分享面板）后立即取消，返回应用。",
            "通过搜索进入一个店铺/品牌页（或商品关联页面），浏览后返回首页。",
        ]
    elif category == "finance":
        core = [
            "浏览首页，查看常见功能入口（转账/理财/信用卡等），不要进入真实交易流程。",
            "进入登录/注册页面，查看支持的登录方式后返回（不要输入真实信息）。",
            "寻找“网点/ATM/附近”相关入口（如有），打开地图页后返回。",
            "浏览理财/基金/保险等产品列表页，打开一个产品详情后返回（不购买）。",
            "打开消息/公告/通知中心相关入口，浏览后返回。",
            "打开设置/隐私/安全中心相关入口，浏览后返回（不修改关键设置）。",
            "寻找“帮助/客服/在线客服”入口，打开后返回。",
            "查看“我的/账户/个人中心”入口，停留 3 秒后返回（不登录可跳过）。",
            "在首页尝试下拉刷新/滑动浏览，打开一个卡片详情后返回。",
            "完成一次完整的页面回环：首页 → 任意二级页面 → 再返回首页。",
        ]
    elif category == "travel":
        core = [
            "浏览首页，切换至少 2 个 Tab/频道，打开一个推荐内容/卡片后返回。",
            "使用搜索功能搜索“北京南站”（或任意地点），打开详情页并查看周边信息后返回。",
            "尝试规划路线：从“当前位置”到“附近商场/车站”（可选推荐），进入路线页后返回（不下单）。",
            "打开“附近/周边/推荐”入口，浏览列表并打开一个详情后返回。",
            "打开“收藏/历史/我的”入口，查看页面结构后返回（不登录可跳过）。",
            "尝试在地图/列表中缩放/滑动浏览 2 屏，打开一个标注点详情后返回。",
            "在搜索结果页尝试筛选/排序（如有），打开一个结果详情后返回。",
            "打开设置/帮助/客服相关入口，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成一次：首页 → 任意详情页 → 返回首页，并确保界面稳定。",
        ]
    elif category == "video":
        core = [
            "浏览首页推荐内容，滑动浏览 3 屏并打开一个内容详情/播放页后返回。",
            "使用搜索功能搜索“美食”，打开一个结果并进入播放页，停留 5 秒后返回。",
            "切换频道/Tab（如关注/同城/推荐/热门），每个 Tab 浏览一屏。",
            "在播放页尝试打开评论/弹幕/简介等区域，浏览后返回（不发布）。",
            "打开“我的/个人中心”，查看历史/收藏/设置等入口（不登录可跳过）。",
            "尝试在播放页点赞/收藏/关注，如要求登录则取消并返回。",
            "尝试打开“消息/通知/私信”入口（如有），浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "进入设置/隐私/关于等页面，浏览后返回。",
            "完成：首页 → 搜索 → 播放 → 返回首页 的链路。",
        ]
    elif category == "audio_reading":
        core = [
            "浏览首页推荐内容，滑动 3 屏并打开一个内容详情页后返回。",
            "使用搜索功能搜索“历史”，打开一个结果详情页并浏览后返回。",
            "切换频道/分类（如推荐/榜单/分类/书架），每个频道浏览一屏。",
            "打开一个内容并尝试开始播放/阅读，停留 5 秒后返回。",
            "打开“书架/收藏/历史”入口，查看列表后返回（不登录可跳过）。",
            "在内容详情页尝试收藏/加入书架，如要求登录则取消并返回。",
            "尝试打开评论/简介/章节列表等入口，浏览后返回（不发布）。",
            "进入设置/定时/下载/清理缓存等入口（如有），只浏览不执行危险操作。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 搜索 → 详情 → 返回首页 的链路。",
        ]
    elif category == "social":
        core = [
            "浏览首页内容流，滑动 3 屏并打开一个内容详情页后返回。",
            "使用搜索功能搜索“上海”，打开一个结果详情页后返回。",
            "切换至少 3 个 Tab/频道（如关注/推荐/热搜/发现），每个浏览一屏。",
            "打开消息/通知中心，浏览后返回（不发送/不发布）。",
            "打开个人主页/我的页面，查看设置/隐私/帮助入口后返回。",
            "打开一个话题/榜单/热搜入口，进入列表并打开一个详情后返回。",
            "尝试点赞/收藏一个内容，如要求登录则取消并返回。",
            "尝试分享入口并取消分享，返回应用。",
            "进入设置/关于/隐私政策页面，浏览后返回。",
            "完成：首页 → 详情 → 返回首页 的链路，确保 UI 稳定。",
        ]
    elif category == "productivity":
        core = [
            "浏览首页，切换至少 2 个 Tab/模块（如文档/消息/云盘/工具），每个浏览一屏。",
            "打开“搜索”，搜索“测试”，打开一个结果或空结果页后返回。",
            "打开“我的/个人中心”，查看设置/帮助/关于等入口后返回。",
            "打开消息/通知/协作相关入口，浏览后返回（不发送/不修改）。",
            "打开一个列表项（文档/文件/会话等），进入详情页后返回。",
            "尝试新建入口（新建文档/上传等），进入到下一步前停止并返回（不创建）。",
            "进入设置页面，查看隐私/权限/清理缓存入口后返回。",
            "打开帮助中心/客服入口，浏览常见问题后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成一次：首页 → 任意二级页面 → 返回首页。",
        ]
    elif category == "news":
        core = [
            "浏览首页资讯流，滑动 3 屏并打开一条新闻详情后返回。",
            "使用搜索功能搜索“科技”，打开一条结果详情后返回。",
            "切换频道（如推荐/热点/视频/本地），每个频道浏览一屏。",
            "在新闻详情页浏览评论/相关推荐区域（不发评论），然后返回。",
            "打开“我的/个人中心”，查看历史/收藏/设置等入口后返回。",
            "尝试收藏/关注频道，如要求登录则取消并返回。",
            "打开通知/消息/公告入口（如有），浏览后返回。",
            "进入设置/隐私/关于页面，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 搜索 → 详情 → 返回首页 的链路。",
        ]
    elif category == "photo_video_edit":
        core = [
            "浏览首页功能入口（修图/模板/相机/工具），打开一个功能页后返回。",
            "打开“相册/导入”入口，看到选择图片界面后立即返回（避免访问隐私内容）。",
            "打开一个模板/教程/素材推荐页，浏览一屏后返回。",
            "尝试搜索“证件照/滤镜”，打开一个结果页后返回。",
            "打开设置/隐私/权限相关页面，浏览后返回。",
            "打开帮助/教程/客服入口，浏览后返回。",
            "在首页滑动浏览 3 屏，打开一个推荐内容详情后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 任意二级页面 → 返回首页。",
            "尝试切换主题/语言/水印等设置入口（如有），只浏览不保存修改。",
        ]
    elif category == "education":
        core = [
            "浏览首页，查看常见功能入口（课程/练习/错题/工具），打开一个入口后返回。",
            "使用搜索功能搜索“数学”，打开一个结果/课程详情页后返回。",
            "切换频道/年级/科目（如有），每个浏览一屏。",
            "打开“我的/个人中心”，查看设置/帮助入口后返回（不登录可跳过）。",
            "打开“消息/通知”入口（如有），浏览后返回。",
            "打开“学习计划/打卡/积分”等入口（如有），只浏览不提交。",
            "打开“工具箱/拍照搜题”等入口，看到权限提示后取消并返回。",
            "进入设置/隐私/关于页面，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 任意详情页 → 返回首页。",
        ]
    else:
        core = [
            "浏览首页/主界面，切换至少 2 个 Tab/模块，打开一个二级页面后返回。",
            "使用搜索功能搜索“测试”，查看结果页后返回。",
            "打开设置/关于/隐私政策入口，浏览后返回。",
            "打开帮助/客服/反馈入口，浏览后返回。",
            "打开消息/通知入口（如有），浏览后返回。",
            "打开“我的/个人中心”入口（如有），查看主要入口后返回。",
            "滑动浏览列表 3 屏，打开一个详情页后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "尝试收藏/关注/点赞（如有），如要求登录则取消并返回。",
            "完成：主界面 → 任意二级页面 → 返回主界面。",
        ]

    # Prefix each with a stable guard to reduce cross-app drift.
    return [base_guard + t for t in core[:10]]


def _import_taskbank_important_full() -> tuple[Any, Any, Any, Any]:
    try:
        from scripts.harmony_app_taskbank_important import (
            IMPORTANT_APP_AREAS,
            IMPORTANT_APPS_OLD10,
            IMPORTANT_APPS_TASKBANK50,
            normalize_task_key,
        )
    except Exception:
        from harmony_app_taskbank_important import (
            IMPORTANT_APP_AREAS,
            IMPORTANT_APPS_OLD10,
            IMPORTANT_APPS_TASKBANK50,
            normalize_task_key,
        )
    return IMPORTANT_APPS_TASKBANK50, IMPORTANT_APPS_OLD10, IMPORTANT_APP_AREAS, normalize_task_key


def build_taskbank_report(*, bundles: list[str], k: int, seed: int, task_select: str) -> tuple[dict[str, Any], bool]:
    taskbank50, old10, app_areas, normalize_task_key = _import_taskbank_important_full()
    report: dict[str, Any] = {
        "created_at": iso_now(),
        "ok": True,
        "seed": int(seed or 0),
        "tasks_per_app": int(k),
        "task_select": str(task_select or ""),
        "apps": {},
    }

    ok = True
    for b in bundles:
        items = list(taskbank50.get(b) or [])
        old = list(old10.get(b) or [])
        taxonomy = list(app_areas.get(b) or [])

        key_to_indices: dict[str, list[int]] = {}
        for idx, it in enumerate(items, start=1):
            key = normalize_task_key(str(getattr(it, "task", "") or ""))
            key_to_indices.setdefault(key, []).append(idx)
        duplicates = [{"key": k, "indices": v} for k, v in key_to_indices.items() if len(v) > 1]

        old_keys = {normalize_task_key(str(t)) for t in old}
        overlap_old10 = [
            {"index": idx, "area": getattr(it, "area", ""), "task": getattr(it, "task", "")}
            for idx, it in enumerate(items, start=1)
            if normalize_task_key(str(getattr(it, "task", "") or "")) in old_keys
        ]

        area_counts = Counter(str(getattr(it, "area", "") or "") for it in items)
        missing_areas = [a for a in taxonomy if area_counts.get(a, 0) <= 0]
        extra_areas = sorted([a for a in area_counts.keys() if a and a not in set(taxonomy)])

        ordered_items = order_taskbank_items(b, task_select=str(task_select or "stratified"), seed=int(seed or 0))
        selected_items = ordered_items[: int(k)]
        selected_area_counts = Counter(str(getattr(it, "area", "") or "") for it in selected_items)
        selected = [
            {
                "index": idx,
                "area": getattr(it, "area", ""),
                "core_task": getattr(it, "task", ""),
                "full_task": make_task_guard(b) + str(getattr(it, "task", "") or "").strip(),
            }
            for idx, it in enumerate(selected_items, start=1)
        ]

        entry: dict[str, Any] = {
            "bundle": b,
            "old10_count": len(old),
            "taskbank50_count": len(items),
            "taxonomy": taxonomy,
            "bank_duplicates": duplicates,
            "overlap_old10": overlap_old10,
            "area_counts": dict(area_counts),
            "missing_areas": missing_areas,
            "extra_areas": extra_areas,
            "selected": selected,
            "selected_area_counts": dict(selected_area_counts),
        }

        if len(items) != 50 or len(old) != 10 or duplicates or overlap_old10 or missing_areas or extra_areas:
            ok = False
        report["apps"][b] = entry

    report["ok"] = ok
    return report, ok


def render_taskbank_report_md(report: dict[str, Any]) -> str:
    apps: dict[str, Any] = dict(report.get("apps") or {})
    lines: list[str] = []
    lines.append("# KTask Taskbank Report")
    lines.append("")
    lines.append(f"- created_at: {report.get('created_at')}")
    lines.append(f"- ok: {bool(report.get('ok'))}")
    lines.append(f"- tasks_per_app: {report.get('tasks_per_app')}")
    lines.append(f"- task_select: {report.get('task_select')}")
    lines.append(f"- seed: {report.get('seed')}")
    lines.append(f"- apps: {len(apps)}")
    lines.append("")

    lines.append("| bundle | bank50 | old10 | dup | overlap_old10 | areas_covered | selected_areas |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for b in sorted(apps.keys()):
        e = dict(apps[b] or {})
        taxonomy = list(e.get("taxonomy") or [])
        area_counts = dict(e.get("area_counts") or {})
        selected_area_counts = dict(e.get("selected_area_counts") or {})
        areas_total = len(taxonomy)
        areas_covered = len([a for a in taxonomy if int(area_counts.get(a, 0) or 0) > 0])
        selected_areas = len([a for a in taxonomy if int(selected_area_counts.get(a, 0) or 0) > 0])
        lines.append(
            "| "
            + b
            + " | "
            + str(e.get("taskbank50_count") or 0)
            + " | "
            + str(e.get("old10_count") or 0)
            + " | "
            + str(len(e.get("bank_duplicates") or []))
            + " | "
            + str(len(e.get("overlap_old10") or []))
            + " | "
            + f"{areas_covered}/{areas_total}"
            + " | "
            + f"{selected_areas}/{areas_total}"
            + " |"
        )

    lines.append("")
    for b in sorted(apps.keys()):
        e = dict(apps[b] or {})
        lines.append(f"## {b}")
        lines.append("")
        if e.get("missing_areas"):
            lines.append(f"- missing_areas: {e['missing_areas']}")
        if e.get("extra_areas"):
            lines.append(f"- extra_areas: {e['extra_areas']}")
        if e.get("bank_duplicates"):
            lines.append(f"- bank_duplicates: {len(e['bank_duplicates'])}")
        if e.get("overlap_old10"):
            lines.append(f"- overlap_old10: {len(e['overlap_old10'])}")
        lines.append(f"- area_counts: {json.dumps(e.get('area_counts') or {}, ensure_ascii=False, sort_keys=True)}")
        lines.append(
            f"- selected_area_counts: {json.dumps(e.get('selected_area_counts') or {}, ensure_ascii=False, sort_keys=True)}"
        )
        lines.append("")
    return "\n".join(lines) + "\n"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Batch test HarmonyOS apps and save Web UI-compatible runs.")
    p.add_argument("--base-url", default=os.getenv("PHONE_AGENT_BASE_URL", "http://211.71.15.50:8100/v1/"))
    p.add_argument("--model", default=os.getenv("PHONE_AGENT_MODEL", "autoglm-phone-9b"))
    p.add_argument("--apikey", default=os.getenv("PHONE_AGENT_API_KEY", "EMPTY"))
    p.add_argument(
        "--mode",
        choices=["task", "explore", "monkey"],
        default=os.getenv("PHONE_AGENT_TRAVERSE_MODE", "task"),
        help="Traversal mode: task=predefined tasks; explore=generic exploration prompt; monkey=random layout-based actions.",
    )
    p.add_argument("--device-id", default=os.getenv("PHONE_AGENT_DEVICE_ID"))
    p.add_argument(
        "--apps",
        nargs="*",
        default=None,
        help="Bundle names to test (space-separated or comma-separated). Default: built-in list",
    )
    p.add_argument(
        "--apps-scope",
        choices=["important", "all"],
        default=os.getenv("PHONE_AGENT_APPS_SCOPE", "important"),
        help="Built-in app list when --apps is omitted: important=HARMONY_OS_APPS_IMPORTANT; all=HARMONY_OS_APPS.",
    )
    p.add_argument("--max-apps", type=int, default=0, help="Limit number of apps (0 means no limit).")
    p.add_argument("--tasks-per-app", type=int, default=10, help="K tasks per app (task mode, important apps: 1..50).")
    p.add_argument(
        "--task-select",
        choices=["prefix", "random", "stratified"],
        default=os.getenv("PHONE_AGENT_TASK_SELECT", "stratified"),
        help="Task mode: select/order tasks from the 50-task bank. prefix=bank order; random=seeded shuffle; stratified=interleave by area taxonomy.",
    )
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument(
        "--check-launch",
        action="store_true",
        help="Only verify launching each built-in app bundle and write a report, then exit.",
    )
    p.add_argument(
        "--recover-back-n",
        type=int,
        default=int(os.getenv("PHONE_AGENT_RECOVER_BACK_N", "3")),
        help="If focus leaves the target app (task/monkey/explore), press Back N times then relaunch (default 3).",
    )
    p.add_argument(
        "--recover-max-attempts",
        type=int,
        default=int(os.getenv("PHONE_AGENT_RECOVER_MAX_ATTEMPTS", "3")),
        help="Max recovery attempts per step when focus leaves the target app (default 3).",
    )
    p.add_argument(
        "--recover-check-timeout-s",
        type=int,
        default=int(os.getenv("PHONE_AGENT_RECOVER_CHECK_TIMEOUT_S", "10")),
        help="Timeout seconds for checking current focus bundle via hidumper (default 10).",
    )
    p.add_argument(
        "--debug-focus-drift",
        action="store_true",
        help="Verbose logging for focus/foreground drift checks and recovery (task/monkey/explore).",
    )
    p.add_argument(
        "--no-guard-share-popup",
        action="store_true",
        help="Disable Taobao share-screenshot popup guard (HDC only).",
    )
    p.add_argument("--image-size-analyze", action="store_true", help="Enable per-step image size misuse analysis (hidumper).")
    p.add_argument("--no-image-size-analyze", action="store_true", help="Disable per-step image size misuse analysis.")
    p.add_argument(
        "--image-size-excess-mb",
        type=float,
        default=float(os.getenv("PHONE_AGENT_IMAGE_SIZE_EXCESS_MB", "0.1")),
        help="Excess memory threshold in MB (default 0.1).",
    )
    p.add_argument(
        "--image-size-max-issues",
        type=int,
        default=int(os.getenv("PHONE_AGENT_IMAGE_SIZE_MAX_ISSUES", "20")),
        help="Max issues to keep per step (default 20).",
    )
    p.add_argument(
        "--image-size-hidumper-timeout-s",
        type=int,
        default=int(os.getenv("PHONE_AGENT_IMAGE_SIZE_HIDUMPER_TIMEOUT_S", "60")),
        help="Hidumper timeout seconds (default 60).",
    )
    p.add_argument(
        "--delays",
        "--delay",
        dest="delay_s",
        type=float,
        default=1.0,
        help="Sleep seconds between steps/actions (default: 1.0). Alias: --delay.",
    )
    p.add_argument(
        "--shuffle-tasks",
        action="store_true",
        help="Shuffle all generated tasks across apps and execute in random order (no loss/dup).",
    )
    p.add_argument(
        "--clear-before-task",
        action="store_true",
        help="Clear background apps before each task (default: disabled).",
    )
    p.add_argument(
        "--clear-between-apps",
        action="store_true",
        help="Clear background apps when switching to a different app (only when shuffle is off, default: disabled).",
    )
    p.add_argument(
        "--resume-from",
        default="",
        help=(
            "Resume running remaining tasks from an existing batch. "
            "Provide a batch_id (e.g. 20260124_203524_118591) or a runs group dir "
            "(e.g. docs/deploy/web_runs/<some_dir> that contains <app_dir>/taskXX)."
        ),
    )
    p.add_argument("--runs-root", default=str((REPO_ROOT / "docs/deploy/web_runs").resolve()))
    p.add_argument("--dry-run", action="store_true", help="Only generate tasks + report placeholders, do not execute.")
    p.add_argument("--seed", type=int, default=0, help="Random seed for run_id generation.")
    p.add_argument(
        "--no-write-task-plan",
        dest="write_task_plan",
        action="store_false",
        help="Do not write docs/deploy/batch_app_test/tasks-<batch_id>.json",
    )
    p.set_defaults(write_task_plan=True)
    return p.parse_args()


def main() -> int:
    load_dotenv(str(REPO_ROOT / ".env"))
    ensure_repo_on_syspath()
    args = parse_args()
    if getattr(args, "base_url", None):
        args.base_url = str(args.base_url).rstrip("/")

    resume_from = str(getattr(args, "resume_from", "") or "").strip()
    resume_batch_id_override = ""
    if "::" in resume_from:
        left, right = resume_from.rsplit("::", 1)
        if right.strip():
            resume_from = left.strip()
            resume_batch_id_override = right.strip()
    mode = str(getattr(args, "mode", "task") or "task").strip().lower()
    check_launch = bool(getattr(args, "check_launch", False))
    if resume_batch_id_override and not resume_from:
        print("[error] --resume-from '<runs_group_dir>::<batch_id>' requires a non-empty runs_group_dir.", file=sys.stderr)
        return 2
    if check_launch and resume_from:
        print("--resume-from cannot be used with --check-launch.", file=sys.stderr)
        return 2

    os.environ.setdefault("PHONE_AGENT_DEVICE_TYPE", "hdc")
    if args.no_image_size_analyze:
        os.environ["PHONE_AGENT_IMAGE_SIZE_ANALYZE"] = "0"
    elif args.image_size_analyze:
        os.environ["PHONE_AGENT_IMAGE_SIZE_ANALYZE"] = "1"
    os.environ["PHONE_AGENT_IMAGE_SIZE_EXCESS_MB"] = str(args.image_size_excess_mb)
    os.environ["PHONE_AGENT_IMAGE_SIZE_MAX_ISSUES"] = str(args.image_size_max_issues)
    os.environ["PHONE_AGENT_IMAGE_SIZE_HIDUMPER_TIMEOUT_S"] = str(args.image_size_hidumper_timeout_s)
    delay_s = max(0.0, float(args.delay_s))
    # Ensure action delays follow the step delay knob (default 0s).
    os.environ["PHONE_AGENT_TAP_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_DOUBLE_TAP_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_LONG_PRESS_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_SWIPE_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_BACK_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_HOME_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_LAUNCH_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_TEXT_INPUT_DELAY"] = str(delay_s)

    if check_launch:
        from phone_agent.config.apps_harmonyos import APP_ABILITIES

        check_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = REPO_ROOT / "docs/deploy/batch_app_test"
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"launch_check_{check_id}.json"
        md_path = out_dir / f"launch_check_{check_id}.md"

        check_bundles = [
            normalize_bundle(b)
            for b in expand_bundle_args(
                (
                args.apps
                if args.apps
                else get_builtin_bundles(args.apps_scope)
                )
            )
        ]
        check_bundles = [b for b in check_bundles if b]

        # De-duplicate while preserving order.
        seen_check: set[str] = set()
        uniq_check: list[str] = []
        for b in check_bundles:
            if b in seen_check:
                continue
            seen_check.add(b)
            uniq_check.append(b)
        check_bundles = uniq_check
        if args.max_apps and args.max_apps > 0:
            check_bundles = check_bundles[: args.max_apps]

        device_id = args.device_id or detect_hdc_device(preferred_bundles=check_bundles)
        rows: list[dict[str, Any]] = []
        cannot_start: list[str] = []
        suggest_abilities: dict[str, str] = {}

        for i, bundle in enumerate(check_bundles, start=1):
            ability_hint = APP_ABILITIES.get(bundle)
            info = launch_by_bundle(bundle=bundle, device_id=device_id, ability=ability_hint, delay_s=max(1.0, delay_s))
            ok = bool(info.get("ok"))

            bm_main = info.get("bm_main_ability")
            if isinstance(bm_main, str) and bm_main.strip():
                if (not isinstance(ability_hint, str)) or ability_hint.strip() != bm_main.strip():
                    suggest_abilities[bundle] = bm_main.strip()

            attempts = info.get("attempts") if isinstance(info, dict) else None
            last_attempt = attempts[-1] if isinstance(attempts, list) and attempts else None
            last_output = None
            if isinstance(last_attempt, dict):
                last_output = last_attempt.get("output") or last_attempt.get("error")
            if isinstance(last_output, str):
                last_output = last_output.strip().splitlines()[0] if last_output.strip() else None

            if not ok:
                cannot_start.append(bundle)

            rows.append(
                {
                    "index": i,
                    "bundle": bundle,
                    "ok": ok,
                    "ability_hint": ability_hint,
                    "bm_main_ability": bm_main,
                    "bm_main_module": info.get("bm_main_module"),
                    "used_ability": info.get("ability"),
                    "used_module": info.get("module"),
                    "foreground_bundle": info.get("foreground_bundle"),
                    "foreground_ability": info.get("foreground_ability"),
                    "foreground_module": info.get("foreground_module"),
                    "focus_bundle": info.get("focus_bundle"),
                    "bm_error": info.get("bm_error"),
                    "last_output": last_output,
                }
            )

            print(
                f"[{i:03d}/{len(check_bundles):03d}] "
                f"{'PASS' if ok else 'FAIL'} bundle={bundle} "
                f"ability={rows[-1].get('used_ability') or ''} "
                f"fg={rows[-1].get('foreground_bundle') or ''} "
                f"focus={rows[-1].get('focus_bundle') or ''}",
                flush=True,
            )

        payload = {
            "check_id": check_id,
            "created_at": iso_now(),
            "device_id": device_id,
            "total": len(check_bundles),
            "passed": len([r for r in rows if r.get("ok")]),
            "failed": len(cannot_start),
            "cannot_start": cannot_start,
            "suggest_abilities": suggest_abilities,
            "rows": rows,
        }
        write_json(json_path, payload)

        md_lines: list[str] = []
        md_lines.append("# Harmony App Launch Check")
        md_lines.append("")
        md_lines.append(f"- check_id: {check_id}")
        md_lines.append(f"- created_at: {payload['created_at']}")
        md_lines.append(f"- device_id: {device_id}")
        md_lines.append(f"- total: {payload['total']}")
        md_lines.append(f"- passed: {payload['passed']}")
        md_lines.append(f"- failed: {payload['failed']}")
        md_lines.append("")

        if cannot_start:
            md_lines.append("## Cannot Start")
            md_lines.append("")
            for b in cannot_start:
                md_lines.append(f"- {b}")
            md_lines.append("")

        if suggest_abilities:
            md_lines.append("## Suggested APP_ABILITIES Updates")
            md_lines.append("")
            md_lines.append("```python")
            for b, a in sorted(suggest_abilities.items(), key=lambda x: x[0]):
                md_lines.append(f'    \"{b}\": \"{a}\",')
            md_lines.append("```")
            md_lines.append("")

        md_lines.append("## Details")
        md_lines.append("")
        md_lines.append("| # | bundle | status | used_ability | bm_main_ability | fg_bundle | focus_bundle | hint_ability | note |")
        md_lines.append("|---:|---|---|---|---|---|---|---|")
        for r in rows:
            md_lines.append(
                "| "
                + str(r.get("index") or 0)
                + " | "
                + str(r.get("bundle") or "")
                + " | "
                + ("PASS" if r.get("ok") else "FAIL")
                + " | "
                + str(r.get("used_ability") or "")
                + " | "
                + str(r.get("bm_main_ability") or "")
                + " | "
                + str(r.get("foreground_bundle") or "")
                + " | "
                + str(r.get("focus_bundle") or "")
                + " | "
                + str(r.get("ability_hint") or "")
                + " | "
                + str(r.get("last_output") or r.get("bm_error") or "")
                + " |"
            )
        md_lines.append("")
        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

        print(f"Wrote launch check json: {json_path}")
        print(f"Wrote launch check md: {md_path}")
        return 0

    report_dir = REPO_ROOT / "docs/deploy/batch_app_test"
    report_dir.mkdir(parents=True, exist_ok=True)

    is_resume = bool(resume_from)
    resume_session_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f") if is_resume else ""

    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)

    tasks_plan: dict[str, list[str]] = {}
    bundles: list[str] = []
    runs_group_dir: Path | None = None

    if is_resume:
        args.write_task_plan = False

        resume_path = Path(resume_from)
        if not resume_path.is_absolute() and not resume_path.exists():
            candidate = (REPO_ROOT / resume_path).resolve()
            if candidate.exists():
                resume_path = candidate

        batch_id: str | None = None
        sample_task_meta: dict[str, Any] | None = None
        if resume_path.exists():
            runs_group_dir = resume_path
            name_batch_id = None
            m = re.search(r"\d{8}_\d{6}_\d+", runs_group_dir.name)
            name_batch_id = m.group(0) if m else None

            batch_counts, sample_meta_by_batch = collect_batch_id_counts_from_runs_group_dir(runs_group_dir)
            if not batch_counts and not name_batch_id:
                print(
                    f"[error] Failed to infer batch_id from empty runs dir (no meta.json and no batch_id in dir name): {runs_group_dir}",
                    file=sys.stderr,
                )
                print(
                    "Hint: pass explicit batch id: --resume-from '<runs_group_dir>::<batch_id>'",
                    file=sys.stderr,
                )
                return 2

            if resume_batch_id_override:
                if not _looks_like_batch_id(resume_batch_id_override):
                    print(
                        f"[error] Invalid resume batch_id override: {resume_batch_id_override} (expected YYYYMMDD_HHMMSS_micro)",
                        file=sys.stderr,
                    )
                    return 2
                batch_id = resume_batch_id_override
            else:
                # Prefer batch_id from directory name if a tasks plan exists for it.
                if name_batch_id and (report_dir / f"tasks-{name_batch_id}.json").exists():
                    batch_id = name_batch_id
                else:
                    candidates = [bid for bid in batch_counts.keys() if (report_dir / f"tasks-{bid}.json").exists()]
                    if len(candidates) == 1:
                        batch_id = candidates[0]
                    elif len(candidates) > 1:
                        candidates.sort(key=lambda x: int(batch_counts.get(x) or 0), reverse=True)
                        batch_id = candidates[0]
                    elif name_batch_id:
                        batch_id = name_batch_id
                    elif batch_counts:
                        batch_id = batch_counts.most_common(1)[0][0]

            if not batch_id:
                print(f"[error] Failed to infer batch_id from runs group dir: {runs_group_dir}", file=sys.stderr)
                return 2

            if batch_counts and len(batch_counts) > 1 and not resume_batch_id_override:
                counts_str = ", ".join(f"{k}={v}" for k, v in batch_counts.most_common())
                print(
                    f"[warn] Multiple batch_ids detected under runs dir; using batch_id={batch_id}. counts=({counts_str}). "
                    "To override: --resume-from '<runs_group_dir>::<batch_id>'",
                    file=sys.stderr,
                )
            elif not batch_counts:
                print(
                    f"[info] No meta.json found under runs dir; assuming 0 tasks executed yet. batch_id={batch_id}",
                    file=sys.stderr,
                )

            sample_task_meta = sample_meta_by_batch.get(batch_id) or (
                next(iter(sample_meta_by_batch.values())) if sample_meta_by_batch else None
            )
        else:
            if resume_batch_id_override:
                print(f"[error] runs_group_dir not found: {resume_path}", file=sys.stderr)
                return 2
            batch_id = resume_from.strip()
            if not _looks_like_batch_id(batch_id):
                print(
                    f"[error] --resume-from expects a batch_id or existing runs dir; got: {resume_from}",
                    file=sys.stderr,
                )
                return 2
            runs_group_dir = runs_root / batch_id

        tasks_plan_path = report_dir / f"tasks-{batch_id}.json"
        if not tasks_plan_path.exists():
            print(f"[error] tasks plan not found: {tasks_plan_path}", file=sys.stderr)
            return 2
        try:
            raw = json.loads(tasks_plan_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[error] Failed to read tasks plan: {tasks_plan_path} ({type(e).__name__}: {e})", file=sys.stderr)
            return 2
        if not isinstance(raw, dict):
            print(f"[error] Invalid tasks plan format (expected dict): {tasks_plan_path}", file=sys.stderr)
            return 2
        for k, v in raw.items():
            bundle = normalize_bundle(str(k))
            if not bundle or not isinstance(v, list):
                continue
            tasks: list[str] = []
            for it in v:
                s = str(it or "").strip()
                if s:
                    tasks.append(s)
            tasks_plan[bundle] = tasks

        if isinstance(sample_task_meta, dict):
            mode_from_meta = str(sample_task_meta.get("mode") or "").strip().lower()
            if mode_from_meta in ("task", "explore", "monkey") and mode_from_meta and mode_from_meta != mode:
                print(
                    f"[warn] Overriding --mode {mode} -> {mode_from_meta} (from resumed runs meta.json)",
                    file=sys.stderr,
                )
                mode = mode_from_meta

        tasks_meta_path = report_dir / f"tasks-meta-{batch_id}.json"
        if tasks_meta_path.exists():
            try:
                tasks_meta = json.loads(tasks_meta_path.read_text(encoding="utf-8"))
            except Exception:
                tasks_meta = None
            if isinstance(tasks_meta, dict):
                if not int(args.seed or 0) and isinstance(tasks_meta.get("seed"), int):
                    args.seed = int(tasks_meta.get("seed") or 0)
                if isinstance(tasks_meta.get("tasks_per_app"), int) and int(tasks_meta.get("tasks_per_app") or 0) > 0:
                    args.tasks_per_app = int(tasks_meta.get("tasks_per_app") or args.tasks_per_app)
                if isinstance(tasks_meta.get("task_select"), str) and tasks_meta.get("task_select").strip():
                    args.task_select = tasks_meta.get("task_select").strip()

        bundles = list(tasks_plan.keys())
        if args.apps:
            wanted = {normalize_bundle(x) for x in expand_bundle_args(args.apps)}
            bundles = [b for b in bundles if b in wanted]
        if args.max_apps and args.max_apps > 0:
            bundles = bundles[: args.max_apps]

        important_set = set(HARMONY_OS_APPS_IMPORTANT)
        skipped = [b for b in bundles if b not in important_set]
        if skipped:
            print(
                f"[warn] Ignoring non-important bundles from tasks plan ({len(skipped)}): {skipped[:8]}{'...' if len(skipped) > 8 else ''}",
                file=sys.stderr,
            )
        bundles = [b for b in bundles if b in important_set]
        if not bundles:
            print("No bundles selected after filtering to HARMONY_OS_APPS_IMPORTANT.", file=sys.stderr)
            return 2
        tasks_plan = {b: tasks_plan[b] for b in bundles}

    else:
        if str(getattr(args, "apps_scope", "") or "").strip().lower() == "all":
            print(
                "[warn] batch_harmony_app_tester_KTask.py only supports HARMONY_OS_APPS_IMPORTANT; ignoring --apps-scope all",
                file=sys.stderr,
            )
            args.apps_scope = "important"

        bundles = [
            normalize_bundle(b)
            for b in expand_bundle_args(args.apps if args.apps else get_builtin_bundles(args.apps_scope))
        ]
        bundles = [b for b in bundles if b]
        # De-duplicate while preserving order.
        seen: set[str] = set()
        uniq_bundles: list[str] = []
        for b in bundles:
            if b in seen:
                continue
            seen.add(b)
            uniq_bundles.append(b)
        bundles = uniq_bundles

        important_set = set(HARMONY_OS_APPS_IMPORTANT)
        skipped = [b for b in bundles if b not in important_set]
        if skipped:
            print(
                f"[warn] Ignoring non-important bundles ({len(skipped)}): {skipped[:8]}{'...' if len(skipped) > 8 else ''}",
                file=sys.stderr,
            )
        bundles = [b for b in bundles if b in important_set]
        if not bundles:
            print("No bundles selected after filtering to HARMONY_OS_APPS_IMPORTANT.", file=sys.stderr)
            return 2

        if args.max_apps and args.max_apps > 0:
            bundles = bundles[: args.max_apps]

        from phone_agent.traversal_modes import make_explore_prompt, stable_int_seed

        if mode == "task":
            if not (1 <= int(args.tasks_per_app) <= 50):
                print("--tasks-per-app must be within 1..50 for KTask task mode.", file=sys.stderr)
                return 2
            tasks_plan = {
                b: generate_tasks(b, task_select=args.task_select, seed=int(args.seed or 0))[: int(args.tasks_per_app)]
                for b in bundles
            }
        elif mode == "explore":
            tasks_plan = {}
            for b in bundles:
                tasks: list[str] = []
                for i in range(1, int(args.tasks_per_app) + 1):
                    s = stable_int_seed("batch_explore", str(args.seed or 0), b, str(i))
                    tasks.append(make_explore_prompt(lang="cn", bundle=b, seed=s))
                tasks_plan[b] = tasks
        elif mode == "monkey":
            tasks_plan = {}
            for b in bundles:
                tasks = []
                for i in range(1, int(args.tasks_per_app) + 1):
                    s = stable_int_seed("batch_monkey", str(args.seed or 0), b, str(i))
                    tasks.append(f"[monkey] random layout traversal (seed={s}) bundle={b}")
                tasks_plan[b] = tasks
        else:
            print(f"Unknown mode: {mode}", file=sys.stderr)
            return 2

        batch_started_at = datetime.now()
        # Use microseconds to avoid collisions when launching multiple batches within the same second (e.g. K sweeps / dry-run).
        batch_id = batch_started_at.strftime("%Y%m%d_%H%M%S_%f")
        runs_group_dir = runs_root / batch_id

    if not runs_group_dir:
        print("[error] Internal error: runs_group_dir is not set.", file=sys.stderr)
        return 2
    runs_group_dir.mkdir(parents=True, exist_ok=True)

    if args.seed:
        random.seed(args.seed)

    need_model = mode in ("task", "explore")
    if need_model and not args.base_url:
        print("Missing --base-url (or set PHONE_AGENT_BASE_URL in .env)", file=sys.stderr)
        return 2

    report_path = report_dir / f"report_{batch_id}.md"
    if is_resume and args.dry_run and resume_session_id:
        report_path = report_dir / f"report_{batch_id}.resume_dry_run_{resume_session_id}.md"
    tasks_plan_path = report_dir / f"tasks-{batch_id}.json"
    tasks_meta_path = report_dir / f"tasks-meta-{batch_id}.json"
    taskbank_report_json_path = report_dir / f"taskbank_report_{batch_id}.json"
    taskbank_report_md_path = report_dir / f"taskbank_report_{batch_id}.md"

    if (not is_resume) and mode == "task":
        report, ok = build_taskbank_report(
            bundles=bundles,
            k=int(args.tasks_per_app),
            seed=int(args.seed or 0),
            task_select=str(args.task_select or "stratified"),
        )
        write_json(taskbank_report_json_path, report)
        taskbank_report_md_path.write_text(render_taskbank_report_md(report), encoding="utf-8")
        write_json(
            tasks_meta_path,
            {
                "created_at": iso_now(),
                "seed": int(args.seed or 0),
                "tasks_per_app": int(args.tasks_per_app),
                "task_select": str(args.task_select or "stratified"),
                "apps": {b: report.get("apps", {}).get(b, {}).get("selected", []) for b in bundles},
            },
        )
        if not ok:
            print(
                f"[error] Taskbank validation failed; wrote: {taskbank_report_json_path} and {taskbank_report_md_path}",
                file=sys.stderr,
            )
            return 2

    if args.write_task_plan and not is_resume:
        write_json(tasks_plan_path, tasks_plan)

    resume_done_by_bundle: dict[str, set[int]] = {}
    resume_remaining_by_bundle: dict[str, list[int]] = {}
    resume_existing_rows: list[dict[str, Any]] = []
    if is_resume:
        total_done = 0
        total_remaining = 0
        for bundle in bundles:
            tasks = tasks_plan.get(bundle) or []
            bundle_no_prefix = bundle[4:] if bundle.startswith("com.") else bundle
            app_dir = f"{bundle_no_prefix}_t"
            done: set[int] = set()
            remaining: list[int] = []
            for idx in range(1, len(tasks) + 1):
                run_dir = runs_group_dir / app_dir / f"task{idx:02d}"
                meta_path = run_dir / "meta.json"
                if meta_path.exists():
                    try:
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    except Exception:
                        meta = None
                    if isinstance(meta, dict) and meta.get("ended_at"):
                        done.add(idx)
                        total_done += 1
                        resume_existing_rows.append(
                            {
                                "bundle": bundle,
                                "task_index": idx,
                                "run_id": meta.get("run_id") or f"{batch_id}~{app_dir}~task{idx:02d}",
                                "run_dir": str(run_dir),
                                "status": meta.get("status") or "DONE",
                            }
                        )
                        continue
                remaining.append(idx)
                total_remaining += 1
            resume_done_by_bundle[bundle] = done
            resume_remaining_by_bundle[bundle] = remaining

    if args.dry_run:
        args_dump = dict(vars(args))
        if "apikey" in args_dump:
            args_dump["apikey"] = _redact_secret(str(args_dump.get("apikey") or ""))

        md_lines: list[str] = []
        md_lines.append("# Batch App Test (dry-run)")
        md_lines.append("")
        md_lines.append(f"- created_at: {iso_now()}")
        md_lines.append(f"- mode: {mode}")
        md_lines.append(f"- need_model: {need_model}")
        md_lines.append(f"- apps_scope: {args.apps_scope}")
        md_lines.append(f"- apps: {len(bundles)}")
        md_lines.append(f"- shuffle_tasks: {bool(args.shuffle_tasks)}")
        md_lines.append(f"- seed: {args.seed or 'default'}")
        md_lines.append(f"- tasks_per_app: {args.tasks_per_app}")
        md_lines.append(f"- max_steps: {args.max_steps}")
        md_lines.append(f"- delay_s: {delay_s}")
        md_lines.append(f"- runs_root: {runs_root}")
        md_lines.append(f"- runs_group_dir: {runs_group_dir}")
        md_lines.append(f"- report_path: {report_path}")
        md_lines.append(f"- tasks_plan_path: {tasks_plan_path}")
        if mode == "task":
            md_lines.append(f"- tasks_meta_path: {tasks_meta_path}")
            md_lines.append(f"- taskbank_report_json_path: {taskbank_report_json_path}")
            md_lines.append(f"- taskbank_report_md_path: {taskbank_report_md_path}")
        md_lines.append("")

        if is_resume:
            md_lines.append("## Resume Summary")
            md_lines.append("")
            md_lines.append(f"- resume_from: {resume_from}")
            md_lines.append("| bundle | done | remaining |")
            md_lines.append("|---|---:|---:|")
            for b in bundles:
                done = resume_done_by_bundle.get(b) or set()
                remaining = resume_remaining_by_bundle.get(b) or []
                md_lines.append(f"| {b} | {len(done)} | {len(remaining)} |")
            md_lines.append("")

        md_lines.append("## Apps List")
        md_lines.append("")
        for b in bundles:
            md_lines.append(f"- {b}")
        md_lines.append("")

        md_lines.append("## Args (Full)")
        md_lines.append("")
        md_lines.append("```json")
        md_lines.append(json.dumps(args_dump, ensure_ascii=False, indent=2, sort_keys=True))
        md_lines.append("```")
        md_lines.append("")
        md_lines.append("已读取任务计划并计算待执行任务（未执行）。" if is_resume else "已生成任务计划（未执行）。")
        md_lines.append("")
        report_path.write_text("\n".join(md_lines), encoding="utf-8")
        print(f"[dry-run] wrote: {report_path}")
        return 0

    # Imports after env is loaded and after dry-run short-circuit.
    import ast

    from phone_agent.actions.handler import ActionHandler
    from phone_agent.actions.handler import finish as finish_action
    from phone_agent.config.apps_harmonyos import APP_ABILITIES
    from phone_agent.config import get_system_prompt
    from phone_agent.device_factory import DeviceType, get_device_factory, set_device_type
    from phone_agent.hdc import set_hdc_verbose
    from phone_agent.hdc.image_size_misuse import analyze_image_size_misuse_and_write_files
    from phone_agent.model.client import MessageBuilder
    from phone_agent.traversal_modes import MonkeyConfig, pick_monkey_action, stable_int_seed

    set_device_type(DeviceType.HDC)
    set_hdc_verbose(False)

    device_id = args.device_id or detect_hdc_device(preferred_bundles=bundles)
    model_timeout_s = float(os.getenv("PHONE_AGENT_MODEL_TIMEOUT_S", "120"))

    client = None
    system_prompt = ""
    if need_model:
        from openai import OpenAI

        client = OpenAI(base_url=args.base_url, api_key=args.apikey, timeout=90.0)
        system_prompt = get_system_prompt("cn")
    device_factory = get_device_factory()
    model_executor = ThreadPoolExecutor(max_workers=1) if need_model else None
    image_executor = ThreadPoolExecutor(max_workers=1)
    print_lock = threading.Lock()

    logs_dir = REPO_ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_suffix = f".resume_{resume_session_id}" if is_resume and resume_session_id else ""
    log_path = logs_dir / f"batch_harmony_app_tester-{batch_id}{log_suffix}.log"
    log_fp = None
    try:
        log_fp = open(log_path, "w", encoding="utf-8")
        log_cfg = dict(vars(args))
        if "apikey" in log_cfg:
            log_cfg["apikey"] = _redact_secret(str(log_cfg.get("apikey") or ""))
        header = {
            "ts": iso_now(),
            "script": "scripts/batch_harmony_app_tester_KTask.py",
            "batch_id": batch_id,
            "mode": mode,
            "need_model": need_model,
            "device_id": device_id,
            "runs_root": str(runs_root),
            "runs_group_dir": str(runs_group_dir),
            "report_path": str(report_path),
            "tasks_plan_path": str(tasks_plan_path),
            "resume_from": resume_from if is_resume else "",
            "config": log_cfg,
        }
        log_fp.write("# batch_harmony_app_tester run\n")
        log_fp.write(json.dumps(header, ensure_ascii=False, indent=2) + "\n\n")
        log_fp.flush()
    except Exception:
        log_fp = None

    def _write_log_line(line: str) -> None:
        if log_fp is None:
            return
        try:
            log_fp.write(line + "\n")
            log_fp.flush()
        except Exception:
            return

    def log(msg: str) -> None:
        with print_lock:
            line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
            print(line, flush=True)
            _write_log_line(line)

    def shorten_text(s: str, max_len: int = 120) -> str:
        t = " ".join((s or "").split())
        if len(t) <= max_len:
            return t
        return t[: max_len - 1] + "…"

    def is_retryable_model_error(exc: Exception) -> bool:
        # Best-effort parsing for OpenAI-compatible clients.
        text = str(exc)
        if "Error code: 429" in text:
            return True
        if any(f"Error code: {c}" in text for c in (500, 502, 503, 504)):
            return True
        if any(k in text.lower() for k in ("timeout", "timed out", "connection", "connect", "read error")):
            return True
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status_code, int) and status_code in (429, 500, 502, 503, 504):
            return True
        return False

    def request_model(messages: list[dict[str, Any]]) -> str:
        if client is None:
            raise RuntimeError("model_not_configured")
        last: Exception | None = None
        for attempt in range(1, 6):
            try:
                completion = client.chat.completions.create(
                    messages=messages,
                    model=args.model,
                    max_tokens=3000,
                    temperature=0.1,
                    top_p=0.85,
                    frequency_penalty=0.2,
                    stream=False,
                )
                return (completion.choices[0].message.content or "").strip()
            except Exception as e:
                last = e
                if attempt >= 5 or not is_retryable_model_error(e):
                    raise
                time.sleep(1.0 * (2 ** (attempt - 1)))
        raise last or RuntimeError("model_request_failed")

    def split_thinking_action(raw: str) -> tuple[str, str]:
        raw = raw or ""
        if "finish(message=" in raw:
            thinking_part, rest = raw.split("finish(message=", 1)
            return thinking_part.strip(), "finish(message=" + rest.strip()
        if "do(action=" in raw:
            thinking_part, rest = raw.split("do(action=", 1)
            return thinking_part.strip(), "do(action=" + rest.strip()
        return "", raw.strip()

    def parse_action_silent(raw: str) -> tuple[str, dict[str, Any]]:
        thinking, response = split_thinking_action(raw)
        if response.startswith('do(action="Type"') or response.startswith('do(action="Type_Name"'):
            text = response.split("text=", 1)[1][1:-2]
            return thinking, {"_metadata": "do", "action": "Type", "text": text}
        if response.startswith("do"):
            response_escaped = response.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
            tree = ast.parse(response_escaped, mode="eval")
            if not isinstance(tree.body, ast.Call):
                raise ValueError("Expected a function call")
            action: dict[str, Any] = {"_metadata": "do"}
            for keyword in tree.body.keywords:
                key = keyword.arg
                value = ast.literal_eval(keyword.value)
                action[key] = value
            return thinking, action
        if response.startswith("finish"):
            return thinking, {"_metadata": "finish", "message": response.replace("finish(message=", "")[1:-2]}
        raise ValueError(f"Failed to parse action: {response}")

    summary_rows: list[dict[str, Any]] = list(resume_existing_rows) if is_resume else []

    execution_plan: list[tuple[str, int, str]] = []
    if args.shuffle_tasks:
        per_bundle: dict[str, list[tuple[int, str]]] = {}
        for bundle in bundles:
            if is_resume:
                remaining = resume_remaining_by_bundle.get(bundle) or []
                per_bundle[bundle] = [(idx, tasks_plan[bundle][idx - 1]) for idx in remaining]
            else:
                per_bundle[bundle] = list(enumerate(tasks_plan[bundle], start=1))
            random.shuffle(per_bundle[bundle])

        last_bundle: str | None = None
        while True:
            candidates = [b for b, items in per_bundle.items() if items and b != last_bundle]
            if not candidates:
                candidates = [b for b, items in per_bundle.items() if items]
            if not candidates:
                break
            pick = random.choice(candidates)
            idx, task = per_bundle[pick].pop()
            execution_plan.append((pick, idx, task))
            last_bundle = pick
    else:
        for bundle in bundles:
            if is_resume:
                remaining = resume_remaining_by_bundle.get(bundle) or []
                for idx in remaining:
                    execution_plan.append((bundle, idx, tasks_plan[bundle][idx - 1]))
            else:
                for idx, task in enumerate(tasks_plan[bundle], start=1):
                    execution_plan.append((bundle, idx, task))

    total_runs = len(execution_plan)
    log("Batch run starting")
    log(f"device_id={device_id} base_url={args.base_url} model={args.model}")
    log(f"runs_root={runs_root}")
    log(f"runs_group_dir={runs_group_dir}")
    log(f"batch_id={batch_id}")
    log(f"report_path={report_path}")
    log(f"tasks_plan_path={tasks_plan_path}")
    if is_resume:
        done = sum(len(v or []) for v in resume_done_by_bundle.values())
        remaining = sum(len(v or []) for v in resume_remaining_by_bundle.values())
        log(f"[resume] resume_from={resume_from} done={done} remaining={remaining}")
    log(
        f"apps={len(bundles)} total_runs={total_runs} tasks_per_app={args.tasks_per_app} max_steps={args.max_steps} delay_s={delay_s}"
    )
    log(
        "image_size_analyze="
        + (
            "0"
            if args.no_image_size_analyze
            else "1"
            if args.image_size_analyze
            else os.getenv("PHONE_AGENT_IMAGE_SIZE_ANALYZE", "auto")
        )
        + f" excess_mb={args.image_size_excess_mb} max_issues={args.image_size_max_issues} hidumper_timeout_s={args.image_size_hidumper_timeout_s}"
    )

    # Dedup "image size misuse" across tasks within the same batch run, per app bundle.
    # Key: bundle_name, Value: set of pixel_map_id already reported.
    seen_issue_keys_by_bundle: dict[str, set[str]] = {}

    prev_bundle: str | None = None
    for run_no, (bundle, idx, task) in enumerate(execution_plan, start=1):
        if True:
            ability = APP_ABILITIES.get(bundle, "EntryAbility")
            bundle_no_prefix = bundle[4:] if bundle.startswith("com.") else bundle
            app_dir = f"{bundle_no_prefix}_t"
            test_dir = f"task{int(idx):02d}"
            run_id = f"{batch_id}~{app_dir}~{test_dir}"
            run_dir = runs_group_dir / app_dir / test_dir
            files_dir = run_dir / "files"

            if is_resume and run_dir.exists():
                meta_path_existing = run_dir / "meta.json"
                if meta_path_existing.exists():
                    try:
                        meta_existing = json.loads(meta_path_existing.read_text(encoding="utf-8"))
                    except Exception:
                        meta_existing = None
                    if isinstance(meta_existing, dict) and meta_existing.get("ended_at"):
                        if not any(
                            row.get("bundle") == bundle and int(row.get("task_index") or 0) == int(idx) for row in summary_rows
                        ):
                            summary_rows.append(
                                {
                                    "bundle": bundle,
                                    "task_index": idx,
                                    "run_id": meta_existing.get("run_id") or run_id,
                                    "run_dir": str(run_dir),
                                    "status": meta_existing.get("status") or "DONE",
                                }
                            )
                        log(f"[run {run_no}/{total_runs}] already completed; skip bundle={bundle} task_index={idx}")
                        continue

                backup_tag = resume_session_id or datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                backup_dir = run_dir.with_name(f"{run_dir.name}.incomplete_{backup_tag}")
                try:
                    run_dir.rename(backup_dir)
                except Exception as e:
                    log(f"[warn] Failed to backup incomplete dir: {run_dir} ({type(e).__name__}: {e})")
                else:
                    log(f"[resume] Moved incomplete dir: {run_dir} -> {backup_dir}")

            files_dir.mkdir(parents=True, exist_ok=True)

            meta_path = run_dir / "meta.json"
            events_path = run_dir / "events.ndjson"

            run_seed = stable_int_seed("batch_run", mode, str(args.seed or 0), bundle, str(idx))
            rng = random.Random(run_seed)
            monkey_cfg = MonkeyConfig()
            recent_bounds: set[tuple[int, int, int, int]] = set()
            recover_stats: dict[str, Any] = {
                "drift_events": 0,
                "recover_attempts": 0,
                "recover_success": 0,
                "recover_fail": 0,
                "recover_back_presses": 0,
                "drift_records": [],
            }

            meta: dict[str, Any] = {
                "run_id": run_id,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "source": "batch_harmony_app_tester_KTask.py",
                "bundle_name": bundle,
                "ability": ability,
                "device_type": "hdc",
                "device_id": device_id,
                "base_url": args.base_url,
                "model": args.model,
                "mode": mode,
                "seed": args.seed or 0,
                "run_seed": run_seed,
                "max_steps": args.max_steps,
                "delay_s": delay_s,
                "task_index": idx,
                "task": task,
                "status": "RUNNING",
            }
            write_json(meta_path, meta)

            # Use RLock because callbacks may call helpers that also take this lock.
            events_lock = threading.RLock()

            def persist_event(evt: dict[str, Any]) -> None:
                with events_lock:
                    append_ndjson(events_path, evt)

            def persist_meta(patch: dict[str, Any]) -> None:
                with events_lock:
                    meta.update(patch)
                    meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
                    write_json(meta_path, meta)

            persist_event({"type": "run", "ts": now_ts(), "run_id": run_id})
            log(
                f"[run {run_no}/{total_runs}] start bundle={bundle} task_index={idx} run_id={run_id} run_dir={run_dir}"
            )
            log(f"[run {run_no}/{total_runs}] events_path={events_path} meta_path={meta_path} files_dir={files_dir}")

            # Decide whether to kill background apps
            should_kill = args.clear_before_task or (args.clear_between_apps and not args.shuffle_tasks and prev_bundle is not None and prev_bundle != bundle)
            if should_kill:
                kill_info = kill_all_running_apps(device_id)
                if kill_info.get("killed"):
                    log(f"[run {run_no}/{total_runs}] killed {len(kill_info['killed'])} apps: {kill_info['killed'][:5]}{'...' if len(kill_info['killed']) > 5 else ''}")
                persist_event({"type": "kill_apps", "ts": now_ts(), **kill_info})
            prev_bundle = bundle

            launch_info = launch_by_bundle(bundle=bundle, device_id=device_id, ability=ability, delay_s=delay_s)
            persist_event({"type": "launch", "ts": now_ts(), "bundle": bundle, "ability": ability, **launch_info})
            if not launch_info.get("ok"):
                log(f"[run {run_no}/{total_runs}] launch failed; skip")
                persist_event(
                    {
                        "type": "done",
                        "ts": now_ts(),
                        "status": "SKIP",
                        "message": f"Failed to launch bundle: {bundle}",
                        "steps": 0,
                        "meta": meta,
                    }
                )
                persist_meta({"status": "SKIP", "message": "launch_failed", "ended_at": datetime.now().isoformat(timespec="seconds")})
                summary_rows.append(
                    {
                        "bundle": bundle,
                        "task_index": idx,
                        "run_id": run_id,
                        "run_dir": str(run_dir),
                        "status": "SKIP",
                    }
                )
                continue

            persist_event({"type": "start", "ts": now_ts(), "meta": meta})

            action_handler = ActionHandler(
                device_id=device_id,
                confirmation_callback=lambda _msg: False,
                takeover_callback=lambda msg: persist_event({"type": "takeover", "ts": now_ts(), "message": msg}),
            )

            context: list[dict[str, Any]] = (
                [MessageBuilder.create_system_message(system_prompt)] if need_model else []
            )

            image_size_summary_path = run_dir / "image_size_summary.json"
            image_size_summary: dict[str, Any] = {
                "run_id": run_id,
                "created_at": meta.get("created_at"),
                "bundle_name": bundle,
                "ability": ability,
                "task_index": idx,
                "task": task,
                "device_type": "hdc",
                "device_id": device_id,
                "steps": [],
                "total_issues": 0,
                "total_excess_mb": 0.0,
            }
            write_json(image_size_summary_path, image_size_summary)

            image_size_all_issues_path = run_dir / "image_size_all_issues.json"
            image_size_all_issues: list[dict[str, Any]] = []
            write_json(image_size_all_issues_path, image_size_all_issues)

            seen_issue_keys = seen_issue_keys_by_bundle.setdefault(bundle, set())
            if seen_issue_keys:
                log(
                    f"[run {run_no}/{total_runs}] image_size dedup: app_seen={len(seen_issue_keys)} keys"
                )
            image_size_seen_path = files_dir / "image_size_seen.json"
            image_size_seen: dict[str, dict[str, Any]] = {}
            write_json(image_size_seen_path, [])

            def persist_image_size_summary_step(
                step_no: int,
                current_app_name: str,
                screenshot_name: str | None,
                analysis: dict[str, Any] | None,
                annotated_name: str | None,
            ) -> None:
                if not isinstance(analysis, dict):
                    return
                step_row = {
                    "index": step_no,
                    "current_app": current_app_name,
                    "screenshot_file": screenshot_name,
                    "annotated_screenshot_file": annotated_name,
                    "issues_count": analysis.get("issues_count"),
                    "total_excess_mb": analysis.get("total_excess_mb"),
                    "analysis_file": analysis.get("analysis_file"),
                    "issues_file": analysis.get("issues_file"),
                    "dump_file": analysis.get("dump_file"),
                }
                image_size_summary["steps"].append(step_row)
                try:
                    image_size_summary["total_issues"] = int(image_size_summary.get("total_issues") or 0) + int(
                        analysis.get("issues_count") or 0
                    )
                except Exception:
                    pass
                try:
                    image_size_summary["total_excess_mb"] = round(
                        float(image_size_summary.get("total_excess_mb") or 0.0)
                        + float(analysis.get("total_excess_mb") or 0.0),
                        3,
                    )
                except Exception:
                    pass
                write_json(image_size_summary_path, image_size_summary)

                try:
                    issues_file = analysis.get("issues_file")
                    if (
                        isinstance(issues_file, str)
                        and issues_file
                        and isinstance(analysis.get("issues_count"), int)
                        and int(analysis.get("issues_count") or 0) > 0
                    ):
                        issues_path = files_dir / issues_file
                        if issues_path.exists():
                            issues = json.loads(issues_path.read_text(encoding="utf-8"))
                            if isinstance(issues, list):
                                for it in issues:
                                    if not isinstance(it, dict):
                                        continue
                                    try:
                                        pixel_map_id = it.get("pixel_map_id")
                                        frame_rect_str = it.get("frame_rect_str")
                                        if isinstance(pixel_map_id, str) and pixel_map_id.strip():
                                            k = pixel_map_id.strip()
                                            if k not in image_size_seen:
                                                image_size_seen[k] = {
                                                    "pixel_map_id": k,
                                                    "first_seen_step": step_no,
                                                }
                                    except Exception:
                                        pass
                                    image_size_all_issues.append(
                                        {
                                            "step_index": step_no,
                                            "current_app": current_app_name,
                                            "screenshot_file": screenshot_name,
                                            "annotated_screenshot_file": annotated_name,
                                            **it,
                                        }
                                    )
                                write_json(image_size_all_issues_path, image_size_all_issues)
                                write_json(image_size_seen_path, list(image_size_seen.values()))
                except Exception:
                    pass

            log(
                f"[run {run_no}/{total_runs}] image_size_summary={image_size_summary_path} all_issues={image_size_all_issues_path} seen={image_size_seen_path}"
            )

            def _detect_share_screenshot_popup(*, timeout_s: int, screen_width: int, screen_height: int) -> dict[str, Any]:
                """
                Detect Taobao "share screenshot" overlay via lightweight `uitest dumpLayout`.

                Hidumper can be slow and sometimes blocks input after screencap. The layout JSON is
                typically much lighter and stable for this particular popup (marker: shareGenImageRoot).
                """
                if getattr(args, "no_guard_share_popup", False):
                    return {"present": False, "hits": [], "method": "layout", "error": None}
                if bundle not in _SHARE_POPUP_GUARD_BUNDLES:
                    return {"present": False, "hits": [], "method": "layout", "error": None}

                import tempfile

                timings: dict[str, float] = {}
                t_all = time.perf_counter()

                def _parse_bounds(bounds: Any) -> tuple[int, int, int, int] | None:
                    try:
                        s = str(bounds or "").strip()
                        if not s.startswith("["):
                            return None
                        parts = s.replace("][", ",").replace("[", "").replace("]", "").split(",")
                        nums = [int(float(x)) for x in parts]
                        if len(nums) != 4:
                            return None
                        l, t, r, b = nums
                        return (l, t, r, b)
                    except Exception:
                        return None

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

                remote = f"/data/local/tmp/autoglm_share_guard_{run_id}_{step_index}_{time.time_ns()}.json"
                cmd = hdc_cmd(device_id, "shell", "uitest", "dumpLayout", "-i", "-p", remote)
                t0 = time.perf_counter()
                r = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=max(1, int(timeout_s)),
                    encoding="utf-8",
                    errors="ignore",
                )
                timings["dumpLayout_s"] = round(time.perf_counter() - t0, 3)
                if r.returncode != 0:
                    msg = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()[-400:]
                    timings["total_s"] = round(time.perf_counter() - t_all, 3)
                    return {
                        "present": False,
                        "hits": [],
                        "method": "layout",
                        "error": f"dumpLayout_failed:{msg}",
                        "timings_s": timings,
                    }

                local = Path(tempfile.gettempdir()) / f"autoglm_share_guard_{run_id}_{step_index}_{time.time_ns()}.json"
                t1 = time.perf_counter()
                rr = subprocess.run(
                    hdc_cmd(device_id, "file", "recv", remote, str(local)),
                    capture_output=True,
                    text=True,
                    timeout=max(10, int(timeout_s)),
                    encoding="utf-8",
                    errors="ignore",
                )
                timings["file_recv_s"] = round(time.perf_counter() - t1, 3)
                t2 = time.perf_counter()
                try:
                    subprocess.run(
                        hdc_cmd(device_id, "shell", "rm", remote),
                        capture_output=True,
                        text=True,
                        timeout=3,
                        encoding="utf-8",
                        errors="ignore",
                    )
                except Exception:
                    pass
                timings["rm_s"] = round(time.perf_counter() - t2, 3)
                if rr.returncode != 0 or not local.exists():
                    msg = ((rr.stdout or "") + "\n" + (rr.stderr or "")).strip()[-400:]
                    timings["total_s"] = round(time.perf_counter() - t_all, 3)
                    return {
                        "present": False,
                        "hits": [],
                        "method": "layout",
                        "error": f"layout_pull_failed:{msg}",
                        "timings_s": timings,
                    }

                try:
                    try:
                        timings["local_bytes"] = float(local.stat().st_size)
                    except Exception:
                        pass
                    text = local.read_text(encoding="utf-8", errors="replace")
                finally:
                    try:
                        local.unlink(missing_ok=True)
                    except Exception:
                        pass

                try:
                    t3 = time.perf_counter()
                    data = json.loads(text)
                    timings["json_parse_s"] = round(time.perf_counter() - t3, 3)
                except Exception as e:
                    timings["total_s"] = round(time.perf_counter() - t_all, 3)
                    return {
                        "present": False,
                        "hits": [],
                        "method": "layout",
                        "error": f"layout_json_parse_error:{type(e).__name__}:{e}",
                        "timings_s": timings,
                    }

                t_detect = time.perf_counter()
                share_root_seen = False
                share_root_bounds: tuple[int, int, int, int] | None = None
                for a in _iter_layout_attrs(data):
                    idv = str(a.get("id") or "")
                    key = str(a.get("key") or "")
                    if idv == "shareGenImageRoot" or key == "shareGenImageRoot":
                        share_root_seen = True
                        share_root_bounds = _parse_bounds(a.get("bounds"))
                        break

                if not share_root_seen:
                    timings["detect_s"] = round(time.perf_counter() - t_detect, 3)
                    timings["total_s"] = round(time.perf_counter() - t_all, 3)
                    return {
                        "present": False,
                        "hits": [],
                        "method": "layout",
                        "error": None,
                        "timings_s": timings,
                    }

                sheet_top = share_root_bounds[3] if share_root_bounds else int(screen_height * 0.75)
                sheet_top = int(max(0, min(int(screen_height), int(sheet_top))))

                hits: list[str] = []
                if share_root_seen:
                    hits.append("id:shareGenImageRoot")
                hits.append(f"sheet_top:{sheet_top}")

                timings["detect_s"] = round(time.perf_counter() - t_detect, 3)
                timings["total_s"] = round(time.perf_counter() - t_all, 3)
                return {
                    "present": bool(share_root_seen),
                    "hits": hits,
                    "method": "layout",
                    "sheet_top": sheet_top,
                    "error": None,
                    "timings_s": timings,
                }

            def _dismiss_share_screenshot_popup(
                *, screen_width: int, screen_height: int, phase: str
            ) -> bool:
                """Best-effort dismiss "share screenshot" overlays without consuming a step."""
                if getattr(args, "no_guard_share_popup", False):
                    return False
                if bundle not in _SHARE_POPUP_GUARD_BUNDLES:
                    return False

                # Small attempt budget: this runs inside the step loop.
                max_attempts = 3
                used = False
                timeout_s = min(8, max(2, int(getattr(args, "recover_check_timeout_s", 10) or 10)))
                # Give Taobao time to close the sheet after Back.
                wait_s = max(0.25, float(delay_s))

                for attempt in range(1, max_attempts + 1):
                    det = _detect_share_screenshot_popup(
                        timeout_s=timeout_s,
                        screen_width=int(screen_width),
                        screen_height=int(screen_height),
                    )
                    if not det.get("present"):
                        if used and getattr(args, "debug_focus_drift", False):
                            log(
                                f"[run {run_no}/{total_runs} step {step_index}] share popup cleared phase={phase} attempt={attempt}"
                            )
                        return used

                    used = True
                    persist_event(
                        {
                            "type": "guard_share_popup_detected",
                            "ts": now_ts(),
                            "phase": phase,
                            "step_index": step_index,
                            "target_bundle": bundle,
                            "hits": det.get("hits") or [],
                            "method": det.get("method") or "layout",
                            "detect_timings_s": det.get("timings_s"),
                            "attempt": attempt,
                        }
                    )
                    log(
                        f"[run {run_no}/{total_runs} step {step_index}] share popup detected hits={det.get('hits') or []} "
                        f"phase={phase} attempt={attempt}/{max_attempts} (guard action does NOT consume a step)"
                    )

                    back_cmd_s: float | None = None

                    try:
                        from phone_agent.hdc.device import back as hdc_back

                        t0 = time.perf_counter()
                        hdc_back(device_id=device_id, delay=0.0)
                        back_cmd_s = round(time.perf_counter() - t0, 3)
                    except Exception:
                        back_cmd_s = None

                    time.sleep(wait_s)
                    det_after_back = _detect_share_screenshot_popup(
                        timeout_s=timeout_s,
                        screen_width=int(screen_width),
                        screen_height=int(screen_height),
                    )
                    after_present = bool(det_after_back.get("present"))
                    persist_event(
                        {
                            "type": "guard_share_popup_dismiss",
                            "ts": now_ts(),
                            "phase": phase,
                            "step_index": step_index,
                            "target_bundle": bundle,
                            "attempt": attempt,
                            "action_used": "back",
                            "back_cmd_s": back_cmd_s,
                            "wait_s": round(wait_s, 3),
                            "before_detect_timings_s": det.get("timings_s"),
                            "after_back_present": after_present,
                            "after_back_detect_timings_s": det_after_back.get("timings_s"),
                            "cleared_by": ("back" if not after_present else None),
                        }
                    )
                    if (not after_present) and (back_cmd_s is not None):
                        return used

                det = _detect_share_screenshot_popup(
                    timeout_s=timeout_s,
                    screen_width=int(screen_width),
                    screen_height=int(screen_height),
                )
                ok = not bool(det.get("present"))
                persist_event(
                    {
                        "type": "guard_share_popup_result",
                        "ts": now_ts(),
                        "phase": phase,
                        "step_index": step_index,
                        "target_bundle": bundle,
                        "ok": ok,
                        "hits": det.get("hits") or [],
                        "method": det.get("method") or "layout",
                        "error": det.get("error"),
                        "detect_timings_s": det.get("timings_s"),
                        "attempts": max_attempts,
                    }
                )
                if not ok:
                    log(
                        f"[run {run_no}/{total_runs} step {step_index}] share popup still present after attempts={max_attempts} "
                        f"phase={phase}; continuing"
                    )
                return used

            def _ensure_in_target_bundle_or_recover() -> bool:
                if mode not in ("monkey", "explore", "task"):
                    return True

                back_n = max(0, int(getattr(args, "recover_back_n", 3) or 0))
                max_attempts = max(1, int(getattr(args, "recover_max_attempts", 3) or 1))
                timeout_s = max(1, int(getattr(args, "recover_check_timeout_s", 10) or 1))

                for attempt in range(1, max_attempts + 1):
                    fg_bundle, fg_ability, fg_module = get_foreground_mission(
                        device_id=device_id, timeout_s=max(3, timeout_s)
                    )
                    focus_bundle = get_focus_bundle_name(device_id=device_id, timeout_s=timeout_s)
                    observed = focus_bundle or fg_bundle

                    if getattr(args, "debug_focus_drift", False):
                        log(
                            f"[run {run_no}/{total_runs}] pre_step_focus_check step_next={step_index + 1} "
                            f"target={bundle} fg={fg_bundle or ''}"
                            f"{('/' + fg_ability) if fg_ability else ''}"
                            f"{('/' + fg_module) if fg_module else ''}"
                            f" focus={focus_bundle or ''}"
                        )

                    if observed == bundle:
                        return True

                    if attempt == 1:
                        recover_stats["drift_events"] = int(recover_stats.get("drift_events") or 0) + 1

                    persist_event(
                        {
                            "type": "recover_focus",
                            "ts": now_ts(),
                            "step_index": step_index,
                            "step_next": step_index + 1,
                            "attempt": attempt,
                            "target_bundle": bundle,
                            "observed_bundle": observed,
                            "foreground_bundle": fg_bundle,
                            "foreground_ability": fg_ability,
                            "foreground_module": fg_module,
                            "focus_bundle": focus_bundle,
                            "back_n": back_n,
                        }
                    )
                    recover_stats["recover_attempts"] = int(recover_stats.get("recover_attempts") or 0) + 1
                    recover_stats["recover_back_presses"] = int(recover_stats.get("recover_back_presses") or 0) + int(back_n)
                    log(
                        f"[run {run_no}/{total_runs}] focus drift observed={observed or 'UNKNOWN'} target={bundle} "
                        f"attempt={attempt}/{max_attempts}; recover via Backx{back_n} then relaunch "
                        f"(recovery does NOT consume a step; screenshot/image-size skipped during recovery)"
                    )

                    try:
                        from phone_agent.hdc.device import back as hdc_back

                        for _ in range(back_n):
                            try:
                                hdc_back(device_id)
                            except Exception:
                                pass
                    except Exception:
                        pass

                    relaunch_delay_s = max(1.0, float(delay_s))
                    launch_info = launch_by_bundle(
                        bundle=bundle,
                        device_id=device_id,
                        ability=ability,
                        delay_s=relaunch_delay_s,
                    )
                    persist_event(
                        {
                            "type": "recover_launch",
                            "ts": now_ts(),
                            "step_index": step_index,
                            "step_next": step_index + 1,
                            "attempt": attempt,
                            "bundle": bundle,
                            "ability": ability,
                            **launch_info,
                        }
                    )
                    if launch_info.get("ok"):
                        recover_stats["recover_success"] = int(recover_stats.get("recover_success") or 0) + 1
                        recover_stats["drift_records"].append(
                            {
                                "step_next": step_index + 1,
                                "attempt": attempt,
                                "observed_bundle": observed,
                                "foreground_bundle": fg_bundle,
                                "focus_bundle": focus_bundle,
                                "back_n": back_n,
                                "launch_ok": True,
                            }
                        )
                        log(
                            f"[run {run_no}/{total_runs}] recovery OK step_next={step_index + 1} "
                            f"attempt={attempt} back_n={back_n} step_index_still={step_index}"
                        )
                        return True

                    log(
                        f"[run {run_no}/{total_runs}] recovery launch failed step_next={step_index + 1} "
                        f"attempt={attempt}/{max_attempts}"
                    )

                recover_stats["recover_fail"] = int(recover_stats.get("recover_fail") or 0) + 1
                recover_stats["drift_records"].append(
                    {
                        "step_next": step_index + 1,
                        "attempt": max_attempts,
                        "observed_bundle": observed,
                        "foreground_bundle": fg_bundle,
                        "focus_bundle": focus_bundle,
                        "back_n": back_n,
                        "launch_ok": False,
                    }
                )
                return False

            def build_user_message(is_first: bool, user_task: str | None = None) -> tuple[dict[str, Any], Any]:
                screenshot = device_factory.get_screenshot(device_id)
                # Avoid per-step hidumper call in get_current_app (can be slow/blocking).
                # Use the run's target bundle as a stable hint for the model.
                current_app = bundle

                if getattr(screenshot, "is_sensitive", False):
                    return (
                        MessageBuilder.create_user_message(text="SENSITIVE_SCREEN", image_base64=screenshot.base64_data),
                        {"screenshot": screenshot, "current_app": current_app},
                    )

                screen_info = MessageBuilder.build_screen_info(current_app)
                if is_first:
                    text_content = f"{user_task}\n\n{screen_info}"
                else:
                    text_content = f"** Screen Info **\n\n{screen_info}"

                return (
                    MessageBuilder.create_user_message(text=text_content, image_base64=screenshot.base64_data),
                    {"screenshot": screenshot, "current_app": current_app},
                )

            finished = False
            final_message = ""
            step_index = 0
            image_size_future = None

            while step_index < args.max_steps:
                if not _ensure_in_target_bundle_or_recover():
                    msg = f"[recover] failed to return to target bundle: {bundle}"
                    log(f"[run {run_no}/{total_runs}] {msg}")
                    persist_event(
                        {
                            "type": "recover_fail",
                            "ts": now_ts(),
                            "target_bundle": bundle,
                            "steps": step_index,
                            "finished": True,
                            "message": msg,
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                    break

                step_index += 1
                is_first = step_index == 1
                step_wall_t0 = time.time()
                log(f"[run {run_no}/{total_runs} step {step_index}] start capture screenshot")
                user_msg, obs = build_user_message(is_first=is_first, user_task=task if is_first else None)
                screenshot = obs["screenshot"]
                current_app = obs["current_app"]
                log(f"[run {run_no}/{total_runs} step {step_index}] got screenshot in {time.time() - step_wall_t0:.3f}s")

                screenshot_file = f"step-{step_index:04d}.png"
                screenshot_path: Path | None = files_dir / screenshot_file
                try:
                    decode_base64_to_file(screenshot.base64_data, screenshot_path)
                except Exception:
                    screenshot_file = ""
                    screenshot_path = None

                if getattr(screenshot, "is_sensitive", False):
                    msg = "[sensitive] 触发敏感屏幕保护，需人工接管。"
                    log(f"[run {run_no}/{total_runs} step {step_index}] NEEDS_MANUAL reason=sensitive_screen app={current_app}")
                    persist_event(
                        {
                            "type": "step",
                            "ts": now_ts(),
                            "index": step_index,
                            "status": "NEEDS_MANUAL",
                            "reason": "sensitive_screen",
                            "current_app": current_app,
                            "screenshot_file": screenshot_file or None,
                            "action": {"_metadata": "finish", "message": msg},
                            "thinking": "",
                            "message": msg,
                            "finished": True,
                            "duration_s": 0.0,
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta({"status": "NEEDS_MANUAL", "message": msg, "manual_required": True, "steps": step_index})
                    break

                # Guard: some apps (e.g. Taobao) may show a "share screenshot" overlay after a screencap,
                # which can block subsequent taps. Dismiss it before doing any hidumper/image-size analysis or actions.
                share_guard_used = False
                try:
                    share_guard_used = _dismiss_share_screenshot_popup(
                        screen_width=int(screenshot.width),
                        screen_height=int(screenshot.height),
                        phase="post_screenshot",
                    )
                except Exception:
                    share_guard_used = False

                if share_guard_used and not _ensure_in_target_bundle_or_recover():
                    msg = f"[guard_share_popup] failed to return to target bundle after dismissing popup: {bundle}"
                    log(f"[run {run_no}/{total_runs}] {msg}")
                    persist_event(
                        {
                            "type": "recover_fail",
                            "ts": now_ts(),
                            "target_bundle": bundle,
                            "steps": step_index,
                            "finished": True,
                            "message": msg,
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                    break

                if need_model:
                    context.append(user_msg)

                started = time.time()

                step_prefix = f"step-{step_index:04d}"
                predicted_image_size_file = f"{step_prefix}.image_size.json"
                predicted_issues_file = f"{step_prefix}.image_issues.json"
                predicted_dump_file = f"{step_prefix}.hidumper.txt"
                predicted_annotated_file = f"{step_prefix}.annotated.png"

                image_size_future = None
                image_size_env = os.getenv("PHONE_AGENT_IMAGE_SIZE_ANALYZE", "").strip().lower()
                image_size_default = image_size_env in ("", "1", "true", "yes", "on")
                image_size_enabled = (
                    False
                    if args.no_image_size_analyze
                    else True
                    if args.image_size_analyze
                    else image_size_default
                )
                if image_size_enabled:
                    image_size_started = time.time()
                    remote_dump_dir = f"/data/local/tmp/autoglm_hidumper/{run_id}"
                    image_size_future = image_executor.submit(
                        analyze_image_size_misuse_and_write_files,
                        device_id=device_id,
                        screenshot_path=screenshot_path,
                        screenshot_base64=None if screenshot_path else screenshot.base64_data,
                        analysis_path=files_dir / predicted_image_size_file,
                        issues_path=files_dir / predicted_issues_file,
                        dump_path=files_dir / predicted_dump_file,
                        marked_screenshot_path=files_dir / predicted_annotated_file,
                        excess_mb_threshold=float(args.image_size_excess_mb),
                        max_issues=int(args.image_size_max_issues),
                        hidumper_timeout_s=int(args.image_size_hidumper_timeout_s),
                        seen_issue_keys=seen_issue_keys,
                        remote_dump_dir=remote_dump_dir,
                        remote_name_prefix=step_prefix,
                    )

                    def _on_image_done(
                        fut,
                        *,
                        step_no: int = step_index,
                        app_name: str = current_app,
                        screenshot_name: str | None = (screenshot_file or None),
                        start_t: float = image_size_started,
                        image_size_file: str = predicted_image_size_file,
                        issues_file: str = predicted_issues_file,
                        dump_file: str = predicted_dump_file,
                        annotated_file: str = predicted_annotated_file,
                    ) -> None:
                        try:
                            res = fut.result()
                        except Exception as e:
                            res = {"ok": False, "error": f"image_size_future:{type(e).__name__}:{e}"}
                        if not isinstance(res, dict):
                            return

                        annotated_name = res.get("marked_screenshot_file")
                        if not isinstance(annotated_name, str) or not annotated_name:
                            annotated_name = None

                        duration_s = round(time.time() - start_t, 3)
                        with events_lock:
                            persist_image_size_summary_step(
                                step_no,
                                app_name,
                                screenshot_name,
                                res,
                                annotated_name,
                            )
                            persist_event(
                                {
                                    "type": "image_size",
                                    "ts": now_ts(),
                                    "index": step_no,
                                    "current_app": app_name,
                                    "image_size_analysis": res,
                                    "image_size_file": image_size_file,
                                    "image_issues_file": issues_file,
                                    "annotated_screenshot_file": annotated_name,
                                    "hidumper_file": dump_file,
                                    "image_size_seen_file": "image_size_seen.json",
                                    "image_size_duration_s": duration_s,
                                }
                            )
                        try:
                            log(
                                f"[run {run_no}/{total_runs} step {step_no}] image_size ok={bool(res.get('ok'))} "
                                f"issues={int(res.get('issues_count') or 0)} "
                                f"excess_mb={float(res.get('total_excess_mb') or 0.0):.3f} "
                                f"skipped_dup={int(res.get('skipped_duplicate_issues') or 0)} "
                                f"t={duration_s:.3f}s "
                                f"err={shorten_text(str(res.get('error') or ''), 80)} "
                                f"timings={res.get('timings_s') if isinstance(res.get('timings_s'), dict) else None}"
                            )
                        except Exception:
                            pass

                    image_size_future.add_done_callback(_on_image_done)
                    log(f"[run {run_no}/{total_runs} step {step_index}] image_size submitted")

                raw = ""
                thinking = ""
                action: dict[str, Any] | None = None

                if need_model:
                    try:
                        if model_executor is None:
                            raise RuntimeError("model_executor_not_configured")
                        model_future = model_executor.submit(request_model, context)
                        log(
                            f"[run {run_no}/{total_runs} step {step_index}] model submitted (timeout={model_timeout_s:.0f}s)"
                        )
                        deadline = time.time() + float(model_timeout_s)
                        while True:
                            remaining = deadline - time.time()
                            if remaining <= 0:
                                raise FuturesTimeoutError()
                            try:
                                raw = model_future.result(timeout=min(5.0, remaining))
                                break
                            except FuturesTimeoutError:
                                waited = float(model_timeout_s) - max(0.0, remaining)
                                log(
                                    f"[run {run_no}/{total_runs} step {step_index}] waiting model... {waited:.0f}s/{model_timeout_s:.0f}s"
                                )
                    except FuturesTimeoutError:
                        try:
                            model_future.cancel()
                        except Exception:
                            pass
                        msg = f"Model error: timeout after {model_timeout_s:.0f}s"
                        log(f"[run {run_no}/{total_runs} step {step_index}] FAIL {msg}")
                        persist_event(
                            {
                                "type": "step",
                                "ts": now_ts(),
                                "index": step_index,
                                "status": "FAIL",
                                "current_app": current_app,
                                "screenshot_file": screenshot_file or None,
                                "action": None,
                                "thinking": "",
                                "message": msg,
                                "image_size_file": predicted_image_size_file,
                                "image_issues_file": predicted_issues_file,
                                "annotated_screenshot_file": None,
                                "hidumper_file": predicted_dump_file,
                                "image_size_pending": bool(image_size_future),
                                "duration_s": round(time.time() - started, 3),
                                "finished": True,
                            }
                        )
                        finished = True
                        final_message = msg
                        persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                        break
                    except Exception as e:
                        msg = f"Model error: {e}"
                        log(f"[run {run_no}/{total_runs} step {step_index}] FAIL {msg}")
                        persist_event(
                            {
                                "type": "step",
                                "ts": now_ts(),
                                "index": step_index,
                                "status": "FAIL",
                                "current_app": current_app,
                                "screenshot_file": screenshot_file or None,
                                "action": None,
                                "thinking": "",
                                "message": msg,
                                "image_size_file": predicted_image_size_file,
                                "image_issues_file": predicted_issues_file,
                                "annotated_screenshot_file": None,
                                "hidumper_file": predicted_dump_file,
                                "image_size_pending": bool(image_size_future),
                                "duration_s": round(time.time() - started, 3),
                                "finished": True,
                            }
                        )
                        finished = True
                        final_message = msg
                        persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                        break

                    try:
                        thinking, action = parse_action_silent(raw)
                    except Exception:
                        thinking, action = "", finish_action(message=raw)
                    log(
                        f"[run {run_no}/{total_runs} step {step_index}] model done action={action.get('action') or action.get('_metadata')}"
                    )
                    if mode == "explore" and action.get("_metadata") == "finish":
                        # Explore is intended to run up to max_steps; don't allow the model to terminate early.
                        finish_msg = str(action.get("message") or "")
                        persist_event(
                            {
                                "type": "explore_finish_overridden",
                                "ts": now_ts(),
                                "index": step_index,
                                "target_bundle": bundle,
                                "original_message": finish_msg,
                            }
                        )
                        log(
                            f"[run {run_no}/{total_runs} step {step_index}] explore finish overridden -> Back "
                            f"msg={shorten_text(finish_msg, 80)}"
                        )
                        action = {"_metadata": "do", "action": "Back"}

                image_size_result_for_step: dict[str, Any] | None = None
                # Mode B: wait for image-size analysis before executing the action
                # (so hidumper dump corresponds to the pre-action UI).
                if image_size_future:
                    wait_t0 = time.time()
                    if not image_size_future.done():
                        log(f"[run {run_no}/{total_runs} step {step_index}] waiting image_size...")
                    deadline = time.time() + max(5.0, float(args.image_size_hidumper_timeout_s) + 15.0)
                    while True:
                        remaining = deadline - time.time()
                        if remaining <= 0:
                            log(f"[run {run_no}/{total_runs} step {step_index}] image_size wait timeout")
                            break
                        try:
                            image_size_future.result(timeout=min(5.0, remaining))
                            break
                        except FuturesTimeoutError:
                            waited = time.time() - wait_t0
                            log(f"[run {run_no}/{total_runs} step {step_index}] waiting image_size... {waited:.0f}s")
                        except Exception as e:
                            log(
                                f"[run {run_no}/{total_runs} step {step_index}] image_size wait error: {type(e).__name__}: {e}"
                            )
                            break
                    log(f"[run {run_no}/{total_runs} step {step_index}] image_size wait done in {time.time() - wait_t0:.3f}s")
                    try:
                        v = image_size_future.result(timeout=0)
                        if isinstance(v, dict):
                            image_size_result_for_step = v
                    except Exception:
                        pass

                if mode == "monkey":
                    dump_text: str | None = None
                    dump_path = files_dir / predicted_dump_file
                    try:
                        if dump_path.exists():
                            dump_text = dump_path.read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        dump_text = None

                    if not dump_text:
                        try:
                            from phone_agent.hdc.hidumper import dump_focused_window_tree

                            d = dump_focused_window_tree(
                                device_id=device_id,
                                timeout_s=min(30, int(args.image_size_hidumper_timeout_s)),
                            )
                            dump_text = d.content if d else None
                        except Exception:
                            dump_text = None

                    if dump_text:
                        try:
                            if not dump_path.exists():
                                dump_path.write_text(dump_text, encoding="utf-8")
                        except Exception:
                            pass

                    candidates: list[Any] = []
                    try:
                        from phone_agent.hdc.layout import filter_actionable_elements, parse_hidumper_layout

                        layout_elements = parse_hidumper_layout(dump_text or "")
                        candidates = filter_actionable_elements(
                            layout_elements,
                            screen_width=int(screenshot.width),
                            screen_height=int(screenshot.height),
                            min_size_px=monkey_cfg.min_size_px,
                            max_cover_ratio=monkey_cfg.max_cover_ratio,
                        )
                        (files_dir / f"{step_prefix}.layout.json").write_text(
                            json.dumps(
                                [
                                    {"idx": el.idx, "name": el.name, "depth": el.depth, "bounds": el.bounds}
                                    for el in candidates[:500]
                                ],
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                    except Exception:
                        pass

                    thinking, action = pick_monkey_action(
                        rng=rng,
                        elements=candidates,
                        screen_width=int(screenshot.width),
                        screen_height=int(screenshot.height),
                        cfg=monkey_cfg,
                        recent_bounds=recent_bounds,
                    )
                    raw = ""

                if action is None:
                    action = finish_action(message="No action generated")

                if action.get("_metadata") == "do" and action.get("action") in ("Take_over", "Interact"):
                    msg = action.get("message") or "User intervention required"
                    log(f"[run {run_no}/{total_runs} step {step_index}] NEEDS_MANUAL {msg}")
                    persist_event(
                        {
                            "type": "step",
                            "ts": now_ts(),
                            "index": step_index,
                            "status": "NEEDS_MANUAL",
                            "current_app": current_app,
                            "screenshot_file": screenshot_file or None,
                            "action": action,
                            "thinking": thinking,
                            "raw": raw,
                            "message": msg,
                            "image_size_file": predicted_image_size_file,
                            "image_issues_file": predicted_issues_file,
                            "annotated_screenshot_file": (
                                image_size_result_for_step.get("marked_screenshot_file")
                                if isinstance(image_size_result_for_step, dict)
                                else None
                            ),
                            "hidumper_file": predicted_dump_file,
                            "image_size_pending": bool(image_size_future and not image_size_future.done()),
                            "finished": True,
                            "duration_s": round(time.time() - started, 3),
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta(
                        {
                            "status": "NEEDS_MANUAL",
                            "message": msg,
                            "manual_required": True,
                            "steps": step_index,
                        }
                    )
                    break

                if need_model and context:
                    context[-1] = MessageBuilder.remove_images_from_message(context[-1])

                # Guard again right before executing the action: some apps (e.g. Taobao) may show a
                # "share screenshot" overlay with a small delay after screencap, which can block taps.
                pre_action_share_guard_used = False
                try:
                    pre_action_share_guard_used = _dismiss_share_screenshot_popup(
                        screen_width=int(screenshot.width),
                        screen_height=int(screenshot.height),
                        phase="pre_action",
                    )
                except Exception:
                    pre_action_share_guard_used = False

                if pre_action_share_guard_used and not _ensure_in_target_bundle_or_recover():
                    msg = f"[guard_share_popup] failed to return to target bundle after dismissing popup: {bundle}"
                    log(f"[run {run_no}/{total_runs}] {msg}")
                    persist_event(
                        {
                            "type": "recover_fail",
                            "ts": now_ts(),
                            "target_bundle": bundle,
                            "steps": step_index,
                            "finished": True,
                            "message": msg,
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                    break

                # Guard: do not allow cross-app Launch in batch app tests.
                if action.get("_metadata") == "do" and action.get("action") == "Launch":
                    requested_app = str(action.get("app") or "").strip()
                    if requested_app:
                        try:
                            from phone_agent.config.apps_harmonyos import APP_PACKAGES, BUNDLE_TO_APP_NAME_CN  # type: ignore
                        except Exception:
                            APP_PACKAGES, BUNDLE_TO_APP_NAME_CN = {}, {}
                        allowed = (
                            requested_app == bundle
                            or requested_app == (BUNDLE_TO_APP_NAME_CN.get(bundle) or "")
                            or APP_PACKAGES.get(requested_app) == bundle
                        )
                        if not allowed:
                            persist_event(
                                {
                                    "type": "blocked_launch",
                                    "ts": now_ts(),
                                    "index": step_index,
                                    "target_bundle": bundle,
                                    "requested_app": requested_app,
                                    "override_action": "Wait",
                                }
                            )
                            log(
                                f"[run {run_no}/{total_runs} step {step_index}] blocked Launch(app={requested_app})"
                                f" target={bundle} -> Wait"
                            )
                            action = {"_metadata": "do", "action": "Wait"}

                log(f"[run {run_no}/{total_runs} step {step_index}] execute action={action.get('action')}")
                result = action_handler.execute(action, screenshot.width, screenshot.height)
                log(
                    f"[run {run_no}/{total_runs} step {step_index}] action result success={bool(result.success)} finish={bool(result.should_finish)}"
                )

                if mode in ("monkey", "explore", "task") and getattr(args, "debug_focus_drift", False):
                    try:
                        fg_bundle, fg_ability, fg_module = get_foreground_mission(device_id=device_id, timeout_s=8)
                        focus_bundle = get_focus_bundle_name(device_id=device_id, timeout_s=8)
                        log(
                            f"[run {run_no}/{total_runs} step {step_index}] post_action_focus_check "
                            f"target={bundle} fg={fg_bundle or ''}"
                            f"{('/' + fg_ability) if fg_ability else ''}"
                            f"{('/' + fg_module) if fg_module else ''}"
                            f" focus={focus_bundle or ''} action={action.get('action')}"
                        )
                    except Exception:
                        pass

                if need_model:
                    context.append(
                        MessageBuilder.create_assistant_message(
                            f"<think></think><answer>{raw}</answer>"
                        )
                    )

                finished = action.get("_metadata") == "finish" or result.should_finish
                msg = result.message or action.get("message") or ""

                persist_event(
                    {
                        "type": "step",
                        "ts": now_ts(),
                        "index": step_index,
                        "status": "PASS" if result.success else "FAIL",
                        "current_app": current_app,
                        "screenshot_file": screenshot_file or None,
                        "action": action,
                        "thinking": thinking,
                        "raw": raw,
                        "message": msg,
                        "image_size_file": predicted_image_size_file,
                        "image_issues_file": predicted_issues_file,
                        "annotated_screenshot_file": (
                            image_size_result_for_step.get("marked_screenshot_file")
                            if isinstance(image_size_result_for_step, dict)
                            else None
                        ),
                        "hidumper_file": predicted_dump_file,
                        "image_size_pending": bool(image_size_future and not image_size_future.done()),
                        "finished": finished,
                        "duration_s": round(time.time() - started, 3),
                    }
                )
                log(
                    f"[run {run_no}/{total_runs} step {step_index}] "
                    f"{'PASS' if result.success else 'FAIL'} finished={bool(finished)} app={current_app} "
                    f"t={round(time.time() - started, 3):.3f}s image_size_pending={bool(image_size_future and not image_size_future.done())} "
                    f"msg={shorten_text(msg, 120)}"
                )

                persist_meta(
                    {
                        "status": "RUNNING",
                        "steps": step_index,
                        "last_step_status": "PASS" if result.success else "FAIL",
                        "last_step_message": msg,
                    }
                )

                if finished:
                    final_message = msg or "Task completed"
                    break
                if delay_s > 0:
                    time.sleep(delay_s)

            if not finished:
                final_message = "Max steps reached"

            done_status = "PASS"
            if meta.get("status") in ("FAIL", "NEEDS_MANUAL"):
                done_status = str(meta.get("status"))
            elif final_message.startswith("Model error:"):
                done_status = "FAIL"

            persist_event(
                {
                    "type": "done",
                    "ts": now_ts(),
                    "status": done_status,
                    "message": final_message,
                    "steps": step_index,
                    "meta": meta,
                }
            )
            persist_meta(
                {
                    "status": meta.get("status", "DONE") if meta.get("status") == "NEEDS_MANUAL" else done_status,
                    "message": final_message,
                    "ended_at": datetime.now().isoformat(timespec="seconds"),
                    "steps": step_index,
                    "recover_stats": recover_stats,
                }
            )
            summary_rows.append(
                {
                    "bundle": bundle,
                    "task_index": idx,
                    "run_id": run_id,
                    "run_dir": str(run_dir),
                    "status": done_status,
                }
            )
            try:
                total_issues = int(image_size_summary.get("total_issues") or 0)
                total_excess_mb = float(image_size_summary.get("total_excess_mb") or 0.0)
                pending_image = bool(image_size_future and not image_size_future.done())
                log(
                    f"[run {run_no}/{total_runs}] done status={done_status} steps={step_index} "
                    f"image_total_issues={total_issues} image_total_excess_mb={total_excess_mb:.3f} "
                    f"image_pending={pending_image} run_dir={run_dir}"
                )
            except Exception:
                log(f"[run {run_no}/{total_runs}] done status={done_status} steps={step_index} run_dir={run_dir}")

    def _normalize_space(s: str) -> str:
        return " ".join((s or "").split()).strip()

    def _parse_rendered_metrics(s: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for key, pat in (
            ("width", r"Width:\s*(\d+)"),
            ("height", r"Height:\s*(\d+)"),
            ("row_stride", r"Row\s*Stride:\s*(\d+)"),
            ("row_bytes", r"Row\s*Bytes:\s*(\d+)"),
            ("byte_count", r"Byte\s*Count:\s*(\d+)"),
        ):
            m = re.search(pat, s or "")
            if not m:
                continue
            try:
                out[key] = int(m.group(1))
            except Exception:
                pass
        return out

    def _issue_key(issue: dict[str, Any]) -> str:
        pm = issue.get("pixel_map_id")
        if isinstance(pm, str) and pm.strip():
            return f"pm:{pm.strip()}"

        fr = issue.get("frame_rect_str")
        ri = issue.get("rendered_image_info_str")
        if isinstance(fr, str) and isinstance(ri, str):
            metrics = _parse_rendered_metrics(ri)
            required = ("width", "height", "row_stride", "row_bytes", "byte_count")
            if all(isinstance(metrics.get(k), int) and int(metrics.get(k) or 0) > 0 for k in required):
                sig = (
                    f"frame={_normalize_space(fr)}"
                    f"|w={metrics['width']}"
                    f"|h={metrics['height']}"
                    f"|rs={metrics['row_stride']}"
                    f"|rb={metrics['row_bytes']}"
                    f"|bc={metrics['byte_count']}"
                )
                return f"sig:{sig}"

        # Fallback: stable hash of a few identifying fields (best-effort).
        payload = {
            "pixel_map_id": pm,
            "frame_rect_str": fr,
            "rendered_image_info_str": ri,
            "bounds_rect": issue.get("bounds_rect"),
            "frame_size": issue.get("frame_size"),
            "rendered_size": issue.get("rendered_size"),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return "hash:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()

    # Merge image-size issues across tasks for each app (bundle) and write a final report.
    try:
        merged_by_bundle: dict[str, dict[str, Any]] = {}
        for row in summary_rows:
            bundle = row.get("bundle")
            run_dir_str = row.get("run_dir")
            task_index = row.get("task_index")
            run_id = row.get("run_id")
            if not isinstance(bundle, str) or not isinstance(run_dir_str, str) or not run_dir_str:
                continue
            if not isinstance(task_index, int):
                try:
                    task_index = int(task_index)
                except Exception:
                    task_index = 0
            app = merged_by_bundle.setdefault(
                bundle,
                {
                    "bundle_name": bundle,
                    "batch_id": batch_id,
                    "tasks_ran": set(),
                    "issues_by_key": {},
                    "total_excess_mb": 0.0,
                },
            )
            app["tasks_ran"].add(task_index)

            issues_by_key: dict[str, dict[str, Any]] = app["issues_by_key"]
            issues_path = Path(run_dir_str) / "image_size_all_issues.json"
            if not issues_path.exists():
                continue
            try:
                issues = json.loads(issues_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(issues, list) or not issues:
                continue
            for it in issues:
                if not isinstance(it, dict):
                    continue
                key = _issue_key(it)
                if key in issues_by_key:
                    continue
                issues_by_key[key] = {
                    "key": key,
                    "bundle_name": bundle,
                    "task_index": task_index,
                    "step_index": it.get("step_index"),
                    "run_id": run_id,
                    "run_dir": run_dir_str,
                    "current_app": it.get("current_app"),
                    "screenshot_file": it.get("screenshot_file"),
                    "annotated_screenshot_file": it.get("annotated_screenshot_file"),
                    "pixel_map_id": it.get("pixel_map_id"),
                    "frame_rect_str": it.get("frame_rect_str"),
                    "rendered_image_info_str": it.get("rendered_image_info_str"),
                    "ratio_x": it.get("ratio_x"),
                    "excess_mb": it.get("excess_mb"),
                    "raw_mb": it.get("raw_mb"),
                    "raw_bytes": it.get("raw_bytes"),
                    "frame_bytes": it.get("frame_bytes"),
                    "excess_bytes": it.get("excess_bytes"),
                    "bounds_rect": it.get("bounds_rect"),
                    "frame_size": it.get("frame_size"),
                    "rendered_size": it.get("rendered_size"),
                }
                try:
                    app["total_excess_mb"] = float(app["total_excess_mb"]) + float(it.get("excess_mb") or 0.0)
                except Exception:
                    pass

        merged_json_path = report_dir / f"image_size_merged_{batch_id}.json"
        merged_md_path = report_dir / f"image_size_merged_{batch_id}.md"
        report_payload: dict[str, Any] = {
            "batch_id": batch_id,
            "created_at": iso_now(),
            "device_id": device_id,
            "runs_root": str(runs_root),
            "runs_group_dir": str(runs_group_dir),
            "apps": {},
        }
        for bundle, app in merged_by_bundle.items():
            issues_by_key = app.get("issues_by_key") or {}
            issues_list = list(issues_by_key.values()) if isinstance(issues_by_key, dict) else []
            try:
                issues_list.sort(key=lambda x: float(x.get("excess_mb") or 0.0), reverse=True)
            except Exception:
                pass

            tasks_ran = sorted(list(app.get("tasks_ran") or []))
            try:
                total_excess_mb = round(float(app.get("total_excess_mb") or 0.0), 3)
            except Exception:
                total_excess_mb = 0.0

            report_payload["apps"][bundle] = {
                "bundle_name": bundle,
                "batch_id": batch_id,
                "tasks_ran": tasks_ran,
                "unique_issues": len(issues_list),
                "total_excess_mb": total_excess_mb,
                "issues": issues_list,
            }

        merged_json_path.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        md_lines: list[str] = []
        md_lines.append("# Image Size Misuse (Merged by App)")
        md_lines.append("")
        md_lines.append(f"- batch_id: {batch_id}")
        md_lines.append(f"- created_at: {report_payload.get('created_at')}")
        md_lines.append(f"- device_id: {device_id}")
        md_lines.append(f"- runs_root: {runs_root}")
        md_lines.append(f"- runs_group_dir: {runs_group_dir}")
        md_lines.append("")
        md_lines.append("## Summary")
        md_lines.append("")
        md_lines.append("| bundle | tasks | unique_issues | total_excess_mb |")
        md_lines.append("|---|---:|---:|---:|")
        for bundle, app in sorted(report_payload["apps"].items(), key=lambda x: x[0]):
            tasks_ran = app.get("tasks_ran") or []
            md_lines.append(
                f"| {bundle} | {len(tasks_ran)} | {app.get('unique_issues', 0)} | {app.get('total_excess_mb', 0.0)} |"
            )
        md_lines.append("")

        for bundle, app in sorted(report_payload["apps"].items(), key=lambda x: x[0]):
            md_lines.append(f"## {bundle}")
            md_lines.append("")
            md_lines.append(f"- tasks_ran: {app.get('tasks_ran')}")
            md_lines.append(f"- unique_issues: {app.get('unique_issues')}")
            md_lines.append(f"- total_excess_mb: {app.get('total_excess_mb')}")
            md_lines.append("")
            md_lines.append("| task | step | excess_mb | ratio_x | pixel_map_id | run_id | screenshot | annotated |")
            md_lines.append("|---:|---:|---:|---:|---|---|---|---|")
            for it in (app.get("issues") or [])[:200]:
                try:
                    md_lines.append(
                        "| "
                        + str(it.get("task_index") or 0)
                        + " | "
                        + str(it.get("step_index") or 0)
                        + " | "
                        + f"{float(it.get('excess_mb') or 0.0):.3f}"
                        + " | "
                        + f"{float(it.get('ratio_x') or 0.0):.2f}"
                        + " | "
                        + str(it.get("pixel_map_id") or "")
                        + " | "
                        + str(it.get("run_id") or "")
                        + " | "
                        + str(it.get("screenshot_file") or "")
                        + " | "
                        + str(it.get("annotated_screenshot_file") or "")
                        + " |"
                    )
                except Exception:
                    continue
            md_lines.append("")

        merged_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        log(f"Merged image-size report: {merged_md_path}")
        log(f"Merged image-size json: {merged_json_path}")
    except Exception as e:
        log(f"Failed to write merged image-size report: {type(e).__name__}: {e}")

    # Write report
    lines: list[str] = []
    lines.append("# Batch App Test Report")
    lines.append("")
    lines.append(f"- created_at: {iso_now()}")
    lines.append(f"- device_id: {device_id}")
    lines.append(f"- base_url: {args.base_url}")
    lines.append(f"- model: {args.model}")
    lines.append(f"- apps: {len(bundles)}")
    lines.append(f"- shuffle_tasks: {bool(args.shuffle_tasks)}")
    lines.append(f"- seed: {args.seed or 'default'}")
    lines.append(f"- tasks_per_app: {args.tasks_per_app}")
    lines.append(f"- max_steps: {args.max_steps}")
    lines.append(f"- delay_s: {delay_s}")
    lines.append("")
    lines.append("## Runs")
    lines.append("")
    lines.append("| bundle | task | status | run_id |")
    lines.append("|---|---:|---|---|")
    for row in summary_rows:
        lines.append(f"| {row['bundle']} | {row['task_index']} | {row['status']} | {row['run_id']} |")
    lines.append("")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")     

    if log_fp is not None:
        try:
            log_fp.write(f"\n# finished_at: {iso_now()}\n")
            log_fp.flush()
        except Exception:
            pass
        try:
            log_fp.close()
        except Exception:
            pass

    print(f"Saved runs to: {runs_group_dir}")
    print(f"Wrote report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
