# 架构与实现细节（从代码视角）

本文从代码实现与架构设计角度，说明本项目（HarmonyOS/HDC 路径为主）的关键模块、数据流与扩展点。内容以“能定位到具体文件/函数”为目标，便于后续继续迭代。

## 1. 目标与边界

### 目标

- 通过“截图 → 模型决策 → 执行动作”的闭环完成自然语言任务
- 可批量对多个 app 多任务执行并落盘为可回放 runs
- 在不影响模型 prompt 的前提下，做 UI 性能问题检测（当前：Image 大图小用）并在 Web 展示

### 边界/约束

- HarmonyOS 设备控制通过 `hdc`（非 UIAutomator/Accessibility）
- 组件树信息通过 `hidumper -s WindowManagerService` 获取，并 **只分析 focus window**
- 大图小用结果 **不进入 prompt**，只落盘 + Web 展示

## 2. 核心数据结构：run / events / files

### 2.1 run 目录结构

runs 默认根目录：`docs/deploy/web_runs/`（Web 通过 API 读取）

- Web 单次运行：`docs/deploy/web_runs/<run_id>/`
- 批量测试：`docs/deploy/web_runs/<batch_ts>/<bundle_no_com>_t/taskXX/`

每个 run 目录：

- `meta.json`：run 配置与状态（`status/created_at/updated_at/ended_at/...`）
- `events.ndjson`：事件流（每行一个 JSON）
- `files/`：截图、标注图、dump、analysis、issues 等文件

### 2.2 事件约定（NDJSON）

Web/批量/单次运行都尽量使用同一套事件 schema：

- `type=run`：run_id 事件
- `type=start`：启动事件（含 meta）
- `type=step`：一步的模型输出/动作执行结果/截图引用
- `type=image_size`：大图小用检测事件（与 step 同 index）
- `type=done`：结束事件
- `type=stderr/takeover/error/...`：辅助信息

Web 会按 `index` 合并 `step` 与 `image_size`，用于展示标注图与 issues。

实现位置：

- 批量落盘：`scripts/batch_harmony_app_tester.py`
- Web 单次 run 落盘与流式转发：`web/app/api/run/route.ts`
- Web run 回放：`web/app/api/runs/[runId]/route.ts`、`web/app/api/runs/[runId]/files/[filename]/route.ts`

## 3. “截图 → 模型 → 动作”闭环实现

### 3.1 Web 单次运行链路

- 前端发起：`web/app/page.tsx`（启动任务参数）→ `web/app/runs/[runId]/page.tsx`（/runs/new 实时运行）
- 后端启动子进程：`web/app/api/run/route.ts`
  - `spawn(python, [scripts/web_run_task.py, ...args])`
  - 读取 Python stdout 的 NDJSON 行，持久化 `events.ndjson`，并把 base64 截图落盘为 `files/step-XXXX.png`

Python runner：`scripts/web_run_task.py`

- 每步：
  1) 采集 screenshot（HDC）
  2) 请求模型得到 `raw`（包含 action）
  3) 执行 action 并 emit `step` 事件

### 3.2 批量测试链路

批量脚本：`scripts/batch_harmony_app_tester.py`

- 生成任务集（每 app 多任务）并按顺序/乱序执行
- 每个 task 生成独立 run 目录（同一 batch_ts 下）
- 每一步的 step 事件写入 `events.ndjson`，截图落盘到 `files/`

## 4. 大图小用检测：架构与实现

详见原理文档：`docs/image_size_misuse.md`。这里补充“代码如何串起来”。

### 4.1 Mode B：并行 + pre-action 对齐

设计目标：

- dump 取的是“上一 action 完成后的当前界面”（pre-action UI）
- 模型请求耗时与 hidumper 分析耗时并行，缩短总耗时

实现方式：

- 在单步开始后：
  - 先截图
  - 并行提交：
    - `model_future`：模型请求
    - `image_size_future`：hidumper→解析→issues→标注图
  - 等待 `model_future` 得到 action
  - **再等待 `image_size_future` 完成**（保证 dump 是 pre-action UI 的对应结果）
  - 执行 action

实现位置：

- 批量：`scripts/batch_harmony_app_tester.py`（Mode B wait）
- Web 单次：`scripts/web_run_task.py`（Mode B wait）

### 4.2 Hidumper 获取：`--zip` + `hdc file recv`

在部分设备上，`hdc shell "hidumper ... > /data/local/tmp/xx.txt"` 会得到空文件/截断。
因此实现选择：

- `phone_agent/hdc/hidumper.py:start_dump_focus_window_tree_to_device`
  - `hidumper ... --zip`（设备端生成 `/data/log/hidumper/<ts>.zip`）
  - 从 stdout/stderr 解析 zip 路径
- `phone_agent/hdc/hidumper.py:wait_and_pull_device_file`
  - `hdc file recv <remote.zip> <local.zip>`
- `phone_agent/hdc/image_size_misuse.py`
  - 解压 zip，读取 `log.txt`，写入 `step-XXXX.hidumper.txt`

### 4.3 ArkUI 解析与 issue 生成

- 组件树解析：`phone_agent/hdc/arkui_tree.py`
- 分析入口：
  - `phone_agent/hdc/image_size_misuse.py:analyze_image_size_misuse_from_hidumper_text`
  - 计算规则：优先 `Byte Count`，否则 `w*h*4`，并与 `FrameRect` 对比
- 标注截图：`phone_agent/hdc/image_size_misuse.py:_annotate_screenshot`
  - 用 `left/top/width/height` 框选
  - 标注 `ratio_x` 与 `excess_mb`

### 4.4 去重：run 内 + 批次同 app 跨任务

去重集合在分析函数中以 `seen_issue_keys: set[str]` 传入。

- run 内：同一步/后续步复用同一个集合，重复则不标注、不计入 issue
- 批次跨任务（同 app）：批量脚本按 `bundle_name` 复用同一个集合

去重 key（任一命中都算重复）：

- `pm:<PixelMapId>`
- `sig:`（frame_rect_str + RenderedImageInfo 的关键字段完全一致）

实现位置：

- 生成/判重：`phone_agent/hdc/image_size_misuse.py`
- 批量跨任务共享：`scripts/batch_harmony_app_tester.py`（`seen_issue_keys_by_bundle`）

## 5. Web UI：回放、筛选、批次、搜索

### 5.1 runs 列表与批次目录

- 批量 runs 是多级目录；为兼容 Next.js 路由参数，Web 用 `~` 编码路径段作为 `run_id`
  - 例：`20260104_125901~jd.hm.mall_t~task01`
- runs 列表：
  - `web/app/api/runs/route.ts` 递归扫描 `meta.json`
  - 支持 `?batch=YYYYMMDD_HHMMSS` 只看某批次
  - 支持 `?q=` 搜索（关键字或 `/re/flags` 正则）

批次列表：

- `web/app/api/batches/route.ts` 扫描 `web_runs/<YYYYMMDD_HHMMSS>/`

### 5.2 详情页截图与 issue 展示

- `web/app/runs/[runId]/page.tsx`：
  - 合并 `step` 与 `image_size` 事件
  - “显示标注”开关；标注图加载失败自动回退原图
  - “只显示 issue 步骤”过滤

### 5.3 状态保持

首页历史记录的 `batch/page/q` 会：

- 写入 URL query（便于复制链接与返回保持）
- 写入 localStorage（无 query 时恢复上次状态）

实现位置：`web/app/page.tsx`

## 6. 并发与可靠性（工程要点）

- 批量测试中，为避免回调重入导致死锁，事件写入使用 `threading.RLock()`（历史问题：回调内调用 persist_event 再次加锁）
- hidumper 相关操作提供 `details`/`timings_s` 字段，便于定位慢点（zip 生成、recv、解压、解析分别计时）

## 7. 扩展点（后续继续做什么）

- 新增更多 UI 性能检测：可复用 “dump→parse→analyze→annotate→emit” 管线
  - 产物建议落在 `files/` 并在 Web 合并展示（避免污染模型 prompt）
- 适配更多设备/系统：
  - 设备控制：在 `phone_agent/device_factory` 与 `phone_agent/<platform>` 下扩展截图与动作执行
  - **Android/ADB 的“大图小用”**：可参考当前 HarmonyOS 实现，把“dump→parse→analyze”替换为 Android 侧可用的数据源（例如：UI hierarchy + 图片解码尺寸/纹理信息的抓取方式），并复用相同的 issues/标注/落盘/Web 展示协议
- runs 目录可配置：Web 通过 `AUTOGLM_RUNS_ROOT` 覆盖根目录（便于切换数据源）
