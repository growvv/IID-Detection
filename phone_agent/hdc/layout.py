"""Best-effort layout dump parsing for HarmonyOS hidumper output.

This is intentionally heuristic: it extracts bounds for ArkUI nodes from
`hidumper -s WindowManagerService -a "-w <id> -d default"` output so higher-level
tools can do random exploration ("monkey") without a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from phone_agent.hdc.hidumper import dump_focused_window_tree


_COMPONENT_RE = re.compile(r"^(\s*)\|->\s*([A-Za-z_]\w*)")
_TOP_LEFT_RE = re.compile(r"top:\s*([\d.-]+)\s+left:\s*([\d.-]+)")
_FRAME_RECT_RE = re.compile(
    r"RectT\s*\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)\s*-\s*\[\s*([\d.-]+)\s*x\s*([\d.-]+)\s*\]"
)


@dataclass
class LayoutElement:
    idx: int
    name: str
    depth: int
    parent_idx: int | None
    attributes: dict[str, Any] = field(default_factory=dict)
    children: list[int] = field(default_factory=list)

    @property
    def bounds(self) -> tuple[int, int, int, int] | None:
        left = self.attributes.get("left")
        top = self.attributes.get("top")
        width = self.attributes.get("width")
        height = self.attributes.get("height")
        if not all(isinstance(v, int) for v in (left, top, width, height)):
            return None
        return (left, top, left + width, top + height)

    @property
    def area(self) -> int | None:
        b = self.bounds
        if not b:
            return None
        return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def parse_hidumper_layout(content: str) -> list[LayoutElement]:
    """Parse hidumper text and extract a flat list of elements with bounds."""
    lines = (content or "").splitlines()
    elements: list[LayoutElement] = []
    stack: list[int] = []  # indexes into `elements`
    current_idx: int | None = None

    def _depth_from_indent(indent: str) -> int:
        # Empirically: each 2 spaces increases depth by 1; root node depth = 1.
        return len(indent) // 2 + 1

    for raw in lines:
        line = raw.rstrip("\n").rstrip()
        if not line:
            continue

        m = _COMPONENT_RE.match(line)
        if m:
            indent = m.group(1)
            name = m.group(2)
            depth = _depth_from_indent(indent)

            while stack and elements[stack[-1]].depth >= depth:
                stack.pop()
            parent_idx = stack[-1] if stack else None

            idx = len(elements)
            el = LayoutElement(idx=idx, name=name, depth=depth, parent_idx=parent_idx)
            elements.append(el)
            if parent_idx is not None:
                elements[parent_idx].children.append(idx)
            stack.append(idx)
            current_idx = idx
            continue

        if current_idx is None:
            continue

        clean = line.strip().lstrip("|").strip()

        top_left = _TOP_LEFT_RE.search(clean)
        if top_left:
            try:
                elements[current_idx].attributes["top"] = int(float(top_left.group(1)))
                elements[current_idx].attributes["left"] = int(float(top_left.group(2)))
            except Exception:
                pass
            continue

        if clean.startswith("FrameRect:"):
            # Example: FrameRect: RectT (0.00, 0.00) - [1216.00 x 2688.00]
            m2 = _FRAME_RECT_RE.search(clean)
            if m2:
                try:
                    elements[current_idx].attributes["width"] = int(float(m2.group(3)))
                    elements[current_idx].attributes["height"] = int(float(m2.group(4)))
                    elements[current_idx].attributes["frameRectStr"] = clean.split(":", 1)[1].strip()
                except Exception:
                    pass
            continue

        if ":" in clean:
            # Keep a small subset of fields helpful for debugging/selection.
            key, value = clean.split(":", 1)
            key = key.strip()
            value = value.strip().strip('"')
            if key in ("ComponentName", "AccessibilityText", "Text", "Content"):
                if value:
                    elements[current_idx].attributes[key] = value

    return elements


def dump_focused_layout_elements(
    *, device_id: str | None, timeout_s: int = 30
) -> tuple[str | None, list[LayoutElement]]:
    """Dump focus window hidumper text and parse into layout elements."""
    dump = dump_focused_window_tree(device_id=device_id, timeout_s=int(timeout_s))
    if not dump or not dump.content:
        return None, []
    return dump.content, parse_hidumper_layout(dump.content)


def filter_actionable_elements(
    elements: list[LayoutElement],
    *,
    screen_width: int,
    screen_height: int,
    min_size_px: int = 24,
    min_area_px2: int = 24 * 24,
    max_cover_ratio: float = 0.60,
    prefer_leaf: bool = True,
) -> list[LayoutElement]:
    """Heuristically pick 'actionable' elements based on bounds."""
    if screen_width <= 0 or screen_height <= 0:
        return []
    max_area = int(screen_width * screen_height * max(0.01, min(max_cover_ratio, 1.0)))

    out: list[LayoutElement] = []
    for el in elements:
        b = el.bounds
        if not b:
            continue
        l, t, r, btm = b
        w = r - l
        h = btm - t
        if w < min_size_px or h < min_size_px:
            continue
        area = w * h
        if area < min_area_px2 or area > max_area:
            continue
        # Must be (mostly) on screen.
        if r <= 0 or btm <= 0 or l >= screen_width or t >= screen_height:
            continue
        if prefer_leaf and el.children:
            continue
        out.append(el)

    # If leaf-only is too strict, fall back to non-leaf candidates.
    if prefer_leaf and not out:
        return filter_actionable_elements(
            elements,
            screen_width=screen_width,
            screen_height=screen_height,
            min_size_px=min_size_px,
            min_area_px2=min_area_px2,
            max_cover_ratio=max_cover_ratio,
            prefer_leaf=False,
        )

    return out

