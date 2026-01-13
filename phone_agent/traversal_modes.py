"""Traversal modes for exploration runs (task / explore / monkey)."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from phone_agent.hdc.layout import LayoutElement


def stable_int_seed(*parts: str) -> int:
    h = hashlib.sha1()
    for p in parts:
        h.update((p or "").encode("utf-8", errors="ignore"))
        h.update(b"\0")
    # 32-bit seed for Random()
    return int.from_bytes(h.digest()[:4], "big", signed=False)


def make_explore_prompt_cn(*, bundle: str | None = None, seed: int | None = None) -> str:
    # Keep it conservative: read-only exploration, avoid irreversible actions.
    seed_hint = f"（随机种子：{seed}）" if isinstance(seed, int) else ""
    bundle_hint = f"（bundleName: {bundle}）" if isinstance(bundle, str) and bundle else ""
    return (
        f"你正在做探索式 UI 遍历测试{seed_hint}{bundle_hint}。"
        "目标：自由、随机地浏览应用尽可能多的页面/功能入口，增加覆盖面。\n"
        "\n"
        "约束：\n"
        "1) 避免不可逆操作：登录、注册、支付、下单、转账、解绑银行卡、删除/清空、发帖/评论/发布、关注/取关等。\n"
        "2) 如遇权限/隐私/定位/通知弹窗，优先点“取消/暂不/稍后/不同意/返回”。\n"
        "3) 尽量不要跳转到其他应用（系统分享面板可打开但要立即取消）。\n"
        "4) 每次进入详情页/二级页后尽量再进入一个更深层页面，然后返回。\n"
        "5) 如果卡住/加载很久/页面无响应，尝试返回/主页/重新进入当前应用首页。\n"
        "\n"
        "行动建议（随机选择）：\n"
        "- 切换 Tab/频道/底部导航；\n"
        "- 搜索一个通用关键词（如：设置/帮助/附近/优惠）；\n"
        "- 打开列表中的任意条目进入详情页；\n"
        "- 在列表页上下滑动 2~3 屏；\n"
        "- 打开设置/帮助/客服/隐私等入口后返回。\n"
        "\n"
        "任务：从当前页面开始，进行探索式随机浏览，尽可能多遍历页面。"
    )


def make_explore_prompt_en(*, bundle: str | None = None, seed: int | None = None) -> str:
    seed_hint = f"(seed: {seed})" if isinstance(seed, int) else ""
    bundle_hint = f"(bundle: {bundle})" if isinstance(bundle, str) and bundle else ""
    return (
        f"You are doing exploratory UI traversal {seed_hint} {bundle_hint}.\n"
        "Goal: freely and randomly browse as many pages/features as possible to increase coverage.\n"
        "\n"
        "Constraints:\n"
        "1) Avoid irreversible actions: login/signup, payment, ordering, transfers, posting/commenting, deleting/clearing, account/security changes.\n"
        "2) For permission/privacy dialogs, prefer Cancel/Not now/Deny/Back.\n"
        "3) Do not switch to other apps (system share sheet may appear but cancel immediately).\n"
        "4) After entering a detail/secondary page, try to go one level deeper, then navigate back.\n"
        "5) If stuck, try Back/Home and re-open the app.\n"
        "\n"
        "Task: start from the current page and explore randomly to cover as many pages as possible."
    ).strip()


def make_explore_prompt(*, lang: str, bundle: str | None = None, seed: int | None = None) -> str:
    return (
        make_explore_prompt_en(bundle=bundle, seed=seed)
        if str(lang).lower().startswith("en")
        else make_explore_prompt_cn(bundle=bundle, seed=seed)
    )


def abs_xy_to_rel_element(x: int, y: int, *, width: int, height: int) -> list[int]:
    if width <= 0 or height <= 0:
        return [500, 500]
    rx = int(round((x / width) * 1000))
    ry = int(round((y / height) * 1000))
    return [max(0, min(1000, rx)), max(0, min(1000, ry))]


@dataclass(frozen=True)
class MonkeyConfig:
    tap_weight: float = 0.65
    swipe_weight: float = 0.20
    back_weight: float = 0.10
    home_weight: float = 0.05
    long_press_weight: float = 0.0
    double_tap_weight: float = 0.0
    min_size_px: int = 24
    max_cover_ratio: float = 0.60


def _weighted_choice(rng: random.Random, items: list[tuple[str, float]]) -> str:
    total = sum(max(0.0, w) for _, w in items)
    if total <= 0:
        return items[0][0]
    r = rng.random() * total
    acc = 0.0
    for k, w in items:
        acc += max(0.0, w)
        if r <= acc:
            return k
    return items[-1][0]


def pick_monkey_action(
    *,
    rng: random.Random,
    elements: list[LayoutElement],
    screen_width: int,
    screen_height: int,
    cfg: MonkeyConfig = MonkeyConfig(),
    recent_bounds: set[tuple[int, int, int, int]] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Pick a random, safe-ish action.

    Returns: (thinking, action_dict)
    """
    recent_bounds = recent_bounds or set()

    action_kind = _weighted_choice(
        rng,
        [
            ("tap", cfg.tap_weight),
            ("swipe", cfg.swipe_weight),
            ("back", cfg.back_weight),
            ("home", cfg.home_weight),
            ("long_press", cfg.long_press_weight),
            ("double_tap", cfg.double_tap_weight),
        ],
    )

    if action_kind in ("back", "home"):
        action_name = "Back" if action_kind == "back" else "Home"
        return f"monkey: {action_name}", {"_metadata": "do", "action": action_name}

    if action_kind == "swipe":
        # Scroll mostly vertically with some jitter.
        if screen_width <= 0 or screen_height <= 0:
            return "monkey: Swipe", {"_metadata": "do", "action": "Swipe", "start": [500, 800], "end": [500, 250]}
        x = int(screen_width * (0.25 + 0.5 * rng.random()))
        y0 = int(screen_height * (0.70 + 0.15 * rng.random()))
        y1 = int(screen_height * (0.20 + 0.20 * rng.random()))
        start = abs_xy_to_rel_element(x, y0, width=screen_width, height=screen_height)
        end = abs_xy_to_rel_element(x, y1, width=screen_width, height=screen_height)
        return f"monkey: Swipe {start}->{end}", {"_metadata": "do", "action": "Swipe", "start": start, "end": end}

    # tap / long_press / double_tap: require an element (fallback to swipe).
    candidates: list[LayoutElement] = []
    for el in elements:
        b = el.bounds
        if not b:
            continue
        if b in recent_bounds:
            continue
        candidates.append(el)
    if not candidates:
        # Allow repeats if no fresh candidates.
        candidates = [el for el in elements if el.bounds]

    if not candidates:
        # No layout candidates at all.
        return pick_monkey_action(
            rng=rng,
            elements=[],
            screen_width=screen_width,
            screen_height=screen_height,
            cfg=MonkeyConfig(tap_weight=0.0, swipe_weight=1.0, back_weight=0.0, home_weight=0.0),
            recent_bounds=set(),
        )

    # Prefer deeper nodes and smaller areas.
    weights: list[float] = []
    for el in candidates:
        area = el.area or 1
        w = (1.0 + float(el.depth)) ** 2 / max(1.0, float(area) ** 0.35)
        weights.append(w)
    chosen = rng.choices(candidates, weights=weights, k=1)[0]
    b = chosen.bounds
    assert b is not None
    l, t, r, btm = b
    cx = int((l + r) / 2)
    cy = int((t + btm) / 2)
    element_rel = abs_xy_to_rel_element(cx, cy, width=screen_width, height=screen_height)
    recent_bounds.add(b)

    if action_kind == "long_press":
        return (
            f"monkey: Long Press {chosen.name} bounds={b}",
            {"_metadata": "do", "action": "Long Press", "element": element_rel},
        )
    if action_kind == "double_tap":
        return (
            f"monkey: Double Tap {chosen.name} bounds={b}",
            {"_metadata": "do", "action": "Double Tap", "element": element_rel},
        )
    return (
        f"monkey: Tap {chosen.name} bounds={b}",
        {"_metadata": "do", "action": "Tap", "element": element_rel},
    )

