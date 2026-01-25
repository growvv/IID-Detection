from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
from typing import Any


_SECTION_RE = re.compile(r"^##\s+(?P<header>.+?)\s*$")
_TASK_RE = re.compile(r"^\s*(?:-|\*|\d+\.)\s+(?P<task>.+?)\s*$")
_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"""[,.。，“”"'‘’!！?？:：;；、/\\\\|（）()\\[\\]{}【】<>《》…·—\\-]""")


def _normalize_task_key(text: str) -> str:
    s = (text or "").strip().lower()
    s = _WS_RE.sub("", s)
    s = _PUNCT_RE.sub("", s)
    return s


def _parse_section_header(header: str) -> tuple[str, str]:
    """
    Supported formats:
    - "bundle.name | 中文名"
    - "bundle.name" (name_cn becomes "")
    """
    h = (header or "").strip()
    if "|" in h:
        left, right = h.split("|", 1)
        return left.strip(), right.strip()
    return h, ""


def parse_taskbank_custom20_markdown(text: str) -> dict[str, dict[str, Any]]:
    """
    Parse a markdown task bank.

    Expected structure (repeated per app):
    - Section header: "## <bundle> | <中文名>"
    - Exactly 20 task lines, each using either "-" bullets or "1." numbering.
    """
    bank: dict[str, dict[str, Any]] = {}

    current_bundle: str | None = None
    current_name_cn: str = ""
    current_tasks: list[str] = []

    def flush() -> None:
        nonlocal current_bundle, current_name_cn, current_tasks
        if not current_bundle:
            return
        bank[current_bundle] = {
            "bundle": current_bundle,
            "name_cn": current_name_cn,
            "tasks": list(current_tasks),
        }
        current_bundle = None
        current_name_cn = ""
        current_tasks = []

    for raw_line in (text or "").splitlines():
        line = raw_line.rstrip("\n")
        m = _SECTION_RE.match(line)
        if m:
            flush()
            bundle, name_cn = _parse_section_header(m.group("header"))
            current_bundle = (bundle or "").strip()
            current_name_cn = (name_cn or "").strip()
            continue

        if not current_bundle:
            continue

        m = _TASK_RE.match(line)
        if not m:
            continue

        task = (m.group("task") or "").strip()
        if task:
            current_tasks.append(task)

    flush()
    return bank


def validate_taskbank_custom20(
    bank: dict[str, dict[str, Any]],
    *,
    expected_bundles: list[str] | None = None,
    tasks_per_app: int = 20,
) -> tuple[bool, list[str]]:
    errors: list[str] = []

    if expected_bundles is not None:
        expected_set = {str(b or "").strip() for b in expected_bundles if str(b or "").strip()}
        missing = sorted(expected_set - set(bank.keys()))
        extra = sorted(set(bank.keys()) - expected_set)
        if missing:
            errors.append(f"Missing bundles in custom taskbank: {missing[:10]}{'...' if len(missing) > 10 else ''}")
        if extra:
            errors.append(f"Extra bundles in custom taskbank: {extra[:10]}{'...' if len(extra) > 10 else ''}")

    for bundle, entry in bank.items():
        tasks = list(entry.get("tasks") or [])
        if len(tasks) != int(tasks_per_app):
            errors.append(f"{bundle}: expected {tasks_per_app} tasks, got {len(tasks)}")
            continue

        seen: set[str] = set()
        for t in tasks:
            k = _normalize_task_key(str(t or ""))
            if not k:
                errors.append(f"{bundle}: empty task after normalization: {t!r}")
                continue
            if k in seen:
                errors.append(f"{bundle}: duplicated task: {t!r}")
                break
            seen.add(k)

    return (len(errors) == 0), errors


@lru_cache(maxsize=4)
def load_taskbank_custom20(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    if path is None:
        path = Path(__file__).resolve().with_name("harmony_tasks_custom20.md")
    p = Path(path)
    if not p.exists():
        return {}
    text = p.read_text(encoding="utf-8")
    return parse_taskbank_custom20_markdown(text)


def get_custom_tasks20(bundle: str, *, path: str | Path | None = None) -> list[str] | None:
    b = (bundle or "").strip()
    if not b:
        return None
    bank = load_taskbank_custom20(path)
    entry = bank.get(b)
    if not entry:
        return None
    tasks = list(entry.get("tasks") or [])
    return [str(t).strip() for t in tasks if str(t).strip()]


def get_custom_app_name_cn(bundle: str, *, path: str | Path | None = None) -> str | None:
    b = (bundle or "").strip()
    if not b:
        return None
    bank = load_taskbank_custom20(path)
    entry = bank.get(b)
    if not entry:
        return None
    name = str(entry.get("name_cn") or "").strip()
    return name or None
