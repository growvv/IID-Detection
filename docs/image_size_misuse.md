# Oversized Bitmap （Image Size Misuse）检测说明（HarmonyOS / HDC）

本项目支持在自动化探索 HarmonyOS 应用时，对当前界面（focus window）的 `Image` 组件做“Oversized Bitmap ”检测：当图片真实解码尺寸（`RenderedImageInfo`）远大于实际显示尺寸（`FrameRect`）时，会造成不必要的内存占用。检测结果会：

- 写入日志与 JSON 文件（不进入 prompt，不影响模型决策）
- 在截图上框出问题组件并标注“放大倍率 + 浪费内存”
- 在单次 run 内、以及同一批次同一 app 的跨任务之间去重，避免重复标记同一张图

参考分析规则与示例输出见：`refs/image_size_analyse.md`

## 1. 触发时机与范围

- **时机**：每一步（step）开始截图后，先对“当前界面”（即上一步 action 已完成后的 UI）做 dump + 分析；与模型请求并行执行，二者都完成后再执行 action（缩短等待时间，同时保证 dump 对应 pre-action UI）。
- **窗口范围**：只分析 **focus window**（WindowManagerService 的 Focus window）。

## 2. Hidumper 获取组件树（为什么用 `--zip`）

部分设备上，通过 `hdc shell "... > /data/local/tmp/xxx.txt"` 重定向输出会出现空文件/截断等问题。


为保证可靠性，本项目使用：

1) 在设备端执行：

`hidumper -s WindowManagerService -a "-w <window_id> -default" --zip`

设备会在 `/data/log/hidumper/<ts>.zip` 生成文件。

2) 在主机端拉取：

`hdc file recv /data/log/hidumper/<ts>.zip <local_path>`

3) 解压 zip，读取其中的 `log.txt` 作为 ArkUI 组件树文本（落盘到 `step-XXXX.hidumper.txt`）。

实现位置：

- hidumper 调用与 zip 路径解析：`phone_agent/hdc/hidumper.py`
- 拉取与解压：`phone_agent/hdc/image_size_misuse.py`



## 3. ArkUI 解析与 Image 节点提取

1) 将 `hidumper` 导出的组件树文本解析为树结构：

- 解析器：`phone_agent/hdc/arkui_tree.py`
- 会提取并标准化 `Image` 节点的关键属性，包括：
  - `FrameRect`（字符串 + width/height）
  - `RenderedImageInfo`（字符串 + width/height + Byte Count + Pixel Map ID 等）
  - `left/top/width/height`（用于在截图上框选）

2) 遍历树，筛选 `name == "Image"` 且具备可比对的尺寸信息的节点进入后续计算。

## 4. 判断规则（内存浪费）

对每个 `Image` 节点：

- **显示尺寸（Frame）**：`frame_w * frame_h`
- **真实渲染/解码尺寸（Raw）**：
  - 优先使用 `RenderedImageInfo.Byte Count` 作为 `raw_bytes`
  - 若缺失，则按文档规则用 `RenderedImageInfo.Width * RenderedImageInfo.Height * 4` 估算
- **显示内存**：`frame_bytes = frame_w * frame_h * 4`
- **浪费内存**：`excess_bytes = raw_bytes - frame_bytes`
- **浪费 MB**：`excess_mb = excess_bytes / 1024 / 1024`
- **放大倍率**：`ratio_x = raw_bytes / frame_bytes`

命中条件：

- `raw_bytes > frame_bytes`
- 且 `excess_mb > excess_mb_threshold`（默认 0.1MB，**这是“单个 Image 的浪费内存阈值”**，可通过参数调整）

## 5. 去重规则（避免重复标注）

检测在两个层面去重：

1) **单个 run 内跨 step 去重**
2) **同一次批量测试中，同一 app（bundle_name）跨任务去重**

去重 key（命中任意一个即视为重复，不标注、不计数）：

- `pm:<PixelMapId>`：若 `RenderedImageInfo` 中能解析到 `Pixel Map ID`，优先使用
- `sig:` 签名：当 `PixelMapId` 不同但以下信息完全一致，也认为是同一张图：
  - `frame_rect_str` 完全一致
  - 且 `rendered_image_info_str` 中的 `Width/Height/Row Stride/Row Bytes/Byte Count` 全一致

实现位置：`phone_agent/hdc/image_size_misuse.py`

## 6. 输出文件与 Web 展示

每个 run 目录包含：

- `events.ndjson`：step 事件 + image_size 事件
- `files/step-XXXX.png`：原始截图
- `files/step-XXXX.annotated.png`：有 issue 才生成的标注图
- `files/step-XXXX.image_size.json`：单步分析摘要（包含 issues_file/dump_file 等引用）
- `files/step-XXXX.image_issues.json`：单步 issues 列表（每项包含 pixel_map_id、bounds、ratio、excess_mb 等）
- `files/step-XXXX.hidumper.txt`：组件树文本（从 zip 的 `log.txt` 提取）
- `files/image_size_seen.json`：当前 run（或批次同 app）已出现的去重 key 列表（用于 Web 下载/排查）
- `image_size_summary.json` / `image_size_all_issues.json`：run 维度汇总

Web 端展示：

- 运行详情页可勾选“显示标注”（若标注图缺失/加载失败会自动回退原图）
- 可勾选“只显示 issue 步骤”快速定位问题步骤

## 7. 相关参数

### 批量测试（推荐）

`scripts/batch_harmony_app_tester.py`：

- `--image-size-analyze`：开启检测
- `--image-size-excess-mb <float>`：阈值（MB）
- `--image-size-max-issues <int>`：单步最多保留 issues 数
- `--image-size-hidumper-timeout-s <int>`：hidumper 超时

### Web 单次运行

Web 会通过 `scripts/web_run_task.py` 运行任务；同样支持上述 image_size 开关（由后端/环境变量控制）。
