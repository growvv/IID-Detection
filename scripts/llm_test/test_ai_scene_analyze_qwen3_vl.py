#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests
from openai import OpenAI


def _ensure_repo_on_syspath() -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    return repo_root


def _ensure_utf8_stdio() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _root_url_from_openai_base_url(base_url: str) -> str:
    u = str(base_url or "").strip().rstrip("/")
    if u.endswith("/v1"):
        return u[: -len("/v1")]
    return u


def _probe_openai_models(base_url: str, *, timeout_s: float = 10.0) -> tuple[int | None, str]:
    url = str(base_url).rstrip("/") + "/models"
    try:
        r = requests.get(url, timeout=timeout_s)
        return int(r.status_code), r.text
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def _probe_ollama_tags(base_url: str, *, timeout_s: float = 10.0) -> tuple[int | None, str]:
    root = _root_url_from_openai_base_url(base_url)
    url = root.rstrip("/") + "/api/tags"
    try:
        r = requests.get(url, timeout=timeout_s)
        return int(r.status_code), r.text
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def main() -> int:
    _ensure_utf8_stdio()
    _ensure_repo_on_syspath()
    from analysis.ai_scene_analyze import (  # noqa: E402
        _load_image_b64,
        _parse_json_object,
        build_system_prompt,
        build_user_prompt,
    )

    ap = argparse.ArgumentParser(description="Test analysis/ai_scene_analyze.py default model + base_url with step-0001.png")
    ap.add_argument("--list-models", action="store_true", help="Probe /v1/models and (if Ollama) /api/tags then exit")
    ap.add_argument("--base-url", default="http://211.71.15.50:8103/v1/", help="OpenAI-compatible base_url")
    ap.add_argument("--model", default="Qwen/Qwen3-VL-8B-Instruct", help="Model ID")
    ap.add_argument("--apikey", default=os.getenv("OPENAI_API_KEY") or "EMPTY", help="API key (optional for internal)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--max-image-side", type=int, default=1280)
    ap.add_argument("--max-tokens", type=int, default=600)
    ap.add_argument("--image", type=Path, default=Path(__file__).resolve().parent / "step-0001.png")
    args = ap.parse_args()

    base_url = str(args.base_url).rstrip("/")
    image_path: Path = args.image
    if not image_path.exists():
        print(f"Missing image: {image_path}", file=sys.stderr)
        return 2

    if bool(getattr(args, "list_models", False)):
        st, body = _probe_openai_models(base_url, timeout_s=min(10.0, float(args.timeout)))
        print(f"GET {base_url}/models -> {st}")
        print(body.strip()[:4000])
        print()
        st2, body2 = _probe_ollama_tags(base_url, timeout_s=min(10.0, float(args.timeout)))
        print(f"GET {_root_url_from_openai_base_url(base_url)}/api/tags -> {st2}")
        print(body2.strip()[:4000])
        return 0

    system_prompt = build_system_prompt()
    user_prompt = build_user_prompt()

    issue_key = "llm_test:step-0001"
    payload = {
        "issue_key": issue_key,
        "app_type": "其他/未知",
        "bundle": "llm_test.bundle",
        "run_id": "llm_test",
        "task_dir": "llm_test",
        "step_index": 1,
        "excess_mb": 0.2,
        "ratio_x": 2.0,
        "image_kind": "raw",
        "step_thinking": "接口测试：请根据截图 + issue 信息做细分归类。",
        "issue": {
            "pixel_map_id": None,
            "bounds_rect": None,
            "frame_rect_str": None,
            "rendered_image_info_str": None,
            "frame_size": None,
            "rendered_size": None,
            "rendered_byte_count": None,
        },
    }

    content: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
    b64 = _load_image_b64(image_path, max_side=int(args.max_image_side))
    content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    content.append({"type": "text", "text": f"\n输入（供你判断分类）：\n{json.dumps(payload, ensure_ascii=False)}\n"})
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content},
    ]

    client = OpenAI(base_url=base_url, api_key=str(args.apikey or "EMPTY"), timeout=float(args.timeout))
    t0 = time.time()
    try:
        try:
            completion = client.chat.completions.create(
                model=str(args.model),
                messages=messages,
                temperature=0.1,
                top_p=0.85,
                max_tokens=int(args.max_tokens),
                stream=False,
                timeout=float(args.timeout),
                response_format={"type": "json_object"},
            )
        except TypeError:
            completion = client.chat.completions.create(
                model=str(args.model),
                messages=messages,
                temperature=0.1,
                top_p=0.85,
                max_tokens=int(args.max_tokens),
                stream=False,
                timeout=float(args.timeout),
            )
    except Exception as e:
        dt = time.time() - t0
        print(f"base_url={base_url}", file=sys.stderr)
        print(f"model={args.model}", file=sys.stderr)
        print(f"image={image_path}", file=sys.stderr)
        print(f"latency_s={dt:.3f}", file=sys.stderr)
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        st, body = _probe_openai_models(base_url, timeout_s=min(10.0, float(args.timeout)))
        print(f"probe: GET {base_url}/models -> {st}", file=sys.stderr)
        print(body.strip()[:2000], file=sys.stderr)
        st2, body2 = _probe_ollama_tags(base_url, timeout_s=min(10.0, float(args.timeout)))
        print(f"probe: GET {_root_url_from_openai_base_url(base_url)}/api/tags -> {st2}", file=sys.stderr)
        print(body2.strip()[:2000], file=sys.stderr)
        return 1
    dt = time.time() - t0

    raw_text = (completion.choices[0].message.content or "").strip()
    obj = _parse_json_object(raw_text)

    print(f"base_url={base_url}")
    print(f"model={args.model}")
    print(f"image={image_path}")
    print(f"latency_s={dt:.3f}")
    print()
    print("=== raw ===")
    print(raw_text)
    print()
    print("=== parsed_json ===")
    print(json.dumps(obj, ensure_ascii=False, indent=2) if obj is not None else "null")

    if not isinstance(obj, dict):
        print("ERROR: response is not a JSON object", file=sys.stderr)
        return 1
    if str(obj.get("issue_key") or "").strip() != issue_key:
        print(f"ERROR: issue_key mismatch: {obj.get('issue_key')!r} != {issue_key!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
