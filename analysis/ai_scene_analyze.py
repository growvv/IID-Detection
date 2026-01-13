#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import concurrent.futures as _futures
import csv
import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openai import OpenAI
from PIL import Image

_THIS_DIR = Path(__file__).resolve().parent
import sys

if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from plotting import bar_chart  # noqa: E402


APP_TYPES = [
    "电商购物",
    "外卖到家",
    "出行旅游",
    "社交社区",
    "短视频/直播",
    "音乐/音频",
    "新闻资讯",
    "工具效率",
    "教育学习",
    "金融银行",
    "生活服务",
    "其他/未知",
]

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_bundle_app_type_map() -> dict[str, str]:
    """
    Best-effort bundle -> app_type mapping.

    Primary source: scripts/batch_harmony_app_tester.py (grouped by comment headers).
    """
    p = _REPO_ROOT / "scripts" / "batch_harmony_app_tester.py"
    if not p.exists():
        return {}
    try:
        text = p.read_text(encoding="utf-8")
    except Exception:
        return {}

    header_to_type = {
        "Shopping & E-commerce": "电商购物",
        "Finance & Banking": "金融银行",
        "Social & Communication": "社交社区",
        "Office & Productivity": "工具效率",
        "Video, Music & Entertainment": "短视频/直播",
        "Life & Local Services": "生活服务",
        "Travel & Transport": "出行旅游",
        "News & Information": "新闻资讯",
        "Photo & Video Editing": "工具效率",
        "Education": "教育学习",
        "Tools & System": "工具效率",
    }

    in_list = False
    cur_header: str | None = None
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if not in_list:
            if "HARMONY_OS_APPS" in line and "[" in line:
                in_list = True
            continue
        if "]" in line:
            break

        stripped = line.strip()
        if stripped.startswith("#"):
            cur_header = stripped[1:].strip()
            continue

        stripped = stripped.lstrip(",").lstrip()
        if not stripped.startswith('"'):
            continue
        if stripped.endswith(","):
            stripped = stripped[:-1].rstrip()
        if len(stripped) < 2 or not stripped.endswith('"'):
            continue
        bundle = stripped[1:-1].strip()
        if not bundle:
            continue

        base = header_to_type.get(cur_header or "", "其他/未知")

        # Heuristic refinement for mixed categories.
        b = bundle.lower()
        if re.search(r"(qqmusic|kugou|ximalaya|ting|fm\\b|music)", b):
            base = "音乐/音频"
        elif re.search(r"(novel|read|reader)", b):
            base = "新闻资讯"
        elif re.search(r"(news|article|toutiao)", b):
            base = "新闻资讯"
        elif re.search(r"(homework|zuoyebang|youdao|baicizhan|babybus|edu)", b):
            base = "教育学习"

        out[bundle] = base if base in APP_TYPES else "其他/未知"

    return out


_BUNDLE_APP_TYPE_MAP = _load_bundle_app_type_map()


def _bundle_to_app_type(bundle: str) -> str:
    b = str(bundle or "").strip()
    if not b:
        return "其他/未知"
    v = _BUNDLE_APP_TYPE_MAP.get(b)
    return v if v in APP_TYPES else "其他/未知"


SCENES = [
    "首页",
    "列表/频道页",
    "搜索页",
    "详情页(商品/内容)",
    "下单/结算",
    "订单/历史",
    "个人中心",
    "设置",
    "登录/注册",
    "弹窗/权限",
    "播放页",
    "其他/未知",
]

SCENES_PROMPT = [x for x in SCENES if x != "其他/未知"]

REGIONS = [
    "顶部状态栏与导航栏",
    "搜索栏",
    "快捷功能区",
    "功能模块区",
    "推广/活动区",
    "列表/网格区",
    "主内容区",
    "底部导航栏",
    "弹窗/提示",
    "其他/未知",
]

REGIONS_PROMPT = [x for x in REGIONS if x != "其他/未知"]

COMPONENTS = [
    "商品主图",
    "商品列表缩略图",
    "Banner/轮播图",
    "广告图/活动海报",
    "内容配图",
    "头像",
    "图标/按钮图标",
    "背景图",
    "地图/定位图",
    "二维码/小程序码",
    "弹窗插图",
    "其他/未知",
]

COMPONENTS_PROMPT = [x for x in COMPONENTS if x != "其他/未知"]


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


def _safe_filename(s: str, max_len: int = 120) -> str:
    s = re.sub(r"[^0-9A-Za-z._-]+", "_", (s or "").strip())
    s = re.sub(r"_+", "_", s).strip("._")
    if not s:
        s = "item"
    return s[:max_len]


def _load_image_b64(path: Path, *, max_side: int) -> str:
    img = Image.open(path)
    img = img.convert("RGB")
    if max_side and max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _pick_issue_image(issue: dict[str, Any]) -> tuple[Path | None, str]:
    run_dir = Path(str(issue.get("_run_dir") or ""))
    files_dir = run_dir / "files"
    anno = issue.get("annotated_screenshot_file")
    raw = issue.get("screenshot_file")
    if isinstance(anno, str) and anno:
        p = files_dir / anno
        if p.exists():
            return p, "annotated"
    if isinstance(raw, str) and raw:
        p = files_dir / raw
        if p.exists():
            return p, "raw"
    return None, "missing"


def _issue_key(issue: dict[str, Any]) -> str:
    pm = issue.get("pixel_map_id")
    if isinstance(pm, str) and pm.strip():
        return f"pm:{pm.strip()}"
    fr = issue.get("frame_rect_str")
    ri = issue.get("rendered_image_info_str")
    if isinstance(fr, str) and isinstance(ri, str) and fr.strip() and ri.strip():
        return f"sig:{' '.join(fr.split())}|{' '.join(ri.split())}"
    return f"fallback:{issue.get('_run_id','')}:{issue.get('node_id','')}:{issue.get('step_index','')}"


def _parse_json_object(text: str) -> dict[str, Any] | None:
    s = (text or "").strip()
    if not s:
        return None
    # Strip code fences if present
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\n?", "", s).strip()
        s = re.sub(r"\n?```$", "", s).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start : end + 1])
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _norm_choice(v: Any, allowed: list[str]) -> str:
    s = str(v or "").strip()
    if s in allowed:
        return s
    for a in allowed:
        if a and a in s:
            return a
    return "其他/未知"


def _norm_choice_or_other(v: Any, allowed: list[str]) -> str:
    """
    Normalize categorical values:
    - If matches an allowed enum (or contains one), return the enum.
    - Otherwise keep a concrete "other" bucket in the form: 其他(xxx)
    """
    s = str(v or "").strip()
    if not s:
        return "其他(未提供)"
    if s == "其他/未知":
        return "其他(未知)"
    if s in allowed:
        return s
    for a in allowed:
        if a and a in s:
            return a
    if s.startswith("其他(") and s.endswith(")") and len(s) >= 4:
        inner = s[len("其他(") : -1].strip()
        return f"其他({inner})" if inner else "其他(未提供)"
    if s.startswith("其他"):
        return f"其他({s})"
    return f"其他({s})"


def _clamp01(v: Any) -> float:
    try:
        x = float(v)
    except Exception:
        return 0.0
    if x != x:
        return 0.0
    return max(0.0, min(1.0, x))


def build_system_prompt() -> str:
    return "你是移动端截图内容分析助手。你必须只输出一个 JSON 对象，不要输出 Markdown，不要输出解释文字。"


def build_user_prompt() -> str:
    return (
        "你将收到：一张手机截图（可能包含红框标注的 Image 节点）+ 一个大图小用 issue（单个）+ step_thinking。\n"
        "请根据截图内容 + issue 信息 + step_thinking，对这个 issue 做细分归类，并输出 JSON（只输出 JSON，不要解释）。\n"
        "\n"
        "输出 JSON schema（必须包含所有字段，禁止增加字段）：\n"
        "{\n"
        '  "issue_key": string,              # 必须原样返回\n'
        '  "task": string,                   # 从 step_thinking 总结任务/目标（<=30字），无法判断用“其他/未知”\n'
        '  "scene": string,                  # 从给定枚举中选；若不匹配必须输出 其他(xxx)\n'
        '  "region": string,                 # 从给定枚举中选；若不匹配必须输出 其他(xxx)\n'
        '  "component": string,              # 从给定枚举中选；若不匹配必须输出 其他(xxx)\n'
        '  "component_detail": string,       # 组件细分（<=30字），可空字符串\n'
        '  "confidence": number,             # 0~1\n'
        '  "reason": string                  # <=60字，说明依据（截图/step_thinking关键词），不要输出操作\n'
        "}\n"
        "\n"
        f'scene 枚举：{SCENES_PROMPT}\n'
        f'region 枚举：{REGIONS_PROMPT}\n'
        f'component 枚举：{COMPONENTS_PROMPT}\n'
        "\n"
        "强约束：\n"
        "- issue_key 必须与输入一致。\n"
        "- 只输出一个 JSON 对象，不要 code fence，不要多余文字。\n"
        "- 禁止输出 “其他/未知” 作为 scene/region/component；不确定时用 其他(具体描述)（例如：其他(侧边栏)、其他(浮层)、其他(系统弹窗)）。\n"
    )


@dataclass(frozen=True)
class IssueInput:
    bundle: str
    issue_key: str
    app_type: str
    run_id: str
    run_dir: Path
    task_dir: str
    step_index: int | None
    step_thinking: str
    excess_mb: float | None
    ratio_x: float | None
    image_path: Path | None
    image_kind: str
    raw_issue: dict[str, Any]


def load_unique_issues(analysis_dir: Path) -> list[dict[str, Any]]:
    p = analysis_dir / "data" / "unique_issues.json"
    if not p.exists():
        raise FileNotFoundError(f"Missing {p}. Please run analysis/analyze_batch_image_size.py first.")
    raw = _read_json(p)
    if not isinstance(raw, list):
        raise ValueError(f"Invalid unique_issues.json: {p}")
    return [x for x in raw if isinstance(x, dict)]


def _build_issue_inputs(issues: list[dict[str, Any]]) -> list[IssueInput]:
    out: list[IssueInput] = []
    for it in issues:
        bundle = str(it.get("_bundle") or it.get("current_app") or "").strip()
        if not bundle:
            continue
        run_id = str(it.get("_run_id") or "").strip()
        run_dir = Path(str(it.get("_run_dir") or ""))
        if not run_dir:
            continue
        task_dir = run_dir.name
        try:
            step_index = int(it.get("step_index")) if it.get("step_index") is not None else None
        except Exception:
            step_index = None
        step_thinking = str(it.get("step_thinking") or "").strip()
        try:
            excess_mb = float(it.get("excess_mb")) if it.get("excess_mb") is not None else None
        except Exception:
            excess_mb = None
        try:
            ratio_x = float(it.get("ratio_x")) if it.get("ratio_x") is not None else None
        except Exception:
            ratio_x = None

        img_path, img_kind = _pick_issue_image(it)
        out.append(
            IssueInput(
                bundle=bundle,
                issue_key=_issue_key(it),
                app_type=_bundle_to_app_type(bundle),
                run_id=run_id,
                run_dir=run_dir,
                task_dir=task_dir,
                step_index=step_index,
                step_thinking=step_thinking,
                excess_mb=excess_mb,
                ratio_x=ratio_x,
                image_path=img_path,
                image_kind=img_kind,
                raw_issue=it,
            )
        )
    return out


def _call_one(
    *,
    client: OpenAI,
    model: str,
    system_prompt: str,
    user_prompt: str,
    issue: IssueInput,
    max_image_side: int,
    timeout_s: float,
    max_tokens: int,
) -> tuple[str, dict[str, Any] | None]:
    content: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]

    if issue.image_path and issue.image_path.exists():
        b64 = _load_image_b64(issue.image_path, max_side=max_image_side)
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    payload = {
        "issue_key": issue.issue_key,
        "app_type": issue.app_type,
        "bundle": issue.bundle,
        "run_id": issue.run_id,
        "task_dir": issue.task_dir,
        "step_index": issue.step_index,
        "excess_mb": issue.excess_mb,
        "ratio_x": issue.ratio_x,
        "image_kind": issue.image_kind,
        "step_thinking": issue.step_thinking,
        "issue": {
            "pixel_map_id": issue.raw_issue.get("pixel_map_id"),
            "bounds_rect": issue.raw_issue.get("bounds_rect"),
            "frame_rect_str": issue.raw_issue.get("frame_rect_str"),
            "rendered_image_info_str": issue.raw_issue.get("rendered_image_info_str"),
            "frame_size": issue.raw_issue.get("frame_size"),
            "rendered_size": issue.raw_issue.get("rendered_size"),
            "rendered_byte_count": issue.raw_issue.get("rendered_byte_count"),
        },
    }
    content.append({"type": "text", "text": f"\n输入（供你判断分类）：\n{json.dumps(payload, ensure_ascii=False)}\n"})

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content},
    ]

    t0 = time.time()
    try:
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.1,
            top_p=0.85,
            max_tokens=max_tokens,
            stream=False,
            timeout=timeout_s,
            response_format={"type": "json_object"},
        )
    except TypeError:
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.1,
            top_p=0.85,
            max_tokens=max_tokens,
            stream=False,
            timeout=timeout_s,
        )
    dt = time.time() - t0
    raw_text = completion.choices[0].message.content or ""
    obj = _parse_json_object(raw_text)
    if obj is not None:
        obj["_latency_s"] = round(dt, 3)
    return raw_text, obj


def _normalize_model_obj(obj: dict[str, Any] | None, issue: IssueInput) -> dict[str, Any]:
    out: dict[str, Any] = {}
    src = "model_json" if isinstance(obj, dict) else "fallback_unknown"
    out["issue_key"] = issue.issue_key
    out["app_type"] = issue.app_type
    out["task"] = str((obj or {}).get("task") or "").strip() or "其他/未知"
    out["scene"] = _norm_choice_or_other((obj or {}).get("scene"), SCENES)
    out["region"] = _norm_choice_or_other((obj or {}).get("region"), REGIONS)
    out["component"] = _norm_choice_or_other((obj or {}).get("component"), COMPONENTS)
    out["component_detail"] = str((obj or {}).get("component_detail") or "").strip()
    out["excess_mb"] = issue.excess_mb
    out["ratio_x"] = issue.ratio_x
    out["confidence"] = _clamp01((obj or {}).get("confidence"))
    out["reason"] = str((obj or {}).get("reason") or "").strip()
    out["label_source"] = src
    if isinstance(obj, dict) and "_latency_s" in obj:
        out["latency_s"] = obj.get("_latency_s")
    return out


def _load_cached_obj(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        cached = _read_json(path)
    except Exception:
        return None
    return cached if isinstance(cached, dict) else None


def _cached_obj_ok(obj: dict[str, Any] | None, *, expected_issue_key: str) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("_error"):
        return False
    k = str(obj.get("issue_key") or "").strip()
    if not k:
        return False
    return k == expected_issue_key


def _cached_labels_ok(obj: dict[str, Any] | None) -> bool:
    if not isinstance(obj, dict):
        return False
    for field in ("scene", "region", "component"):
        v = str(obj.get(field) or "").strip()
        if not v:
            return False
        if v == "其他/未知":
            return False
        if v.startswith("其他(") and v.endswith(")") and len(v) >= 4:
            inner = v[len("其他(") : -1].strip()
            if not inner:
                return False
            if inner in {"未知", "未提供"}:
                return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--analysis-dir", type=Path, required=True, help="analysis/<batch_ts> (must contain data/unique_issues.json)")
    ap.add_argument("--out-dir", type=Path, required=True, help="output dir (e.g. analysis/<batch_ts>/ai_scene_qwen)")
    ap.add_argument("--base-url", default="http://211.71.15.50:8103/v1/", help="OpenAI-compatible base_url")
    ap.add_argument("--model", default="Qwen/Qwen3-VL-8B-Instruct", help="Model ID")
    ap.add_argument("--apikey", default=None, help="API key (optional for internal)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--max-image-side", type=int, default=1280)
    ap.add_argument("--max-tokens", type=int, default=600)
    ap.add_argument("--workers", type=int, default=6, help="Parallel workers for model calls (0/1=serial)")
    ap.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Skip issues that already have cached raw/<bundle>/*.json",
    )
    ap.add_argument("--flush-every", type=int, default=0, help="Write data/issues_labeled.* every N completed issues (0=only at end)")
    ap.add_argument("--bundle", default=None, help="Only analyze one app bundle")
    ap.add_argument("--max-issues-per-app", type=int, default=500)
    ap.add_argument("--max-apps", type=int, default=0, help="Limit number of apps (0=all)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    analysis_dir: Path = args.analysis_dir
    out_dir: Path = args.out_dir

    issues = load_unique_issues(analysis_dir)
    issue_inputs = _build_issue_inputs(issues)

    by_bundle: defaultdict[str, list[IssueInput]] = defaultdict(list)
    for it in issue_inputs:
        by_bundle[it.bundle].append(it)

    bundles = sorted(by_bundle.keys())
    if args.bundle:
        bundles = [b for b in bundles if b == args.bundle]
    if args.max_apps and int(args.max_apps) > 0:
        bundles = bundles[: int(args.max_apps)]

    print(f"analysis_dir={analysis_dir}")
    print(f"out_dir={out_dir}")
    print(f"base_url={str(args.base_url).rstrip('/')}")
    print(f"model={args.model}")
    print(f"apps={len(bundles)} issues_total={sum(len(by_bundle[b]) for b in bundles)} max_issues_per_app={args.max_issues_per_app}")
    print(f"workers={int(args.workers)} resume={1 if args.resume else 0} flush_every={int(args.flush_every)}")

    if args.dry_run:
        return 0

    system_prompt = build_system_prompt()
    user_prompt = build_user_prompt()

    out_raw = out_dir / "raw"
    out_data = out_dir / "data"
    out_plots = out_dir / "plots"
    out_raw.mkdir(parents=True, exist_ok=True)
    out_data.mkdir(parents=True, exist_ok=True)
    out_plots.mkdir(parents=True, exist_ok=True)

    csv_fields = [
        "bundle",
        "task_dir",
        "run_id",
        "step_index",
        "issue_key",
        "app_type",
        "task",
        "scene",
        "region",
        "component",
        "component_detail",
        "excess_mb",
        "ratio_x",
        "confidence",
        "reason",
        "label_source",
        "latency_s",
        "image_kind",
        "image_path",
    ]

    labeled_rows: list[dict[str, Any]] = []
    started_at = time.time()
    completed = 0

    def _flush_partial() -> None:
        if not labeled_rows:
            return
        _write_json(out_data / "issues_labeled.json", labeled_rows)
        _write_csv(out_data / "issues_labeled.csv", labeled_rows, csv_fields)

    for app_i, bundle in enumerate(bundles, 1):
        app_issues = by_bundle[bundle]
        app_issues.sort(key=lambda x: float(x.excess_mb or 0.0), reverse=True)
        if args.max_issues_per_app and int(args.max_issues_per_app) > 0:
            app_issues = app_issues[: int(args.max_issues_per_app)]

        app_out_dir = out_raw / _safe_filename(bundle)
        app_out_dir.mkdir(parents=True, exist_ok=True)

        print(f"[{app_i}/{len(bundles)}] bundle={bundle} issues={len(app_issues)}")

        # Prepare tasks and reuse cached results.
        to_run: list[tuple[int, IssueInput, Path, Path]] = []
        for call_i, iss in enumerate(app_issues, 1):
            tag = _safe_filename(f"step{iss.step_index or 0:04d}_{iss.issue_key}")
            out_json_path = app_out_dir / f"{tag}.json"
            out_txt_path = app_out_dir / f"{tag}.txt"

            cached = _load_cached_obj(out_json_path) if args.resume else None
            if _cached_obj_ok(cached, expected_issue_key=iss.issue_key) and _cached_labels_ok(cached):
                norm = _normalize_model_obj(cached, iss)
                labeled_rows.append(
                    {
                        "bundle": bundle,
                        "task_dir": iss.task_dir,
                        "run_id": iss.run_id,
                        "step_index": iss.step_index,
                        "issue_key": norm["issue_key"],
                        "app_type": norm["app_type"],
                        "task": norm["task"],
                        "scene": norm["scene"],
                        "region": norm["region"],
                        "component": norm["component"],
                        "component_detail": norm["component_detail"],
                        "excess_mb": norm["excess_mb"],
                        "ratio_x": norm["ratio_x"],
                        "confidence": norm["confidence"],
                        "reason": norm["reason"],
                        "label_source": "cache_json",
                        "latency_s": norm.get("latency_s", ""),
                        "image_kind": iss.image_kind,
                        "image_path": str(iss.image_path) if iss.image_path else "",
                    }
                )
                completed += 1
                continue

            to_run.append((call_i, iss, out_txt_path, out_json_path))

        if not to_run:
            continue

        # Parallel execution for this app bundle.
        workers = int(args.workers)
        if workers <= 1:
            workers = 1

        def _work(item: tuple[int, IssueInput, Path, Path]) -> tuple[int, IssueInput, dict[str, Any] | None]:
            call_i, iss, out_txt_path, out_json_path = item
            client = OpenAI(
                base_url=str(args.base_url).rstrip("/"),
                api_key=args.apikey or "EMPTY",
                timeout=float(args.timeout),
            )
            try:
                raw_text, obj = _call_one(
                    client=client,
                    model=args.model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    issue=iss,
                    max_image_side=int(args.max_image_side),
                    timeout_s=float(args.timeout),
                    max_tokens=int(args.max_tokens),
                )
                out_txt_path.write_text(raw_text, encoding="utf-8")
                _write_json(out_json_path, obj if obj is not None else {"_error": "no_json", "raw": raw_text[:2000]})
                return call_i, iss, obj
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
                try:
                    out_txt_path.write_text(str(msg), encoding="utf-8")
                except Exception:
                    pass
                try:
                    _write_json(out_json_path, {"_error": "exception", "message": str(msg)})
                except Exception:
                    pass
                return call_i, iss, None

        print(f"  -> run: {len(to_run)} calls (workers={workers})")
        with _futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_work, item) for item in to_run]
            for fut in _futures.as_completed(futs):
                call_i, iss, obj = fut.result()
                norm = _normalize_model_obj(obj, iss)
                labeled_rows.append(
                    {
                        "bundle": bundle,
                        "task_dir": iss.task_dir,
                        "run_id": iss.run_id,
                        "step_index": iss.step_index,
                        "issue_key": norm["issue_key"],
                        "app_type": norm["app_type"],
                        "task": norm["task"],
                        "scene": norm["scene"],
                        "region": norm["region"],
                        "component": norm["component"],
                        "component_detail": norm["component_detail"],
                        "excess_mb": norm["excess_mb"],
                        "ratio_x": norm["ratio_x"],
                        "confidence": norm["confidence"],
                        "reason": norm["reason"],
                        "label_source": norm["label_source"],
                        "latency_s": norm.get("latency_s", ""),
                        "image_kind": iss.image_kind,
                        "image_path": str(iss.image_path) if iss.image_path else "",
                    }
                )
                completed += 1
                if int(args.flush_every) > 0 and completed % int(args.flush_every) == 0:
                    _flush_partial()
                if completed % 25 == 0:
                    dt = max(0.001, time.time() - started_at)
                    rate = completed / dt
                    print(f"  progress: completed={completed} rate={rate:.2f} issues/s elapsed={dt:.1f}s")

    # Final flush
    _write_json(out_data / "issues_labeled.json", labeled_rows)
    _write_csv(out_data / "issues_labeled.csv", labeled_rows, csv_fields)

    def _sum_excess(rows: list[dict[str, Any]]) -> float:
        s = 0.0
        for rr in rows:
            try:
                s += float(rr.get("excess_mb") or 0.0)
            except Exception:
                pass
        return float(s)

    def _top_table(group: dict[str, list[dict[str, Any]]], top_n: int = 20) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for k, v in group.items():
            rows.append({"key": k, "issues": len(v), "total_excess_mb": round(_sum_excess(v), 3)})
        rows.sort(key=lambda x: float(x["total_excess_mb"]), reverse=True)
        return rows[:top_n]

    by_app_type: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_task: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_scene: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_region: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_component: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_scene_region_component: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)

    for rr in labeled_rows:
        by_app_type[str(rr.get("app_type") or "其他/未知")].append(rr)
        by_task[str(rr.get("task") or "其他/未知")].append(rr)
        by_scene[str(rr.get("scene") or "其他/未知")].append(rr)
        by_region[str(rr.get("region") or "其他/未知")].append(rr)
        by_component[str(rr.get("component") or "其他/未知")].append(rr)
        by_scene_region_component[f"{rr.get('scene','其他/未知')} / {rr.get('region','其他/未知')} / {rr.get('component','其他/未知')}"].append(rr)

    top_app_type = _top_table(by_app_type, 20)
    top_task = _top_table(by_task, 30)
    top_scene = _top_table(by_scene, 20)
    top_region = _top_table(by_region, 20)
    top_component = _top_table(by_component, 20)
    top_combo = _top_table(by_scene_region_component, 40)

    _write_json(out_data / "summary_app_type.json", top_app_type)
    _write_json(out_data / "summary_task.json", top_task)
    _write_json(out_data / "summary_scene.json", top_scene)
    _write_json(out_data / "summary_region.json", top_region)
    _write_json(out_data / "summary_component.json", top_component)
    _write_json(out_data / "summary_scene_region_component.json", top_combo)

    bar_chart(
        labels=[r["key"] for r in top_app_type[:12]],
        values=[float(r["total_excess_mb"]) for r in top_app_type[:12]],
        title="AI: app_type by total_excess_mb",
        ylabel="total_excess_mb",
        out_path=out_plots / "app_type_total_excess_mb.png",
        max_bars=12,
    )
    bar_chart(
        labels=[r["key"] for r in top_scene[:12]],
        values=[float(r["total_excess_mb"]) for r in top_scene[:12]],
        title="AI: scene by total_excess_mb",
        ylabel="total_excess_mb",
        out_path=out_plots / "scene_total_excess_mb.png",
        max_bars=12,
    )
    bar_chart(
        labels=[r["key"] for r in top_region[:12]],
        values=[float(r["total_excess_mb"]) for r in top_region[:12]],
        title="AI: region by total_excess_mb",
        ylabel="total_excess_mb",
        out_path=out_plots / "region_total_excess_mb.png",
        max_bars=12,
    )
    bar_chart(
        labels=[r["key"] for r in top_component[:12]],
        values=[float(r["total_excess_mb"]) for r in top_component[:12]],
        title="AI: component by total_excess_mb",
        ylabel="total_excess_mb",
        out_path=out_plots / "component_total_excess_mb.png",
        max_bars=12,
    )

    # Markdown report
    md: list[str] = []
    md.append("# AI 场景/区域/组件分析报告（大图小用）")
    md.append("")
    md.append(f"- analysis_dir: `{analysis_dir}`")
    md.append(f"- model: `{args.model}`")
    md.append(f"- base_url: `{str(args.base_url).rstrip('/')}`")
    md.append(f"- apps: {len(bundles)}")
    md.append(f"- issues_processed: {len(labeled_rows)}")
    md.append(f"- label_source: {dict(Counter((r.get('label_source') or 'unknown') for r in labeled_rows))}")
    md.append("")
    md.append("## 1. 概览图表")
    md.append("")
    md.append("![](plots/app_type_total_excess_mb.png)")
    md.append("")
    md.append("![](plots/scene_total_excess_mb.png)")
    md.append("")
    md.append("![](plots/region_total_excess_mb.png)")
    md.append("")
    md.append("![](plots/component_total_excess_mb.png)")
    md.append("")

    def _table(title: str, rows: list[dict[str, Any]]) -> None:
        md.append(f"## {title}")
        md.append("")
        md.append("| rank | key | issues | total_excess_mb |")
        md.append("|---:|---|---:|---:|")
        for i, r in enumerate(rows, 1):
            md.append(f"| {i} | {r['key']} | {r['issues']} | {r['total_excess_mb']} |")
        md.append("")

    _table("2. app_type 汇总（按浪费内存）", top_app_type[:20])
    _table("3. task 汇总（按浪费内存）", top_task[:30])
    _table("4. scene 汇总（按浪费内存）", top_scene[:20])
    _table("5. region 汇总（按浪费内存）", top_region[:20])
    _table("6. component 汇总（按浪费内存）", top_component[:20])

    md.append("## 7. scene/region/component 组合（Top 40）")
    md.append("")
    md.append("| rank | scene / region / component | issues | total_excess_mb |")
    md.append("|---:|---|---:|---:|")
    for i, r in enumerate(top_combo[:40], 1):
        md.append(f"| {i} | {r['key']} | {r['issues']} | {r['total_excess_mb']} |")
    md.append("")

    md.append("## 8. 产物文件")
    md.append("")
    md.append("- `data/issues_labeled.csv`：逐 issue 的 AI 标注结果（task/scene/region/component + 数值）")
    md.append("- `data/issues_labeled.json`：同上 JSON")
    md.append("- `raw/<bundle>/*.txt|.json`：模型原始输出与解析后的 JSON（便于回溯）")
    md.append("")

    (out_dir / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Wrote: {out_dir/'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
