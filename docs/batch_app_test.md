# 批量应用测试（HarmonyOS / HDC）

该脚本用于对一组 HarmonyOS 应用（bundleName）进行批量探索测试，并将每次运行保存为与 Web UI 一致的记录格式，方便在 `web/` 页面里直接回放查看。

## 脚本

- `scripts/batch_harmony_app_tester.py`
- `scripts/batch_harmony_app_tester_KTask.py`（KTask：重要应用 50-task bank + K=1..50 实验；见 `docs/ktask_experiment.md`）

默认行为：

- 每个 app 生成 10 条低重复度任务（尽量覆盖主要场景）
- 使用 `bundleName` 启动：`hdc shell aa start -b <bundle> -a <ability>`
- 默认 app 列表可用 `--apps-scope important|all` 切换（默认 `important`）
- `max_steps=20`
- `delays=0` 秒（默认不额外等待；可用 `--delays` 设置，兼容旧参数 `--delay`）
- 运行记录写入（按批次组织）：`docs/deploy/web_runs/<batch_ts>/<bundle_no_com>_t/taskXX/`
- 任务计划写入：`docs/deploy/batch_app_test/tasks-<batch_ts>.json`（可用 `--no-write-task-plan` 关闭；避免覆盖历史）

### web_runs 目录整理（可选）

如果需要对已有 runs 做“任务编号重排”（例如从 task11 开始）或“合并两个 runs”：

- 重排 task 目录：`python scripts/rename_task_folders.py --root-dir docs/deploy/web_runs/<batch_ts> --start-index 11 --dry-run`
- 合并两个 runs：`python scripts/merge_task_dirs.py --dest-dir docs/deploy/web_runs/<dir1> --src-dir docs/deploy/web_runs/<dir2> --dry-run`

## 遍历模式

批量脚本支持 `--mode` 切换遍历方式：

- `--mode task`：默认模式，按脚本内置的“低重复度任务集”执行（模型驱动）。
- `--mode explore`：通用探索模式，使用固定的“自由随机浏览”prompt（模型驱动）。
- `--mode monkey`：随机 Monkey 模式，不请求模型；每步先 dump layout（hidumper），再随机点击/滑动/返回等动作。

## 运行前提

- 已按 `README.md` 创建好 Python 环境（`.venv`）
- 已连接 HarmonyOS 设备，`hdc list targets` 有输出
- 模型后端可用（OpenAI 兼容）：例如 `http://211.71.15.50:8100/v1`

## 常用用法

建议先进入虚拟环境（或使用 `.venv/bin/python`）：

```bash
source .venv/bin/activate
```

只跑一个 app（建议先小规模验证）：

```bash
python scripts/batch_harmony_app_tester.py \
  --mode task \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --apps com.sankuai.hmeituan \
  --tasks-per-app 2 \
  --delays 0
```

多个 app 可用空格分隔（或逗号分隔）：

```bash
python scripts/batch_harmony_app_tester.py --apps com.a com.b
python scripts/batch_harmony_app_tester.py --apps com.a,com.b
```

通用探索模式（模型驱动，任务可留空由脚本生成）：

```bash
python scripts/batch_harmony_app_tester.py \
  --mode explore \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --apps com.sankuai.hmeituan \
  --tasks-per-app 2 \
  --delays 0
```

随机 Monkey（不走模型）：

```bash
python scripts/batch_harmony_app_tester.py \
  --mode monkey \
  --apps com.sankuai.hmeituan \
  --tasks-per-app 2 \
  --delays 0
```

一次性批量跑多个模式（封装脚本）：

```bash
python scripts/batch_traversal_modes.py \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --apps com.sankuai.hmeituan \
  --tasks-per-app 2 \
  --max-steps 20 \
  --modes explore,monkey
```

跑内置重要列表（默认，量较小）：

```bash
python scripts/batch_harmony_app_tester.py \
  --mode task \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --delays 0
```

跑内置全量列表（量较大，可能耗时很久）：

```bash
python scripts/batch_harmony_app_tester.py \
  --mode task \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --apps-scope all \
  --delays 0
```

如果设备操作需要更稳（例如页面动画/加载较慢），可适当增加延迟（秒）：

```bash
python scripts/batch_harmony_app_tester.py \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --apps com.sankuai.hmeituan \
  --tasks-per-app 2 \
  --delays 1
```

为避免长时间连续测试同一个应用，可开启“乱序执行”，将所有应用的所有任务打乱后执行（不遗漏、不重复，且尽量避免连续命中同一 bundle）：

```bash
python scripts/batch_harmony_app_tester.py \
  --base-url http://211.71.15.50:8100/v1 \
  --model autoglm-phone-9b \
  --max-apps 10 \
  --tasks-per-app 10 \
  --shuffle-tasks \
  --seed 20251228
```

只生成任务计划不执行（用于先审阅任务集）：

```bash
python scripts/batch_harmony_app_tester.py \
  --base-url http://211.71.15.50:8100/v1 \
  --dry-run
```

## 重跑未 PASS 任务（从 report）

批量跑完后，如果 `docs/deploy/batch_app_test/report_*.md` 里有未 PASS 的任务（例如 `FAIL/SKIP/NEEDS_MANUAL`），可直接指定 report 重跑：

```bash
python scripts/batch_harmony_app_tester.py \
  --rerun-report docs/deploy/batch_app_test/report_<batch_id>.md
```

说明：
- 默认会重跑 report 表格里所有 `status != PASS` 的任务。
- 为保证任务文本一致，会优先读取同目录下的 `tasks-<batch_id>.json`（若缺失则按当前脚本逻辑重新生成）。

## 查看结果

- 运行记录目录：`docs/deploy/web_runs/`（截图较多，默认已被 `.gitignore` 忽略）
- Web UI 历史记录会直接读取该目录：
  - 启动 Web：`cd web && npm run dev`
  - 打开：`http://localhost:3000`

## 统计每个 App 的 max_steps vs steps

批量跑完后，可用脚本统计每个 app 的“配置的 max_steps”和“实际 steps”：

```bash
python scripts/batch_steps_report.py web_runs/<batch_id>
```

输出目录默认：`docs/deploy/batch_app_test/`，包含：

- `steps_report_<batch_id>.json`
- `steps_report_<batch_id>.md`

## 大图小用检测（可选）

批量脚本支持在每一步执行前（pre-action UI）对 focus window 做“大图小用”检测：

- 开关：`--image-size-analyze`
- 阈值：`--image-size-excess-mb`
- 超时：`--image-size-hidumper-timeout-s`

检测结果会保存到 run 的 `files/` 目录并在 Web UI 展示（不进入 prompt）。

详细原理与产物说明见：`docs/image_size_misuse.md`

snapshot:

已在项目里新增两种遍历模式（explore / monkey），并补齐批量跑这两种模式的脚本与 Web UI 入口。
                                                                                                                    
  - 新增 HarmonyOS layout 解析与 monkey 动作生成：phone_agent/hdc/layout.py:1、phone_agent/                         
    traversal_modes.py:1（monkey 会先 hidumper dump，再从 bounds 里筛“可操作元素”随机点/滑/返回）                   
  - 单次运行 Runner 支持新模式：scripts/web_run_task.py:1（新增 --mode task|explore|monkey、--seed；explore/monkey  
    允许不填 --task；monkey 会落盘 files/step-XXXX.layout.json）                                                    
  - 批量 Runner 支持新模式：scripts/batch_harmony_app_tester.py:1（新增 --mode；explore 用通用 prompt；monkey 不请求    模型）                                                                                                          
  - 新增“一次跑多种模式”的批量封装脚本：scripts/batch_traversal_modes.py:1                                          
  - Web UI/API 支持选择模式与 seed：web/app/page.tsx:1、web/app/runs/[runId]/page.tsx:1、web/app/api/run/route.ts:1 
  - 文档已更新：docs/batch_app_test.md:1、docs/web_ui.md:1                                                          
                                                                                                                    
  常用命令：                                                                                                        
                                                                                                                    
  - 批量跑通用探索（模型）：python scripts/batch_harmony_app_tester.py --mode explore --base-url http://.../v1      
    --model autoglm-phone-9b --apps com.xxx --tasks-per-app 5 --max-steps 30 --delays 0                             
  - 批量跑随机 monkey（不走模型）：python scripts/batch_harmony_app_tester.py --mode monkey --apps com.xxx --tasks- 
    per-app 5 --max-steps 30 --delays 0
    per-app 5 --max-steps 30 --delays 0
  - 一次性批量跑两种新模式：python scripts/batch_traversal_modes.py --base-url http://.../v1 --model autoglm-phone- 
    9b --apps com.xxx --tasks-per-app 5 --max-steps 30 --modes explore,monkey
    9b --apps com.xxx --tasks-per-app 5 --max-steps 30 --modes explore,monkey
                                                                                                                    

›
