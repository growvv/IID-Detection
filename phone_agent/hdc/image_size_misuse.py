"""Detect large-image-small-use issues for HarmonyOS Image components."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from typing import Any
from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from phone_agent.hdc.arkui_tree import ArkUIComponent, parse_arkui_tree
from phone_agent.hdc.hidumper import (
    dump_focused_window_tree,
    start_dump_focus_window_tree_to_device,
    wait_and_pull_device_file,
)


@dataclass(frozen=True)
class ImageSizeIssue:
    path: str
    node_id: int | str | None
    pixel_map_id: str | None
    bounds_rect: tuple[int, int, int, int] | None
    frame_size: tuple[int, int] | None
    rendered_size: tuple[int, int] | None
    frame_rect_str: str | None
    rendered_image_info_str: str | None
    rendered_byte_count: int | None
    node_attributes: dict[str, Any] | None
    ratio_x: float
    excess_mb: float
    raw_mb: float
    raw_bytes: int
    frame_bytes: int
    excess_bytes: int
    raw_bytes_source: str


@dataclass(frozen=True)
class ImageSizeAnalysis:
    ok: bool
    window_id: str | None
    total_images: int
    issues: list[ImageSizeIssue] = field(default_factory=list)
    total_excess_mb: float = 0.0
    skipped_duplicate_issues: int = 0
    error: str | None = None
    annotated_screenshot_base64: str | None = None
    dump_content: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _normalize_space(s: str) -> str:
    return " ".join(s.split()).strip()


def _parse_rendered_image_info_metrics(s: str) -> dict[str, int]:
    """
    Parse ints from RenderedImageInfo text, e.g.:
    "Width: 1216, Height: 2688, Row Stride: 4864, Row Bytes: 4864, Byte Count: 13074432"
    """
    import re

    out: dict[str, int] = {}
    patterns = {
        "width": r"Width:\s*(\d+)",
        "height": r"Height:\s*(\d+)",
        "row_stride": r"Row\s*Stride:\s*(\d+)",
        "row_bytes": r"Row\s*Bytes:\s*(\d+)",
        "byte_count": r"Byte\s*Count:\s*(\d+)",
    }
    for k, pat in patterns.items():
        m = re.search(pat, s)
        if not m:
            continue
        try:
            out[k] = int(m.group(1))
        except Exception:
            continue
    return out


def _iter_components(
    node: ArkUIComponent, path: str = ""
) -> list[tuple[str, ArkUIComponent]]:
    current_path = f"{path}/{node.name}" if path else node.name
    out: list[tuple[str, ArkUIComponent]] = [(current_path, node)]
    for child in node.children:
        out.extend(_iter_components(child, current_path))
    return out


def _bounds_rect_from_attrs(attrs: dict) -> tuple[int, int, int, int] | None:
    left = attrs.get("left")
    top = attrs.get("top")
    width = attrs.get("width")
    height = attrs.get("height")
    if left is None or top is None or width is None or height is None:
        return None
    try:
        left_i = int(left)
        top_i = int(top)
        width_i = int(width)
        height_i = int(height)
    except Exception:
        return None
    if width_i <= 0 or height_i <= 0:
        return None
    return (left_i, top_i, left_i + width_i, top_i + height_i)


def _load_font(size: int = 18) -> ImageFont.ImageFont:
    for candidate in (
        os.getenv("PHONE_AGENT_FONT"),
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Arial.ttf",
    ):
        if not candidate:
            continue
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def _annotate_screenshot(
    screenshot_base64: str, issues: list[ImageSizeIssue]
) -> str | None:
    if not issues:
        return None
    try:
        img = Image.open(BytesIO(base64.b64decode(screenshot_base64)))
        img = img.convert("RGB")
    except Exception:
        return None

    draw = ImageDraw.Draw(img)
    font = _load_font(18)

    for idx, issue in enumerate(issues, 1):
        if not issue.bounds_rect:
            continue
        x1, y1, x2, y2 = issue.bounds_rect
        x1 = max(0, min(x1, img.width - 1))
        y1 = max(0, min(y1, img.height - 1))
        x2 = max(1, min(x2, img.width))
        y2 = max(1, min(y2, img.height))
        if x2 <= x1 or y2 <= y1:
            continue

        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=3)
        label = f"#{idx} {issue.ratio_x:.2f}x +{issue.excess_mb:.2f}MB"
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = x1 + 4
        ty = max(0, y1 - th - 6)
        draw.rectangle([tx - 3, ty - 3, tx + tw + 3, ty + th + 3], fill=(255, 255, 255))
        draw.text((tx, ty), label, fill=(200, 0, 0), font=font)

    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def analyze_image_size_misuse(
    device_id: str | None,
    screenshot_base64: str,
    *,
    excess_mb_threshold: float = 0.1,
    max_issues: int = 20,
    hidumper_timeout_s: int = 60,
    include_dump: bool = False,
    seen_issue_keys: set[str] | None = None,
) -> ImageSizeAnalysis:
    """
    Run hidumper and find Image nodes where RenderedImageInfo is much larger than FrameRect.

    Rules (aligned with refs/image_size_analyse.md):
    - Compare RenderedImageInfo.Width/Height with FrameRect.width/height (area-based memory).
    - Compute memory as width * height * 4 bytes (RGBA).
    - Keep nodes with excess_memory > excess_mb_threshold.
    """
    try:
        dump = dump_focused_window_tree(device_id=device_id, timeout_s=hidumper_timeout_s)
    except subprocess.TimeoutExpired:
        return ImageSizeAnalysis(
            ok=False,
            window_id=None,
            total_images=0,
            issues=[],
            total_excess_mb=0.0,
            error=f"hidumper_timeout_{hidumper_timeout_s}s",
            annotated_screenshot_base64=None,
            dump_content=None,
        )
    except Exception as e:
        return ImageSizeAnalysis(
            ok=False,
            window_id=None,
            total_images=0,
            issues=[],
            total_excess_mb=0.0,
            error=f"hidumper_error:{type(e).__name__}:{e}",
            annotated_screenshot_base64=None,
            dump_content=None,
        )
    if not dump:
        return ImageSizeAnalysis(
            ok=False,
            window_id=None,
            total_images=0,
            issues=[],
            total_excess_mb=0.0,
            error="hidumper_dump_failed",
            annotated_screenshot_base64=None,
            dump_content=None,
        )

    return analyze_image_size_misuse_from_hidumper_text(
        screenshot_base64=screenshot_base64,
        dump_content=dump.content,
        window_id=dump.window_id,
        excess_mb_threshold=excess_mb_threshold,
        max_issues=max_issues,
        include_dump=include_dump,
        seen_issue_keys=seen_issue_keys,
    )


def analyze_image_size_misuse_from_hidumper_text(
    *,
    screenshot_base64: str,
    dump_content: str,
    window_id: str | None,
    excess_mb_threshold: float = 0.1,
    max_issues: int = 20,
    include_dump: bool = False,
    seen_issue_keys: set[str] | None = None,
) -> ImageSizeAnalysis:
    root = parse_arkui_tree(dump_content)
    if root is None:
        return ImageSizeAnalysis(
            ok=False,
            window_id=window_id,
            total_images=0,
            issues=[],
            total_excess_mb=0.0,
            skipped_duplicate_issues=0,
            error="arkui_tree_parse_failed",
            annotated_screenshot_base64=None,
            dump_content=dump_content if include_dump else None,
        )

    total_images = 0
    issues: list[ImageSizeIssue] = []
    skipped_duplicate_issues = 0

    for path, node in _iter_components(root):
        if node.name != "Image":
            continue
        total_images += 1

        attrs = node.attributes or {}
        frame_w = attrs.get("width")
        frame_h = attrs.get("height")
        rendered_w = attrs.get("renderedImageWidth")
        rendered_h = attrs.get("renderedImageHeight")
        rendered_byte_count = attrs.get("renderedImageByteCount")
        rendered_info_str = attrs.get("renderedImageInfoStr")
        frame_rect_str = attrs.get("frameRectStr")
        pixel_map_id = attrs.get("renderedImagePixelMapId")
        if not isinstance(pixel_map_id, str) or not pixel_map_id.strip():
            pixel_map_id = None
        else:
            pixel_map_id = pixel_map_id.strip()
        if not all(isinstance(v, int) for v in (frame_w, frame_h, rendered_w, rendered_h)):
            continue
        if frame_w <= 0 or frame_h <= 0 or rendered_w <= 0 or rendered_h <= 0:
            continue

        frame_area = frame_w * frame_h
        raw_area = rendered_w * rendered_h
        frame_bytes = frame_area * 4

        raw_bytes_source = "area_rgba"
        raw_bytes = raw_area * 4
        if isinstance(rendered_byte_count, int) and rendered_byte_count > 0:
            raw_bytes = rendered_byte_count
            raw_bytes_source = "byte_count"

        if raw_bytes <= frame_bytes:
            continue

        excess_bytes = raw_bytes - frame_bytes
        excess_mb = excess_bytes / (1024 * 1024)
        if excess_mb <= excess_mb_threshold:
            continue

        dedup_keys: list[str] = []
        if pixel_map_id:
            dedup_keys.append(f"pm:{pixel_map_id}")

        rendered_sig: str | None = None
        if isinstance(frame_rect_str, str) and isinstance(rendered_info_str, str):
            metrics = _parse_rendered_image_info_metrics(rendered_info_str)
            required = ("width", "height", "row_stride", "row_bytes", "byte_count")
            if all(isinstance(metrics.get(k), int) and int(metrics.get(k) or 0) > 0 for k in required):
                rendered_sig = (
                    f"frame={_normalize_space(frame_rect_str)}"
                    f"|w={metrics['width']}"
                    f"|h={metrics['height']}"
                    f"|rs={metrics['row_stride']}"
                    f"|rb={metrics['row_bytes']}"
                    f"|bc={metrics['byte_count']}"
                )
        if rendered_sig:
            dedup_keys.append(f"sig:{rendered_sig}")

        if dedup_keys and seen_issue_keys is not None:
            if any(k in seen_issue_keys for k in dedup_keys):
                skipped_duplicate_issues += 1
                continue
            for k in dedup_keys:
                seen_issue_keys.add(k)

        ratio_x = (raw_bytes / frame_bytes) if frame_bytes else 0.0
        raw_mb = raw_bytes / (1024 * 1024)
        issues.append(
            ImageSizeIssue(
                path=path,
                node_id=attrs.get("id"),
                pixel_map_id=pixel_map_id,
                bounds_rect=_bounds_rect_from_attrs(attrs),
                frame_size=(frame_w, frame_h),
                rendered_size=(rendered_w, rendered_h),
                frame_rect_str=frame_rect_str if isinstance(frame_rect_str, str) else None,
                rendered_image_info_str=rendered_info_str if isinstance(rendered_info_str, str) else None,
                rendered_byte_count=rendered_byte_count if isinstance(rendered_byte_count, int) else None,
                node_attributes=dict(attrs),
                ratio_x=ratio_x,
                excess_mb=excess_mb,
                raw_mb=raw_mb,
                raw_bytes=raw_bytes,
                frame_bytes=frame_bytes,
                excess_bytes=excess_bytes,
                raw_bytes_source=raw_bytes_source,
            )
        )

    issues.sort(key=lambda x: x.excess_mb, reverse=True)
    issues = issues[: max(1, max_issues)]

    total_excess_mb = round(sum(i.excess_mb for i in issues), 3)
    annotated = _annotate_screenshot(screenshot_base64, issues)

    return ImageSizeAnalysis(
        ok=True,
        window_id=window_id,
        total_images=total_images,
        issues=issues,
        total_excess_mb=total_excess_mb,
        skipped_duplicate_issues=skipped_duplicate_issues,
        error=None,
        annotated_screenshot_base64=annotated,
        dump_content=dump_content if include_dump else None,
    )


def analyze_image_size_misuse_and_write_files(
    *,
    device_id: str | None,
    screenshot_base64: str | None = None,
    screenshot_path: Path | None = None,
    analysis_path: Path | None,
    marked_screenshot_path: Path | None,
    dump_path: Path | None = None,
    issues_path: Path | None = None,
    excess_mb_threshold: float = 0.1,
    max_issues: int = 20,
    hidumper_timeout_s: int = 60,
    seen_issue_keys: set[str] | None = None,
    remote_dump_dir: str | None = None,
    remote_name_prefix: str | None = None,
) -> dict[str, object]:
    """
    Convenience wrapper for batch runs:
    - runs the analysis
    - writes JSON + marked screenshot (if available)
    - returns a small summary dict for step events
    """
    if screenshot_base64 is None and screenshot_path is not None:
        try:
            screenshot_base64 = base64.b64encode(screenshot_path.read_bytes()).decode("utf-8")
        except Exception:
            screenshot_base64 = None

    if not screenshot_base64:
        payload = {
            "ok": False,
            "window_id": None,
            "total_images": 0,
            "issues": [],
            "total_excess_mb": 0.0,
            "error": "missing_screenshot",
            "issues_count": 0,
            "excess_mb_threshold": excess_mb_threshold,
            "max_issues": max_issues,
            "hidumper_timeout_s": hidumper_timeout_s,
        }
        out: dict[str, object] = {
            "ok": False,
            "window_id": None,
            "total_images": 0,
            "issues_count": 0,
            "total_excess_mb": 0.0,
            "error": payload["error"],
            "excess_mb_threshold": excess_mb_threshold,
        }
        if analysis_path:
            try:
                analysis_path.parent.mkdir(parents=True, exist_ok=True)
                analysis_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                out["analysis_file"] = analysis_path.name
            except Exception:
                pass
        if issues_path:
            try:
                issues_path.parent.mkdir(parents=True, exist_ok=True)
                issues_path.write_text("[]\n", encoding="utf-8")
                out["issues_file"] = issues_path.name
            except Exception:
                pass
        return out

    try:
        timings: dict[str, object] = {}
        analysis: ImageSizeAnalysis
        if remote_dump_dir and dump_path:
            t0 = time.time()
            hidumper_details: dict[str, object] = {}
            started = start_dump_focus_window_tree_to_device(
                device_id=device_id,
                remote_dir=remote_dump_dir,
                name_prefix=remote_name_prefix or dump_path.stem,
                timeout_s=max(10, int(hidumper_timeout_s)),
                details=hidumper_details,
            )
            timings["hidumper_run_s"] = round(time.time() - t0, 3)
            timings["hidumper_details"] = hidumper_details
            if not started:
                detail_err = None
                try:
                    detail_err = hidumper_details.get("error") if isinstance(hidumper_details, dict) else None
                except Exception:
                    detail_err = None
                analysis = ImageSizeAnalysis(
                    ok=False,
                    window_id=None,
                    total_images=0,
                    issues=[],
                    total_excess_mb=0.0,
                    skipped_duplicate_issues=0,
                    error=f"hidumper_start_failed:{detail_err}" if detail_err else "hidumper_start_failed",
                    annotated_screenshot_base64=None,
                    dump_content=None,
                )
            else:
                window_id, remote_final = started
                dump_path.parent.mkdir(parents=True, exist_ok=True)
                local_zip_path = dump_path.with_suffix(".zip")
                t1 = time.time()
                recv_details: dict[str, object] = {}
                ok = wait_and_pull_device_file(
                    device_id=device_id,
                    remote_path=remote_final,
                    local_path=str(local_zip_path),
                    timeout_s=int(hidumper_timeout_s),
                    skip_stat=True,
                    details=recv_details,
                )
                timings["hidumper_pull_s"] = round(time.time() - t1, 3)
                timings["hidumper_recv"] = recv_details
                if not ok or not local_zip_path.exists():
                    recv_err = None
                    try:
                        recv_err = recv_details.get("error") if isinstance(recv_details, dict) else None
                    except Exception:
                        recv_err = None
                    analysis = ImageSizeAnalysis(
                        ok=False,
                        window_id=window_id,
                        total_images=0,
                        issues=[],
                        total_excess_mb=0.0,
                        skipped_duplicate_issues=0,
                        error=(
                            f"hidumper_pull_failed_{hidumper_timeout_s}s:{recv_err}"
                            if recv_err
                            else f"hidumper_pull_failed_{hidumper_timeout_s}s"
                        ),
                        annotated_screenshot_base64=None,
                        dump_content=None,
                    )
                else:
                    try:
                        import zipfile

                        t2 = time.time()
                        with zipfile.ZipFile(local_zip_path, "r") as zf:
                            name = "log.txt" if "log.txt" in zf.namelist() else zf.namelist()[0]
                            raw = zf.read(name)
                        dump_path.write_bytes(raw)
                        timings["hidumper_extract_s"] = round(time.time() - t2, 3)
                        try:
                            local_zip_path.unlink(missing_ok=True)  # type: ignore[arg-type]
                        except Exception:
                            pass
                    except Exception:
                        analysis = ImageSizeAnalysis(
                            ok=False,
                            window_id=window_id,
                            total_images=0,
                            issues=[],
                            total_excess_mb=0.0,
                            skipped_duplicate_issues=0,
                            error="hidumper_zip_extract_failed",
                            annotated_screenshot_base64=None,
                            dump_content=None,
                        )
                        dump_text = None
                    else:
                        t3 = time.time()
                        dump_text = dump_path.read_text(encoding="utf-8", errors="ignore")
                        timings["hidumper_read_s"] = round(time.time() - t3, 3)
                    if dump_text is None:
                        pass
                    else:
                        t4 = time.time()
                        analysis = analyze_image_size_misuse_from_hidumper_text(
                            screenshot_base64=screenshot_base64,
                            dump_content=dump_text,
                            window_id=window_id,
                            excess_mb_threshold=excess_mb_threshold,
                            max_issues=max_issues,
                            include_dump=False,
                            seen_issue_keys=seen_issue_keys,
                        )
                        timings["analyze_s"] = round(time.time() - t4, 3)
        else:
            t4 = time.time()
            analysis = analyze_image_size_misuse(
                device_id=device_id,
                screenshot_base64=screenshot_base64,
                excess_mb_threshold=excess_mb_threshold,
                max_issues=max_issues,
                hidumper_timeout_s=hidumper_timeout_s,
                include_dump=bool(dump_path),
                seen_issue_keys=seen_issue_keys,
            )
            timings["analyze_s"] = round(time.time() - t4, 3)
    except Exception as e:
        payload = {
            "ok": False,
            "window_id": None,
            "total_images": 0,
            "issues": [],
            "total_excess_mb": 0.0,
            "error": f"analyze_exception:{type(e).__name__}:{e}",
            "issues_count": 0,
            "excess_mb_threshold": excess_mb_threshold,
            "max_issues": max_issues,
            "hidumper_timeout_s": hidumper_timeout_s,
        }
        out: dict[str, object] = {
            "ok": False,
            "window_id": None,
            "total_images": 0,
            "issues_count": 0,
            "total_excess_mb": 0.0,
            "error": payload["error"],
            "excess_mb_threshold": excess_mb_threshold,
        }
        if analysis_path:
            try:
                analysis_path.parent.mkdir(parents=True, exist_ok=True)
                analysis_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                out["analysis_file"] = analysis_path.name
            except Exception:
                pass
        if issues_path:
            try:
                issues_path.parent.mkdir(parents=True, exist_ok=True)
                issues_path.write_text("[]\n", encoding="utf-8")
                out["issues_file"] = issues_path.name
            except Exception:
                pass
        return out
    payload = analysis.to_dict()
    annotated_b64 = payload.pop("annotated_screenshot_base64", None)
    dump_content = payload.pop("dump_content", None)
    issues_payload = payload.pop("issues", None)
    payload["issues_count"] = len(analysis.issues)
    payload["excess_mb_threshold"] = excess_mb_threshold
    payload["max_issues"] = max_issues
    payload["hidumper_timeout_s"] = hidumper_timeout_s

    out: dict[str, object] = {
        "ok": analysis.ok,
        "window_id": analysis.window_id,
        "total_images": analysis.total_images,
        "issues_count": len(analysis.issues),
        "total_excess_mb": analysis.total_excess_mb,
        "skipped_duplicate_issues": analysis.skipped_duplicate_issues,
        "error": analysis.error,
        "excess_mb_threshold": excess_mb_threshold,
    }
    try:
        out["timings_s"] = timings
    except Exception:
        pass

    if dump_path and isinstance(dump_content, str) and dump_content:
        try:
            dump_path.parent.mkdir(parents=True, exist_ok=True)
            dump_path.write_text(dump_content, encoding="utf-8")
            out["dump_file"] = dump_path.name
        except Exception as e:
            out["dump_write_error"] = str(e)
    elif dump_path and dump_path.exists():
        out["dump_file"] = dump_path.name

    if issues_path and isinstance(issues_payload, list):
        try:
            issues_path.parent.mkdir(parents=True, exist_ok=True)
            issues_path.write_text(
                json.dumps(issues_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            out["issues_file"] = issues_path.name
            out["issues_preview"] = [
                {
                    "node_id": (it.get("node_id") if isinstance(it, dict) else None),
                    "pixel_map_id": (it.get("pixel_map_id") if isinstance(it, dict) else None),
                    "frame_rect_str": (it.get("frame_rect_str") if isinstance(it, dict) else None),
                    "ratio_x": (it.get("ratio_x") if isinstance(it, dict) else None),
                    "excess_mb": (it.get("excess_mb") if isinstance(it, dict) else None),
                    "bounds_rect": (it.get("bounds_rect") if isinstance(it, dict) else None),
                }
                for it in issues_payload[:3]
                if isinstance(it, dict)
            ]
        except Exception as e:
            out["issues_write_error"] = str(e)

    if analysis_path:
        try:
            analysis_path.parent.mkdir(parents=True, exist_ok=True)
            if issues_path:
                payload["issues_file"] = issues_path.name
            if dump_path:
                payload["dump_file"] = dump_path.name
            if marked_screenshot_path:
                payload["marked_screenshot_file"] = marked_screenshot_path.name
            analysis_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            out["analysis_file"] = analysis_path.name
        except Exception as e:
            out["analysis_write_error"] = str(e)

    if marked_screenshot_path and annotated_b64:
        try:
            marked_screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            marked_screenshot_path.write_bytes(
                base64.b64decode(annotated_b64)
            )
            out["marked_screenshot_file"] = marked_screenshot_path.name
        except Exception as e:
            out["marked_screenshot_error"] = str(e)

    return out
