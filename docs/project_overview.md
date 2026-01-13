# 项目概览（Open-AutoGLM-oversized）

本项目是一个“模型驱动的手机自动化”系统：通过获取手机当前屏幕（截图）并让大模型生成下一步操作（Tap/Swipe/Type/Back/Home/Launch 等），再由本机通过设备桥接工具（HarmonyOS 使用 HDC）执行操作，循环迭代直到任务完成或达到步数上限。

除了任务自动化，本项目还集成了 UI 性能问题的离线检测能力（目前实现：HarmonyOS `Image` 组件“Oversized Bitmap ”检测），并提供 Web UI 用于实时执行与历史回放。

## 1. 主要能力

- 自动化执行自然语言任务（逐步截图 → 模型决策 → 执行动作）
- 支持 HarmonyOS/HDC 设备控制
- Web UI：实时执行、逐步回放、历史记录与筛选
- 批量测试：对多个 app 的多条任务进行探索式测试，自动落盘为可回放的 runs
- Oversized Bitmap 检测（HarmonyOS）：每步 pre-action UI dump + 解析 + 框选标注 + JSON 产物

## 2. 核心流程（单步）

以 HarmonyOS/HDC 为例，每一步（step）大致流程：

1) **截图**：从设备获取当前屏幕 PNG（base64 或落盘）
2) **并行启动两个任务**：
   - **模型请求**：发送 prompt + 截图给 OpenAI 兼容接口，获取 action
   - **Oversized Bitmap 检测（可选）**：对当前 UI 做 hidumper dump → 解析 ArkUI 树 → 检测并生成标注图
3) **等待两者完成**：保证检测对应“执行 action 前的 UI”，同时减少总体等待
4) **执行 action**：通过 HDC 在设备上执行 Tap/Swipe/Type 等
5) **记录事件**：把 step 的截图、action、检测结果引用等写入 `events.ndjson` 与 `files/`

## 3. 关键模块

### 3.1 Python（执行与落盘）

- 单次任务（CLI）：`main.py`
- Web 单次运行 Runner（NDJSON 流式输出）：`scripts/web_run_task.py`
- 批量测试 Runner（落盘为 runs）：`scripts/batch_harmony_app_tester.py`

### 3.2 设备控制（HarmonyOS / HDC）

- HDC 命令封装：`phone_agent/hdc/connection.py`
- Hidumper（WindowManagerService）工具：`phone_agent/hdc/hidumper.py`
- ArkUI 组件树解析：`phone_agent/hdc/arkui_tree.py`

### 3.3 Web UI（Next.js）

- 首页（启动任务 + 历史记录）：`web/app/page.tsx`
- 运行详情页（回放/截图/issue 展示）：`web/app/runs/[runId]/page.tsx`
- API：
  - 设备列表：`web/app/api/devices/route.ts`
  - 启动单次运行：`web/app/api/run/route.ts`
  - runs 列表：`web/app/api/runs/route.ts`（支持批次筛选与搜索）
  - 批次列表：`web/app/api/batches/route.ts`

## 4. runs 目录与批次

runs 数据默认落在 `docs/deploy/web_runs/`，包含：

- Web 单次运行：`docs/deploy/web_runs/<run_id>/`
- 批量测试：`docs/deploy/web_runs/<batch_ts>/<bundle_no_com>_t/taskXX/`

Web 为兼容路由参数，会用 `~` 编码多级路径作为 `run_id`（例如：`20260104_125901~jd.hm.mall_t~task01`）。

## 5. Oversized Bitmap 检测（HarmonyOS）

检测原理、去重与产物结构详见：`docs/image_size_misuse.md`。

## 6. 常用入口文档

- Web UI 使用：`docs/web_ui.md`
- 批量测试：`docs/batch_app_test.md`
- 批量 + Web 查看（汇总）：`docs/deploy/README.md`
- 架构与实现细节（代码视角）：`docs/architecture_implementation.md`
