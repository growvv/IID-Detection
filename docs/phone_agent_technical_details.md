# Phone Agent 技术实现细节文档

本文档针对顶级会议论文（ICSE/ASE/ISSTA）的深度要求，详细描述 Phone Agent 系统的算法细节、技术参数、Prompt 策略和底层工程实现。

---

## 1. Subsystem A: Scenario Synthesizer (场景合成器)

### 1.1 拓扑发现 (Topology Discovery)

#### Lightweight Crawler 策略

**实现文件**: `phone_agent/traversal_modes.py`

Crawler 采用**基于控件树的加权随机选择策略**，而非简单的随机乱点或纯 DFS/BFS。

```python
# phone_agent/traversal_modes.py:107-201
def pick_monkey_action(
    *,
    rng: random.Random,
    elements: list[LayoutElement],
    screen_width: int,
    screen_height: int,
    cfg: MonkeyConfig = MonkeyConfig(),
    recent_bounds: set[tuple[int, int, int, int]] | None = None,
) -> tuple[str, dict[str, Any]]:
```

**核心策略**:

1. **操作类型加权选择** (`MonkeyConfig`):
   ```python
   @dataclass(frozen=True)
   class MonkeyConfig:
       tap_weight: float = 0.65      # 点击权重 65%
       swipe_weight: float = 0.20    # 滑动权重 20%
       back_weight: float = 0.10     # 返回权重 10%
       home_weight: float = 0.05     # 主页权重 5%
       long_press_weight: float = 0.0
       double_tap_weight: float = 0.0
       min_size_px: int = 24         # 最小控件尺寸
       max_cover_ratio: float = 0.60 # 最大覆盖比例
   ```

2. **元素选择算法** - 偏好深层节点和小面积控件:
   ```python
   # phone_agent/traversal_modes.py:173-179
   weights: list[float] = []
   for el in candidates:
       area = el.area or 1
       # 权重公式: (1 + depth)^2 / area^0.35
       w = (1.0 + float(el.depth)) ** 2 / max(1.0, float(area) ** 0.35)
       weights.append(w)
   chosen = rng.choices(candidates, weights=weights, k=1)[0]
   ```

3. **去重机制** - 避免重复点击同一控件:
   ```python
   recent_bounds: set[tuple[int, int, int, int]] = set()
   # 跳过最近点击过的控件
   for el in elements:
       if el.bounds in recent_bounds:
           continue
       candidates.append(el)
   ```

#### 运行时长/终止条件

- **步数限制**: 由 `AgentConfig.max_steps` 控制，默认 100 步
- **无固定时间限制**: 以步数为准，每步包含截图、模型推理、操作执行
- **提前终止条件**:
  - 模型返回 `finish(message=...)` 操作
  - 遇到敏感屏幕 (`is_sensitive=True`)
  - 模型推理超时 (默认 120s)

### 1.2 语义聚类 (Semantic Clustering)

**当前状态**: 未实现

代码库中未发现专门的语义聚类模块。`Note` 和 `Call_API` 操作目前是占位符:

```python
# phone_agent/actions/handler.py:241-251
def _handle_note(self, action: dict, width: int, height: int) -> ActionResult:
    """Handle note action (placeholder for content recording)."""
    return ActionResult(True, False)

def _handle_call_api(self, action: dict, width: int, height: int) -> ActionResult:
    """Handle API call action (placeholder for summarization)."""
    return ActionResult(True, False)
```

### 1.3 任务生成 (Mission Planning)

#### Prompt 模板

**实现文件**: `scripts/batch_harmony_app_tester.py:370-500`

任务生成采用**分类模板 + 通用约束**的方式:

```python
def generate_tasks(bundle: str) -> list[str]:
    category = categorize_bundle(bundle)  # 自动分类: ecommerce, finance, life, travel...

    base_guard = (
        f"你正在测试鸿蒙应用（bundleName: {bundle}），应用已通过 bundle 启动。"
        "请尽量探索不同页面/功能，但避免登录、支付、下单、转账、发帖/评论发布等不可逆操作。"
        "如遇到登录/授权/定位/通知权限弹窗，优先选择取消/暂不/稍后/返回。"
        "不要打开其他应用。任务："
    )
```

**分类任务示例** (电商类):
```python
if category == "ecommerce":
    core = [
        "浏览首页，切换至少 3 个 Tab/频道，随机打开 2 个商品/内容详情后返回。",
        "使用搜索功能搜索"蓝牙耳机"，在结果页尝试筛选/排序，打开一个商品详情并查看图片/详情区域。",
        "进入分类/频道页，选择一个类目进入列表，滑动浏览两屏并打开一个详情后返回。",
        # ... 共 10 个任务
    ]
```

#### 正交性保证

- **无显式去重**: 依赖模型推理能力避免重复
- **分类覆盖**: 每个应用类别有 10 个预定义任务，覆盖不同功能入口
- **随机种子**: 使用 `stable_int_seed()` 生成确定性随机种子
  ```python
  def stable_int_seed(*parts: str) -> int:
      h = hashlib.sha1()
      for p in parts:
          h.update((p or "").encode("utf-8", errors="ignore"))
          h.update(b"\0")
      return int.from_bytes(h.digest()[:4], "big", signed=False)
  ```

---

## 2. Subsystem A: VLM Navigator (VLM 导航器)

### 2.1 视觉感知 (Visual Perception)

#### Set-of-Marks (SoM) 实现

**实现文件**: `phone_agent/hdc/image_size_misuse.py:136-173`

**方案: 控件树坐标标注** (非视觉检测)

```python
def _annotate_screenshot(
    screenshot_base64: str, issues: list[ImageSizeIssue]
) -> str | None:
    img = Image.open(BytesIO(base64.b64decode(screenshot_base64)))
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img)
    font = _load_font(18)

    for idx, issue in enumerate(issues, 1):
        if not issue.bounds_rect:
            continue
        x1, y1, x2, y2 = issue.bounds_rect  # 来自控件树坐标

        # 绘制红色边框
        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=3)

        # 绘制标签: #{idx} {ratio}x +{excess_mb}MB
        label = f"#{idx} {issue.ratio_x:.2f}x +{issue.excess_mb:.2f}MB"
        draw.text((tx, ty), label, fill=(200, 0, 0), font=font)
```

**坐标来源** - 从 hidumper 控件树提取:
```python
# phone_agent/hdc/image_size_misuse.py:102-118
def _bounds_rect_from_attrs(attrs: dict) -> tuple[int, int, int, int] | None:
    left = attrs.get("left")
    top = attrs.get("top")
    width = attrs.get("width")
    height = attrs.get("height")
    # 返回 (left, top, left + width, top + height)
    return (left_i, top_i, left_i + width_i, top_i + height_i)
```

### 2.2 决策逻辑 (Intent-Driven Decision)

#### Prompt 上下文

**历史操作记录**: 包含在上下文中，用于防止死循环

```python
# phone_agent/agent.py:219-223
# 每步执行后，将模型响应加入上下文
self._context.append(
    MessageBuilder.create_assistant_message(
        f"<think>{response.thinking}</think><answer>{response.action}</answer>"
    )
)
```

**上下文结构**:
```
_context = [
    {system_prompt},                    # 系统提示 (含 18 条规则)
    {user: task + screenshot1},         # 第1步: 任务 + 截图
    {assistant: think + action},        # 第1步: 模型响应
    {user: screen_info + screenshot2},  # 第2步: 屏幕信息 + 新截图
    {assistant: think + action},        # 第2步: 模型响应
    ...
]
```

**图片优化**: 历史截图被移除，只保留最新截图
```python
# phone_agent/agent.py:204-205
self._context[-1] = MessageBuilder.remove_images_from_message(self._context[-1])
```

#### 错误恢复机制

**System Prompt 中的规则** (`phone_agent/config/prompts_zh.py:57-76`):

| 规则 | 描述 |
|------|------|
| 规则 2 | 进入无关页面 → 执行 Back |
| 规则 3 | 页面未加载 → 最多连续 Wait 三次，否则 Back 重新进入 |
| 规则 14 | 执行前检查上一步是否生效，不生效则等待/调整位置/跳过 |
| 规则 15 | 滑动不生效 → 调整起始点、增大距离、反向滑动 |
| 规则 17 | 搜索无结果 → 返回上一级重试，最多 3 次 |

**VLM 幻觉处理**:
```python
# phone_agent/agent.py:189-195
try:
    action = parse_action(response.action)
except ValueError:
    # 解析失败时，将原始响应作为 finish message
    action = finish(message=response.action)
```

**操作失败处理**:
```python
# phone_agent/agent.py:207-217
try:
    result = self.action_handler.execute(action, width, height)
except Exception as e:
    # 操作失败时，生成 finish 操作并返回错误信息
    result = self.action_handler.execute(
        finish(message=str(e)), width, height
    )
```

---

## 3. Infrastructure Bridge (中间件与同步)

### 3.1 State Synchronizer

#### 如何判断 "Stable State"

**关键发现**: UI 稳定性判断**交给 GUI Agent (VLM)** 而非系统检测。

**机制**: 如果 VLM 返回 `Wait` 操作，则当前步骤不进行 dump，等待 UI 加载完成。

```python
# phone_agent/actions/handler.py:224-233
def _handle_wait(self, action: dict, width: int, height: int) -> ActionResult:
    """Handle wait action."""
    duration_str = action.get("duration", "1 seconds")
    try:
        duration = float(duration_str.replace("seconds", "").strip())
    except ValueError:
        duration = 1.0

    time.sleep(duration)  # 简单的 sleep 实现
    return ActionResult(True, False)  # should_finish=False，继续下一步
```

**System Prompt 规则**:
```
规则 3: 如果页面未加载出内容，最多连续 Wait 三次，否则执行 Back 重新进入。
```

**批量测试中的时序** (`scripts/batch_harmony_app_tester.py:1129-1210`):

```
每步执行流程:
1. 截图 (get_screenshot)
2. 并行启动:
   - 模型推理 (model_executor.submit)
   - hidumper dump (image_executor.submit)
3. 等待模型返回 action
4. 等待 hidumper 完成 (如果模型返回 Wait，则此步 dump 对应 Wait 前的 UI)
5. 执行 action
6. 进入下一步
```

#### 原子性保证

**流程**: 截图 → (并行) → [模型推理 + Hidumper Dump]

```python
# scripts/batch_harmony_app_tester.py:1192-1210
if image_size_enabled:
    image_size_future = image_executor.submit(
        analyze_image_size_misuse_and_write_files,
        device_id=device_id,
        screenshot_path=screenshot_path,
        # ...
    )

# 同时提交模型请求
if need_model:
    model_future = model_executor.submit(request_model, context)
```

#### 耗时掩盖

**时间差分析**:

| 操作 | 典型耗时 |
|------|----------|
| VLM 推理 | 3-10s (取决于模型和网络) |
| Hidumper dump | 1-3s |
| 截图传输 | 0.5-1s |

**掩盖策略**: Hidumper dump 在模型推理期间并行执行，完全被掩盖。

```python
# scripts/batch_harmony_app_tester.py:1367-1391
# 等待 image-size 分析完成 (在 action 执行前)
if image_size_future:
    if not image_size_future.done():
        log(f"waiting image_size...")
    deadline = time.time() + max(5.0, float(args.image_size_hidumper_timeout_s) + 15.0)
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        try:
            image_size_future.result(timeout=min(5.0, remaining))
            break
        except FuturesTimeoutError:
            log(f"waiting image_size... {waited:.0f}s")
```

---

## 4. Subsystem B: Detector (检测器)

### 4.1 RSE (Resource State Extractor)

#### Hidumper 具体命令

**实现文件**: `phone_agent/hdc/hidumper.py`

**获取焦点窗口 ID**:
```bash
hdc [-t <device>] shell hidumper -s WindowManagerService -a -a
```

```python
# phone_agent/hdc/hidumper.py:28-49
def get_focus_window_id(device_id: str | None = None, timeout: int = 10) -> str | None:
    result = _run_hdc_command(
        hdc_prefix + ["shell", "hidumper", "-s", "WindowManagerService", "-a", "-a"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    # 解析: Focus window: \d+
    match = re.search(r"Focus window:\s*(\d+)", output)
    return match.group(1) if match else None
```

**Dump 窗口控件树**:
```bash
hdc [-t <device>] shell hidumper -s WindowManagerService -a "-w <window_id> -default"
```

```python
# phone_agent/hdc/hidumper.py:52-81
def dump_window_tree(window_id: str, device_id: str | None = None, timeout: int = 60) -> str | None:
    result = _run_hdc_command(
        hdc_prefix + [
            "shell", "hidumper", "-s", "WindowManagerService", "-a",
            f"-w {window_id} -default",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
```

**带压缩的 Dump** (用于大数据量):
```bash
hdc [-t <device>] shell hidumper -s WindowManagerService -a "-w <window_id> -default" --zip
```

```python
# phone_agent/hdc/hidumper.py:203-213
cmd = (
    hdc_prefix + [
        "shell", "hidumper", "-s", "WindowManagerService", "-a",
        f"-w {window_id} -default",
        "--zip",  # 服务端压缩
    ]
)
```

#### 压缩机制

**为什么需要服务端压缩**:
- Hidumper 输出可达 **数 MB** (复杂 UI 树)
- USB/网络传输带宽有限
- `--zip` 在设备端压缩，减少传输量

**压缩流程**:
```python
# phone_agent/hdc/hidumper.py:248-258
# 解析输出获取 zip 文件路径
m = re.search(r"The result is:(/[^ \t\r\n]+[.]zip)", output)
remote_zip = m.group(1)  # e.g., /data/log/hidumper/xxx.zip

# 拉取并解压
# phone_agent/hdc/image_size_misuse.py:516-528
with zipfile.ZipFile(local_zip_path, "r") as zf:
    name = "log.txt" if "log.txt" in zf.namelist() else zf.namelist()[0]
    raw = zf.read(name)
dump_path.write_bytes(raw)
```

### 4.2 BAA (Bitmap Allocation Analyzer)

#### Gap 计算公式

**实现文件**: `phone_agent/hdc/image_size_misuse.py:291-308`

```python
# 计算 Frame Size (显示尺寸)
frame_area = frame_w * frame_h
frame_bytes = frame_area * 4  # RGBA, 4 bytes per pixel

# 计算 Raw Size (实际内存占用)
raw_area = rendered_w * rendered_h
raw_bytes_source = "area_rgba"
raw_bytes = raw_area * 4

# 优先使用 Byte Count (如果可用)
if isinstance(rendered_byte_count, int) and rendered_byte_count > 0:
    raw_bytes = rendered_byte_count
    raw_bytes_source = "byte_count"

# 计算 Gap
excess_bytes = raw_bytes - frame_bytes
excess_mb = excess_bytes / (1024 * 1024)
ratio_x = raw_bytes / frame_bytes
```

#### PixelMap 大小获取

**Displayed Size (Frame Size)** - 从 `FrameRect` 属性解析:

```python
# phone_agent/hdc/arkui_tree.py:60-66
def _parse_frame_rect_size(value: str) -> tuple[int, int] | None:
    # 格式: "RectT (x, y) - [width x height]"
    m = _FRAME_RECT_RE.search(value)  # r"RectT\s*\(...\)\s*-\s*\[\s*(\d+)\s*x\s*(\d+)\s*\]"
    width = int(float(m.group(3)))
    height = int(float(m.group(4)))
    return width, height
```

**Rendered Size (实际内存)** - 从 `RenderedImageInfo` 属性解析:

```python
# phone_agent/hdc/arkui_tree.py:34-50
def _parse_rendered_image_info_size(value: str) -> tuple[int, int] | None:
    # 格式: "Width: 1216, Height: 2688, Row Stride: 4864, Row Bytes: 4864, Byte Count: 13074432"
    width_match = re.search(r"Width:\s*(\d+)", value)
    height_match = re.search(r"Height:\s*(\d+)", value)
    return int(width_match.group(1)), int(height_match.group(1))

def _parse_rendered_image_info_byte_count(value: str) -> int | None:
    m = re.search(r"Byte Count:\s*(\d+)", value)
    return int(m.group(1)) if m else None
```

#### 关于 Pixel Density (DPI/PPI)

**W × H × 4 中的 W 和 H 是物理像素**:
- `FrameRect` 返回的是物理像素坐标
- `RenderedImageInfo` 返回的也是物理像素尺寸
- 不需要额外的 DPI 转换，因为两者在同一坐标系

### 4.3 去重指纹 (Fingerprint)

#### Hash 计算逻辑

**实现文件**: `phone_agent/hdc/image_size_misuse.py:310-335`

**两层去重 Key**:

```python
dedup_keys: list[str] = []

# 层级 1: PixelMap ID (如果可用)
if pixel_map_id:
    dedup_keys.append(f"pm:{pixel_map_id}")

# 层级 2: 签名 (基于多个属性)
if isinstance(frame_rect_str, str) and isinstance(rendered_info_str, str):
    metrics = _parse_rendered_image_info_metrics(rendered_info_str)
    rendered_sig = (
        f"frame={_normalize_space(frame_rect_str)}"  # FrameRect 字符串
        f"|w={metrics['width']}"                      # 渲染宽度
        f"|h={metrics['height']}"                     # 渲染高度
        f"|rs={metrics['row_stride']}"                # 行步长
        f"|rb={metrics['row_bytes']}"                 # 行字节数
        f"|bc={metrics['byte_count']}"                # 总字节数
    )
    dedup_keys.append(f"sig:{rendered_sig}")

# 去重检查
if any(k in seen_issue_keys for k in dedup_keys):
    skipped_duplicate_issues += 1
    continue
for k in dedup_keys:
    seen_issue_keys.add(k)
```

#### 位置变化是否算重复?

**答案: 不算重复** (如果 PixelMap ID 或签名不同)

- 如果图片内容相同但位置变了 (如列表滚动)，`FrameRect` 会变化
- 签名中包含 `frame={frame_rect_str}`，所以位置变化会产生新签名
- 但如果 `pixel_map_id` 相同，仍会被去重

**跨步骤去重**:
```python
# scripts/batch_harmony_app_tester.py:888-890
# 同一 bundle 的所有任务共享去重集合
seen_issue_keys_by_bundle: dict[str, set[str]] = {}
seen_issue_keys = seen_issue_keys_by_bundle.setdefault(bundle, set())
```

---

## 5. 实例分析：微信 Image 组件内存浪费检测

本节通过一个真实的检测案例，详细展示 BAA 分析器的完整工作流程。

### 5.1 原始数据

以下是从微信应用 (`com.tencent.wechat`) 第 29 步检测到的一个 Image Size Issue：

```json
{
  "step_index": 29,
  "current_app": "com.tencent.wechat",
  "screenshot_file": "step-0029.png",
  "annotated_screenshot_file": "step-0029.annotated.png",
  "path": "root/stage/page/.../Image",
  "node_id": 3056,
  "pixel_map_id": "0x5c92073a00",
  "bounds_rect": [1028, 1175, 1184, 1331],
  "frame_size": [156, 156],
  "rendered_size": [720, 720],
  "frame_rect_str": "RectT (0.00, 0.00) - [156.00 x 156.00]",
  "rendered_image_info_str": "{RenderStatus: Success, Width: 720, Height: 720, Row Stride: 3072, Row Bytes: 2880, Byte Count: 2073600, Is HDR: false, Alpha Type: 2, Pixel Format: 3, Allocator Type: 4, Pixel Map ID: 0x5c92073a00 }",
  "rendered_byte_count": 2073600,
  "ratio_x": 21.301775147928993,
  "excess_mb": 1.88470458984375,
  "raw_mb": 1.9775390625,
  "raw_bytes": 2073600,
  "frame_bytes": 97344,
  "excess_bytes": 1976256,
  "raw_bytes_source": "byte_count"
}
```

### 5.2 数据解析过程

#### Step 1: 从 Hidumper 输出提取属性

Hidumper 输出的 ArkUI 树中，该 Image 节点包含以下关键属性：

| 属性 | 原始值 | 解析结果 |
|------|--------|----------|
| `FrameRect` | `RectT (0.00, 0.00) - [156.00 x 156.00]` | width=156, height=156 |
| `RenderedImageInfo` | `{Width: 720, Height: 720, ..., Byte Count: 2073600, ...}` | width=720, height=720, byte_count=2073600 |
| `top` / `left` | 1175 / 1028 | 屏幕坐标 |

#### Step 2: 计算 Frame Bytes (显示所需内存)

```
frame_size = 156 × 156 = 24,336 像素
frame_bytes = 24,336 × 4 (RGBA) = 97,344 bytes ≈ 0.093 MB
```

#### Step 3: 获取 Raw Bytes (实际占用内存)

由于 `rendered_byte_count` 可用，直接使用：

```
raw_bytes = 2,073,600 bytes (来自 Byte Count 字段)
raw_bytes_source = "byte_count"
```

如果 `Byte Count` 不可用，则回退计算：
```
raw_bytes = 720 × 720 × 4 = 2,073,600 bytes (与 Byte Count 一致)
```

#### Step 4: 计算 Gap (内存浪费)

```python
excess_bytes = raw_bytes - frame_bytes
             = 2,073,600 - 97,344
             = 1,976,256 bytes

excess_mb = 1,976,256 / (1024 × 1024)
          = 1.8847 MB

ratio_x = raw_bytes / frame_bytes
        = 2,073,600 / 97,344
        = 21.30x
```

### 5.3 问题诊断

#### 问题类型：大图小用 (Large Image Small Display)

| 指标 | 值 | 说明 |
|------|-----|------|
| 原始图片尺寸 | 720 × 720 | 实际加载到内存的图片 |
| 显示尺寸 | 156 × 156 | UI 上实际显示的大小 |
| 缩放比例 | 4.62x | 720 / 156 = 4.62 |
| 面积比例 | 21.3x | (720×720) / (156×156) |
| 浪费内存 | 1.88 MB | 每个这样的图片浪费近 2MB |

#### 根因分析

1. **图片资源未适配**: 服务端返回了 720×720 的高清图，但 UI 只需要 156×156
2. **缺少图片压缩**: 客户端未对图片进行下采样 (downsampling)
3. **可能的场景**: 这是一个头像或缩略图组件，但使用了原图

#### 修复建议

```typescript
// 方案 1: 服务端返回适配尺寸的图片
// 请求时指定尺寸: https://example.com/avatar.jpg?w=156&h=156

// 方案 2: 客户端下采样
Image($r('app.media.avatar'))
  .width(156)
  .height(156)
  .interpolation(ImageInterpolation.Medium)  // 启用插值
  .objectFit(ImageFit.Cover)
```

### 5.4 去重指纹生成

对于此 Issue，系统生成两个去重 Key：

```python
# Key 1: PixelMap ID
dedup_key_1 = "pm:0x5c92073a00"

# Key 2: 签名 (基于多属性)
rendered_sig = (
    "frame=RectT (0.00, 0.00) - [156.00 x 156.00]"
    "|w=720"
    "|h=720"
    "|rs=3072"   # Row Stride
    "|rb=2880"   # Row Bytes
    "|bc=2073600" # Byte Count
)
dedup_key_2 = f"sig:{rendered_sig}"
```

**去重效果**:
- 如果同一图片在后续步骤中再次出现（相同 PixelMap ID），将被跳过
- 如果图片位置变化但内容相同，PixelMap ID 相同则去重

### 5.5 标注可视化

系统在截图上绘制标注：

```
位置: bounds_rect = [1028, 1175, 1184, 1331]
      即 (left=1028, top=1175, right=1184, bottom=1331)

标签: "#1 21.30x +1.88MB"
      - #1: 第 1 个 Issue
      - 21.30x: 内存浪费比例
      - +1.88MB: 浪费的内存量
```

### 5.6 RenderedImageInfo 字段详解

```
{
  RenderStatus: Success,     // 渲染状态
  Width: 720,                // 渲染宽度 (物理像素)
  Height: 720,               // 渲染高度 (物理像素)
  Row Stride: 3072,          // 行步长 (bytes) = 720 × 4 + padding
  Row Bytes: 2880,           // 行有效字节 = 720 × 4
  Byte Count: 2073600,       // 总字节数 = 720 × 720 × 4
  Is HDR: false,             // 是否 HDR
  Alpha Type: 2,             // Alpha 类型
  Pixel Format: 3,           // 像素格式 (RGBA)
  Allocator Type: 4,         // 内存分配器类型
  Pixel Map ID: 0x5c92073a00 // PixelMap 唯一标识
}
```

**Row Stride vs Row Bytes**:
- `Row Bytes = 720 × 4 = 2880` (实际像素数据)
- `Row Stride = 3072` (包含内存对齐 padding)
- `Padding = 3072 - 2880 = 192 bytes/行`

### 5.7 检测阈值

此 Issue 被检测到是因为：

```python
excess_mb = 1.88 MB > excess_mb_threshold (0.1 MB)  # ✓ 超过阈值
```

如果 `excess_mb <= 0.1 MB`，则不会被报告。

---

## 6. 关键参数汇总

| 参数 | 默认值 | 来源 |
|------|--------|------|
| max_steps | 100 | `AgentConfig` |
| model_timeout_s | 120 | 环境变量 |
| hidumper_timeout_s | 60 | 命令行参数 |
| excess_mb_threshold | 0.1 MB | 命令行参数 |
| max_issues | 20 | 命令行参数 |
| tap_weight | 0.65 | `MonkeyConfig` |
| swipe_weight | 0.20 | `MonkeyConfig` |
| back_weight | 0.10 | `MonkeyConfig` |
| home_weight | 0.05 | `MonkeyConfig` |
| min_size_px | 24 | `MonkeyConfig` |
| max_cover_ratio | 0.60 | `MonkeyConfig` |

---

## 6. 总结

### 已实现的功能

| 模块 | 状态 | 实现方式 |
|------|------|----------|
| 拓扑发现 | ✅ 完整 | 控件树 DFS + 加权随机选择 |
| 语义聚类 | ❌ 未实现 | - |
| 任务生成 | ✅ 完整 | 分类模板 + 通用约束 |
| Set-of-Marks | ✅ 完整 | PIL 标注 + 控件树坐标 |
| UI 稳定性判断 | ✅ 部分 | VLM 返回 Wait 操作 |
| RSE 提取器 | ✅ 完整 | Hidumper + ZIP 压缩 |
| BAA 分析器 | ✅ 完整 | 两层去重 + Gap 计算 |

### 关键设计决策

1. **UI 稳定性**: 交给 VLM 判断，而非系统级检测
2. **并行优化**: 模型推理与 Hidumper dump 并行执行
3. **去重策略**: PixelMap ID + 签名双层去重
4. **坐标系统**: 使用物理像素，无需 DPI 转换
