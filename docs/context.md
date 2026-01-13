# 项目上下文与历史记录（对话快照）

本文档用于保存本次在仓库 `Open-AutoGLM-oversized` 中围绕“通过 HDC 自动化 HarmonyOS 设备 + 大图小用检测 + 批量测试 + Web 验收 + 离线/AI 场景分析”的需求沟通、问题定位、实现要点与对话输入输出记录。

> 说明：这是从当前对话会话中可见的“输入/输出”内容整理成的快照；其中包含用户粘贴的日志/命令/Traceback、以及对话中出现的实现摘要（handoff summary）。若存在未被对话上下文携带的更早输出，则无法在此快照中恢复。

---

## 运行环境快照

- `cwd`: `/Users/rogn/Documents/code/buaa/Bitmap/My_Open_GLM/Open-AutoGLM-oversized`
- `approval_policy`: `never`
- `sandbox_mode`: `danger-full-access`
- `network_access`: `enabled`
- `shell`: `zsh`

---

## 当前状态（截至本快照生成时）

- Web（Next.js）验收页已添加并可用：`http://localhost:3002/analysis`
  - 说明：本机 `3000`/`3001` 被占用，因此使用 `3002`
  - 用于查看：标注截图（annotated/raw 切换）+ 输入信息节选 + AI 打标 JSON
- AI 场景分析脚本 `analysis/ai_scene_analyze.py` 已支持：
  - `--workers N` 并行调用模型
  - 默认 `--resume`：跳过已存在的 `analysis/<batch>/<aiDir>/raw/<bundle>/*.json`
  - `--flush-every N`：周期性落盘 `data/issues_labeled.csv/.json`

---

## 对话输入输出记录（原文快照）

### 用户输入（节选：完整原文按时间顺序）

1. 深入分析项目并增加功能：
   - 每次 action 后 `hidumper`（只分析 focus window）
   - 对 Image 节点的 `FrameRect` vs `RenderedImageInfo` 比较，发现“大图小用”
   - 在截图上框出问题组件并标注溢出比值与浪费内存
   - prompt+截图请求后端模型异步执行，等待两者完成再执行 action

2. 规则补充：
   - “下一步规划前（即上一 action 已完成后的当前界面）dump”
   - 只分析 focus window 足够
   - 内存计算优先用 `RenderedImageInfo` 的 `Byte Count`，没有才用 `w*h*4`
   - 结果只需标注到截图与日志保存，不加入到 prompt
   - 连接设备测试确保正常工作

3. 批量测试脚本与规模需求（多次修正）：
   - “项目里有一个批量测试多个app的脚本…”
   - “每个 app 测试 1043 个任务”→后修正为“每个 app 测试 10 个任务”

4. 失败 Traceback（hidumper timeout 30s）：
   - `phone_agent/hdc/hidumper.py` → `subprocess.TimeoutExpired: ... hidumper ... timed out after 30 seconds`
   - 诉求：参考 ref 修改并测试

5. Web 修改诉求：
   - Web 查看标注后的截图和 issues
   - 如何启动批量测试并 web 查看
   - 页面增加“显示标注”勾选、“只显示 issue 步骤”勾选
   - 历史记录增加“时长”、缩短“任务”栏宽度、紧凑表格
   - 记住批次选择和分页（返回不重置）、历史记录搜索框

6. 去重规则演进：
   - 记录每次 run 从第一步到当前步的有问题 Image 的 Pixel Map ID（先含 frame_rect_str，后去掉 frame_rect_str，仅按 pixel_map_id）
   - 跨任务去重：同一个 app 多任务也会遇到相同 Image
   - 进一步优化：除 PixelMapId 外，若 `frame_rect_str` 与 `rendered_image_info_str` 中的 `Width/Height/RowStride/RowBytes/ByteCount` 都相同也视为同一 Image

7. hidumper 优化诉求与方案讨论：
   - 强制要求“先落到设备端文件再拉回”，`hdc file recv`
   - 不用 `--zip` 先在 `/data/log/hidumper/<ts>.zip`（后又确认方案A可行并要求按此设计）
   - 用户手动验证方案A：
     - `hdc shell hidumper ... --zip` 生成 `/data/log/hidumper/<ts>.zip`
     - `hdc file recv /data/log/hidumper/<zip> .` 可行

8. baseurl 默认值修改：
   - 从 `http://47.99.92.117:28100/v1` 换到 `http://211.71.15.50:8100/v1/`

9. 性能与卡住问题：
   - “为什么非常慢/卡在了哪里”
   - “model done action=Tap … action result success=True finish=False 为什么卡在这一步”

10. 分析产物与离线统计分析：
   - 快速测试输出目录：`docs/deploy/web_runs/20260104_131345`
   - 要求：在 `analysis/` 下写脚本统计分析、绘表、总结规律并输出文档/图片

11. AI 场景分析脚本（多次迭代要求）：
   - 使用模型（后升级为普通多模态模型）做场景/组件归类汇总
   - 先要求把 `issue.step` 与 `step_thinking` 关联到 `unique_issues.json`
   - 单次判断输入=截图+单个issue+step_thinking
   - 切换到模型：
     - `MODEL_ID="Qwen/Qwen3-VL-8B-Instruct"`
     - base_url：`http://211.71.15.50:8103/v1/`
     - models endpoint：`http://211.71.15.50:8103/v1/models`
   - 输出细分标签：任务/场景/区域/组件（并给出示例“组件与场景名称详细列表”）
   - 要求修改 prompt，去除不必要逻辑并测试

12. 最新要求：
   - “帮我运行全量的 ai scene 分析，并用 nextjs 构建网站展示输入（标注到截图上）和 ai 打标，方便验收”
   - “帮我启动 web”
   - “ai_scene_analyze.py 并行处理 + 跳过已处理部分”

---

### 助手输出（节选：当前会话中可见）

#### 1) AI 场景分析脚本切换到 Qwen-VL（核心变化）

- `analysis/ai_scene_analyze.py`：改为面向普通多模态模型（Qwen3-VL）
  - 单次调用输入：截图 + 单个 issue + step_thinking
  - 输出：严格 JSON（task/scene/region/component/app_type 等）
  - `analysis/README.md`：对应更新命令示例与产物说明

#### 2) Web 验收页（Next.js）

- 新增：
  - `web/app/analysis/page.tsx`：AI 场景/区域/组件验收页面
  - `web/app/api/analysis/batches/route.ts`：列举 `analysis/<batch>` 批次与可用 ai_dir
  - `web/app/api/analysis/issues/route.ts`：读取 `unique_issues.json` + AI 打标结果并合并返回
    - 支持 in-progress：当 `data/issues_labeled.json` 还没生成/为空时，从 `raw/<bundle>/*.json` 读取已完成的单条结果
  - `web/lib/repoPaths.ts`：新增 `getAnalysisRoot()`，支持 `AUTOGLM_ANALYSIS_ROOT` 覆盖
- `web/app/page.tsx`：首页右上角增加入口 `AI 验收`
- `analysis/README.md`：补充 Web 验收启动方式与提示

#### 3) Web 启动与端口

由于端口占用：
- `3000` 被占用（Python + node listen）
- `3001` 被占用
- 最终以 `3002` 成功启动 Next.js dev

#### 4) ai_scene_analyze 并行与断点续跑

- `analysis/ai_scene_analyze.py` 新增参数：
  - `--workers N`：并行线程数
  - `--resume/--no-resume`（默认 `--resume`）：跳过已完成缓存
  - `--flush-every N`：周期性输出 CSV/JSON
- 断点恢复机制：以 `raw/<bundle>/<issue_tag>.json` 是否存在且 `issue_key` 匹配为准

---

## 关键命令记录（对话中出现）

### 模型服务

- 列模型：
  - `curl -sS http://211.71.15.50:8103/v1/models`

### AI 场景分析

- 全量（并行+断点）示例：
  - `source .venv/bin/activate && python analysis/ai_scene_analyze.py --analysis-dir analysis/20260104_131345 --out-dir analysis/20260104_131345/ai_scene_qwen --max-issues-per-app 0 --workers 6 --resume --flush-every 50`

### Web 验收（Next.js）

```bash
cd web
npm ci
npm run dev -- --port 3002
```

打开：
- `http://localhost:3002/analysis`

---

## 备注

- 批量/运行产物目录（对话中提到）：
  - 批量 run 输出：`docs/deploy/web_runs/20260104_131345/`
  - AI 场景分析输出：`analysis/20260104_131345/ai_scene_qwen/`

