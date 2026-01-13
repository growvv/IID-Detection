# Web UI（Next.js）使用说明

该 Web 页面用于：

- 在网页中选择已连接的鸿蒙设备（HDC）
- 选择遍历模式（任务 / 通用探索 / 随机 Monkey）并可选填写任务/Prompt
- 实时展示每一步的截图（base64 PNG）与模型输出动作（JSON）

## 前置条件

- 已按 `README.md` 完成 Python 环境与依赖安装（`.venv` 可用）
- Node.js 16.14+（本机当前为 Node 16 兼容版本的 Next.js）
- 已能正常通过命令行控制设备（`hdc list targets` 有输出）
- 模型后端已可用（`/v1/models` 返回包含 `autoglm-phone-9b`）

## 启动 Web

```bash
cd web
npm install
npm run dev
```

浏览器打开：`http://localhost:3000`

## 工作原理

- Web 前端：`web/app/page.tsx`
- Run 详情页：`web/app/runs/[runId]/page.tsx`
- Next.js API：
  - `web/app/api/devices/route.ts`：调用 `hdc list targets` 返回设备列表
  - `web/app/api/run/route.ts`：启动 Python 子进程执行任务并以 NDJSON 流返回
  - `web/app/api/runs/route.ts`：历史记录分页查询（支持 `?page=`/`?limit=`/`?batch=`/`?q=`）
  - `web/app/api/batches/route.ts`：列出批量测试批次（目录名 `YYYYMMDD_HHMMSS`）
- Python Runner：`scripts/web_run_task.py`
  - 每一步输出一行 JSON（含 `screenshot_base64`、`action`、`message`）
  - 注意：截图以 base64 形式流式传输，单步数据较大，建议在局域网/本机使用       

## 遍历模式说明

- 任务（模型）：按你输入的任务执行（原有行为）。
- 通用探索（模型）：不需要固定任务，使用通用“自由随机浏览”prompt 尽可能遍历页面。
- 随机 Monkey（layout）：不请求模型；每步先 hidumper dump layout，再随机点击/滑动/返回等动作。

## 历史记录（自动保存）

每次在网页中执行任务，会自动将运行过程保存到：`docs/deploy/web_runs/<run_id>/`，并可在页面的“历史记录”面板中查看。
新建运行入口为：`/runs/new`；执行过程中 run_id 生成后，页面地址会自动更新为 `/runs/<run_id>`，便于复制分享/刷新回放。

- `meta.json`：运行配置、状态、结束原因等
- `events.ndjson`：事件流（step 事件会移除 `screenshot_base64` 并新增 `screenshot_file`）
- `files/step-XXXX.png`：每一步截图

### 批量测试 runs 的目录结构

批量测试脚本会按“批次”落盘：

- `docs/deploy/web_runs/<batch_ts>/<bundle_no_com>_t/taskXX/`

为了兼容 Next.js 路由参数（不允许 `/`），Web 会使用 `~` 编码多级目录作为 `run_id`：

- `run_id = <batch_ts>~<bundle_no_com>_t~taskXX`

并在 API 层解析映射到真实目录。

### 历史记录筛选与搜索

- 批次筛选：只查看某个批量测试批次的结果
- 搜索：支持关键字或正则（如 `/meituan|taobao/i`）
- 状态保持：批次/分页/搜索会保存在 URL 与 localStorage，返回首页不会重置

## 常用配置

- 默认从 `.env` 读取：
  - `PHONE_AGENT_BASE_URL`
  - `PHONE_AGENT_MODEL`
  - `PHONE_AGENT_API_KEY`（已关闭鉴权时可为 `EMPTY`）
  - `PHONE_AGENT_DELAY_S`（可选：每步操作后延迟秒数，默认 0）
- 如果 `.venv` 不在仓库根目录，或希望指定 Python 可执行文件：
  - 在启动 `npm run dev` 前设置环境变量：`PHONE_AGENT_PYTHON=/path/to/python`

- 如果希望 Web UI 读取不同的 runs 根目录：
  - `AUTOGLM_RUNS_ROOT=/abs/path/to/web_runs npm run dev`
  - 或相对路径：`AUTOGLM_RUNS_ROOT=docs/deploy/web_runs npm run dev`

## 大图小用检测

Web 会展示批量测试/单次运行产生的 Image size misuse 分析结果（JSON + 标注截图）。

在首页“启动任务”面板可勾选“开启大图小用检测”，该开关会传递给 `scripts/web_run_task.py`（`--image-size-analyze/--no-image-size-analyze`）。

详细原理与产物说明见：`docs/image_size_misuse.md`
