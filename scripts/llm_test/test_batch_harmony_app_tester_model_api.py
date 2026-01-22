#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import os
import sys
import time
from pathlib import Path

import requests
from openai import OpenAI
from PIL import Image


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


def _load_image_b64(path: Path, *, max_side: int) -> str:
    img = Image.open(path)
    img = img.convert("RGB")
    if max_side and max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _parse_thinking_action(content: str) -> tuple[str, str]:
    content = content or ""
    if "finish(message=" in content:
        parts = content.split("finish(message=", 1)
        thinking = parts[0].strip()
        action = "finish(message=" + parts[1].strip()
        return thinking, action
    if "do(action=" in content:
        parts = content.split("do(action=", 1)
        thinking = parts[0].strip()
        action = "do(action=" + parts[1].strip()
        return thinking, action
    if "<answer>" in content:
        parts = content.split("<answer>", 1)
        thinking = parts[0].replace("<think>", "").replace("</think>", "").strip()
        action = parts[1].replace("</answer>", "").strip()
        return thinking, action
    return "", content.strip()


def _probe_openai_models(base_url: str, *, timeout_s: float = 10.0) -> tuple[int | None, str]:
    url = str(base_url).rstrip("/") + "/models"
    try:
        r = requests.get(url, timeout=timeout_s)
        return int(r.status_code), r.text
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def main() -> int:
    _ensure_utf8_stdio()
    _ensure_repo_on_syspath()
    from phone_agent.config import get_system_prompt  # noqa: E402
    from phone_agent.model.client import MessageBuilder  # noqa: E402

    ap = argparse.ArgumentParser(description="Test scripts/batch_harmony_app_tester.py model base_url/model with step-0001.png")
    ap.add_argument("--list-models", action="store_true", help="Probe /v1/models then exit")
    ap.add_argument("--base-url", default=os.getenv("PHONE_AGENT_BASE_URL", "http://211.71.15.50:8100/v1/"))
    ap.add_argument("--model", default=os.getenv("PHONE_AGENT_MODEL", "autoglm-phone-9b"))
    ap.add_argument("--apikey", default=os.getenv("PHONE_AGENT_API_KEY", "EMPTY"))
    ap.add_argument("--timeout", type=float, default=90.0)
    ap.add_argument("--max-image-side", type=int, default=1280)
    ap.add_argument("--max-tokens", type=int, default=3000)
    ap.add_argument("--current-app", default="llm_test.bundle")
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
        return 0

    system_prompt = get_system_prompt("cn")
    screen_info = MessageBuilder.build_screen_info(str(args.current_app))
    user_task = (
        "这是一次模型接口联通性测试，不需要执行真实操作。\n"
        '请直接输出 finish(message="llm_test_ok")，不要输出其它内容。'
    )
    user_text = f"{user_task}\n\n{screen_info}"

    b64 = _load_image_b64(image_path, max_side=int(args.max_image_side))
    messages = [
        MessageBuilder.create_system_message(system_prompt),
        MessageBuilder.create_user_message(text=user_text, image_base64=b64),
    ]

    client = OpenAI(base_url=base_url, api_key=str(args.apikey or "EMPTY"), timeout=float(args.timeout))
    t0 = time.time()
    try:
        completion = client.chat.completions.create(
            messages=messages,
            model=str(args.model),
            max_tokens=int(args.max_tokens),
            temperature=0.1,
            top_p=0.85,
            frequency_penalty=0.2,
            stream=False,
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
        return 1
    dt = time.time() - t0

    raw = (completion.choices[0].message.content or "").strip()
    thinking, action = _parse_thinking_action(raw)

    print(f"base_url={base_url}")
    print(f"model={args.model}")
    print(f"image={image_path}")
    print(f"latency_s={dt:.3f}")
    print()
    print("=== raw ===")
    print(raw)
    print()
    if thinking:
        print("=== thinking ===")
        print(thinking)
        print()
    print("=== action ===")
    print(action)

    if not raw:
        print("ERROR: empty response", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
