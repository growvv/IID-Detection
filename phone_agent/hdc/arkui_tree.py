"""Parse hidumper WindowManagerService '-default' output into a component tree."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ArkUIComponent:
    name: str
    depth: int
    attributes: dict[str, Any] = field(default_factory=dict)
    children: list["ArkUIComponent"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "depth": self.depth,
            "attributes": self.attributes,
            "children": [c.to_dict() for c in self.children],
        }


_COMPONENT_RE = re.compile(r"^(\s*)\|->\s*([A-Za-z_]\w*)")
_TOP_LEFT_RE = re.compile(r"top:\s*([\d.-]+)\s+left:\s*([\d.-]+)")
_FRAME_RECT_RE = re.compile(
    r"RectT\s*\(\s*([\d.-]+)\s*,\s*([\d.-]+)\s*\)\s*-\s*\[\s*([\d.-]+)\s*x\s*([\d.-]+)\s*\]"
)
_PIXEL_MAP_ID_RE = re.compile(r"Pixel\s*Map\s*ID:\s*(0x[0-9a-fA-F]+)")


def _parse_rendered_image_info_size(value: str) -> tuple[int, int] | None:
    width_match = re.search(r"Width:\s*(\d+)", value)
    height_match = re.search(r"Height:\s*(\d+)", value)
    if not width_match or not height_match:
        return None
    return int(width_match.group(1)), int(height_match.group(1))


def _parse_rendered_image_info_byte_count(value: str) -> int | None:
    for pattern in (r"Byte Count:\s*(\d+)", r"ByteCount:\s*(\d+)"):
        m = re.search(pattern, value)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                return None
    return None


def _parse_rendered_image_info_pixel_map_id(value: str) -> str | None:
    m = _PIXEL_MAP_ID_RE.search(value)
    if not m:
        return None
    return m.group(1)


def _parse_frame_rect_size(value: str) -> tuple[int, int] | None:
    m = _FRAME_RECT_RE.search(value)
    if not m:
        return None
    width = int(float(m.group(3)))
    height = int(float(m.group(4)))
    return width, height


def parse_arkui_tree(content: str) -> ArkUIComponent | None:
    """
    Parse an ArkUI component tree from hidumper output.

    The parser is intentionally focused on:
    - component hierarchy (lines with '|->')
    - Image-related attributes: ID, FrameRect, RenderedImageInfo, top/left
    """
    lines = content.splitlines()
    root: ArkUIComponent | None = None
    stack: list[ArkUIComponent] = []
    current: ArkUIComponent | None = None

    i = 0
    while i < len(lines):
        raw = lines[i].rstrip("\n")
        line = raw.rstrip()
        if not line:
            i += 1
            continue

        m = _COMPONENT_RE.match(line)
        if m:
            indent = m.group(1)
            name = m.group(2)
            depth = len(indent) // 2 + 1
            node = ArkUIComponent(name=name, depth=depth, attributes={"type": name})

            while stack and stack[-1].depth >= depth:
                stack.pop()
            if stack:
                stack[-1].children.append(node)
            else:
                root = node
            stack.append(node)
            current = node
            i += 1
            continue

        if current is None:
            i += 1
            continue

        clean = line.strip().lstrip("|").strip()

        # Handle special blocks.
        if "------------start print" in clean:
            block_type = clean.split("------------start print", 1)[1].strip() or "unknown"
            if block_type == "rsNode":
                # rsNode is typically a single-line dump without a matching end marker.
                if i + 1 < len(lines):
                    rs_line = lines[i + 1].rstrip().strip().lstrip("|").strip()
                    if rs_line:
                        current.attributes["rsNode"] = rs_line
                i += 2
                continue

            # For other blocks (e.g. dragInfo), try to skip to the corresponding end marker.
            i += 1
            while i < len(lines):
                end_line = lines[i].rstrip()
                if "|->" in end_line:
                    i -= 1
                    break
                if "------------end print" in end_line and block_type in end_line:
                    break
                i += 1
            i += 1
            continue

        top_left = _TOP_LEFT_RE.search(clean)
        if top_left:
            current.attributes["top"] = int(float(top_left.group(1)))
            current.attributes["left"] = int(float(top_left.group(2)))
            i += 1
            continue

        if ":" in clean:
            key, value = clean.split(":", 1)
            key = key.strip()
            value = value.strip().strip('"')

            if key == "ID":
                try:
                    current.attributes["id"] = int(value)
                except Exception:
                    current.attributes["id"] = value
            elif key == "FrameRect":
                size = _parse_frame_rect_size(value)
                if size:
                    current.attributes["width"], current.attributes["height"] = size
                    current.attributes["frameRectStr"] = value
            elif key == "RenderedImageInfo":
                size = _parse_rendered_image_info_size(value)
                if size:
                    current.attributes["renderedImageWidth"] = size[0]
                    current.attributes["renderedImageHeight"] = size[1]
                    current.attributes["renderedImageInfoStr"] = value
                byte_count = _parse_rendered_image_info_byte_count(value)
                if byte_count is not None:
                    current.attributes["renderedImageByteCount"] = byte_count
                pixel_map_id = _parse_rendered_image_info_pixel_map_id(value)
                if pixel_map_id:
                    current.attributes["renderedImagePixelMapId"] = pixel_map_id

        i += 1

    return root
