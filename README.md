# Inefficient Image Display (Oversized Bitmap) Detection for HarmonyOS

This repo contains a PhoneAgent-style UI automation loop (HarmonyOS via **HDC**) plus an offline detector for **Inefficient Image Display** issues in ArkUI `Image` components.

The detector targets the classic **large-image-small-use** pattern: the bitmap is decoded/rendered at a much larger size than it is actually displayed, causing unnecessary memory usage.

## How the detector works

### 1) Capture the target UI (pre-action)
For each step, we take a screenshot and analyze the **current focused window** (i.e., the UI *before* the next action is executed).

### 2) Dump the focused window tree via `hidumper`
We use `WindowManagerService` to find the **focus window id**, then dump the ArkUI component tree.

To improve reliability on devices where redirecting stdout may produce empty/truncated files, we prefer `--zip` and pull the generated zip back to host via `hdc file recv`.

Implementation: `phone_agent/hdc/hidumper.py`

### 3) Parse ArkUI and extract `Image` nodes
We parse the `-default` dump and extract, per `Image` node:
- `FrameRect` (display size: width/height)
- `RenderedImageInfo` (decoded/rendered size, `Byte Count`, `Pixel Map ID`)
- `top/left` (used to draw bounding boxes on the screenshot)

Implementation: `phone_agent/hdc/arkui_tree.py`

### 4) Compute memory waste and report issues
We estimate memory usage in bytes:

- `frame_bytes = frame_w * frame_h * 4`
- `raw_bytes = RenderedImageInfo.Byte Count` (preferred), otherwise `rendered_w * rendered_h * 4`
- `excess_bytes = raw_bytes - frame_bytes`
- `excess_mb = excess_bytes / 1024 / 1024`
- `ratio_x = raw_bytes / frame_bytes`

An issue is reported when:
- `raw_bytes > frame_bytes`, and
- `excess_mb > excess_mb_threshold` (default: `0.1` MB)

Issues are sorted by `excess_mb` (descending) and truncated to `max_issues` (default: `20`).

Implementation: `phone_agent/hdc/image_size_misuse.py`

### 5) De-duplicate across steps/tasks
To avoid repeatedly reporting the same underlying image, we de-duplicate using:
- `pm:<PixelMapId>` when available, otherwise
- `sig:<frameRect + rendered metrics>` (Width/Height/RowStride/RowBytes/ByteCount)

This de-dup set can be shared across steps and even across tasks of the same app (bundle).

## Artifacts (run directory)

When a run directory is enabled (with a `files/` folder), each step may produce:
- `files/step-XXXX.image_size.json`: per-step summary (pointers + totals)
- `files/step-XXXX.image_issues.json`: full list of issues for that step
- `files/step-XXXX.hidumper.txt`: hidumper dump text
- `files/step-XXXX.annotated.png`: screenshot with red boxes + `ratio_x` / `excess_mb` labels

Run-level aggregates (used by the Web UI/batch runner):
- `image_size_summary.json`
- `image_size_all_issues.json`
- `files/image_size_seen.json`

## Usage

### Prerequisites
- Python 3.10+
- A HarmonyOS device connected via HDC (`hdc` available in PATH)

Install dependencies:

```bash
pip install -r requirements.txt
```

Note: the automation runners are model-driven by default. Configure your OpenAI-compatible backend via `.env` or env vars (e.g. `PHONE_AGENT_BASE_URL`, `PHONE_AGENT_API_KEY`, `PHONE_AGENT_MODEL`). If you only want to exercise the hidumper + image-size analysis path, consider `--mode monkey` (no model call).

### Single run (NDJSON stream for Web UI)
`scripts/web_run_task.py` streams step events to stdout (NDJSON). Pass `--run-dir` to persist image-size artifacts.

```bash
python scripts/web_run_task.py --device-type hdc --task "Open the app and browse the home page" --run-dir docs/deploy/web_runs/demo_run --image-size-analyze
```

### Batch testing
The batch runner saves step screenshots and per-step artifacts under `docs/deploy/web_runs/`.

```bash
python scripts/batch_harmony_app_tester.py --image-size-analyze --image-size-excess-mb 0.1 --image-size-max-issues 20 --image-size-hidumper-timeout-s 60
```

## Configuration
- `--image-size-excess-mb` / `PHONE_AGENT_IMAGE_SIZE_EXCESS_MB`
- `--image-size-max-issues` / `PHONE_AGENT_IMAGE_SIZE_MAX_ISSUES`
- `--image-size-hidumper-timeout-s` / `PHONE_AGENT_IMAGE_SIZE_HIDUMPER_TIMEOUT_S`
- `--image-size-analyze` / `--no-image-size-analyze` / `PHONE_AGENT_IMAGE_SIZE_ANALYZE`
- `PHONE_AGENT_FONT` (optional; used for annotation text)

## Notes
- Memory estimation assumes RGBA (`4 bytes/pixel`); `Byte Count` is used when available.
- Only the **focused window** is analyzed (to avoid mixing overlays/background windows).
- The detector is currently implemented for HarmonyOS/HDC flows.
