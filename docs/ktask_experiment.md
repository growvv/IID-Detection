# KTask 实验（重要应用 50-task bank）

本实验用于评估“每个 App 使用 K 条任务”对批量测试效果的影响。脚本只对内置重要应用集合进行测试，并从每个应用的 50-task bank 中按策略选择 K 条任务执行。

## 相关文件

- 运行脚本：`scripts/batch_harmony_app_tester_KTask.py`
- K sweep 封装（PowerShell）：`scripts/run_ktask_experiment.ps1`
- 任务库与校验数据：`scripts/harmony_app_taskbank_important.py`
  - `IMPORTANT_APPS_OLD10`：每个 App 冻结的旧 10 条任务（baseline）
  - `IMPORTANT_APPS_TASKBANK50`：每个 App 50 条任务（带 `area` 标签）
  - `IMPORTANT_APP_AREAS`：taxonomy（用于覆盖校验与 stratified 采样）

## 核心参数

- `--mode task|explore|monkey`
  - `task`：从 50-task bank 取任务（KTask 的重点）
  - `explore`：通用探索 prompt（不依赖 taskbank）
  - `monkey`：随机动作（不走模型）
- `--tasks-per-app <K>`：每个 app 选 K 条任务（`task` 模式下仅允许 `1..50`）
- `--task-select prefix|random|stratified`
  - `prefix`：按 taskbank 原始顺序取前 K 条
  - `random`：按 seed 对 50 条做可复现 shuffle，再取前 K 条
  - `stratified`：按 `area` 分桶后交错抽取（并在桶内可复现打散），优先保证覆盖面
- `--seed <int>`：控制任务选择/执行顺序可复现
- `--shuffle-tasks`：将所有 app 的任务混排执行（避免连续命中同一个 app）
- `--max-steps <int>`：每条任务的最大步数（默认 20）
- `--delay/--delays <seconds>`：每步操作间隔（默认 1.0）
- `--resume-from <batch_id|runs_group_dir>`：续跑“剩下的任务”
  - 传 `batch_id`：从 `docs/deploy/web_runs/<batch_id>/...` 里续跑（默认 runs 目录结构）
  - 传 `runs_group_dir`：从某个已有 runs 目录续跑（目录下应包含 `<app_dir>/taskXX/meta.json`）
  - 如 `runs_group_dir` 下混有多个 batch_id，可用 `runs_group_dir::batch_id` 指定要续跑的批次
  - 判定“已跑过”：`meta.json` 中存在 `ended_at`

## 产物（输出文件）

脚本会写入（按 batch_id 区分）：

- `docs/deploy/batch_app_test/tasks-<batch_id>.json`：本次执行的 tasks-plan
- `docs/deploy/batch_app_test/tasks-meta-<batch_id>.json`：task 模式下带 area 的已选任务
- `docs/deploy/batch_app_test/taskbank_report_<batch_id>.md/.json`：taskbank 覆盖/去重/old10 去重校验报告
- `docs/deploy/batch_app_test/report_<batch_id>.md`：dry-run 汇总报告
- `docs/deploy/web_runs/<run_id>/...`：实际执行的 Web UI 可回放 runs（非 dry-run）

## 快速开始

Windows PowerShell 建议先设置编码，避免中文输出乱码：

```powershell
$env:PYTHONIOENCODING = "utf-8"
```

### 1) 仅生成任务 + 校验报告（dry-run）

```bash
python scripts/batch_harmony_app_tester_KTask.py --dry-run --mode task --apps-scope important --tasks-per-app 10 --task-select stratified --seed 123
```

### 2) 真实执行（task 模式）

```bash
python scripts/batch_harmony_app_tester_KTask.py --mode task --base-url http://211.71.15.50:8100/v1 --model autoglm-phone-9b --apps-scope important --tasks-per-app 10 --task-select stratified --seed 123 --max-steps 20 --delay 1
```

### 3) K sweep（PowerShell 一键跑多组 K）

```powershell
.\scripts\run_ktask_experiment.ps1 -KList "5,10,20,30,40,50" -Seed 123 -TaskSelect stratified -MaxSteps 20 -Delay 1 -DryRun
```

### 4) 续跑剩余任务（resume）

先用 dry-run 看看每个 app 还剩多少任务未跑：

```bash
python scripts/batch_harmony_app_tester_KTask.py --dry-run --resume-from docs/deploy/web_runs/20260123_235824_606992-ktask
```

然后直接续跑（会跳过已完成的 taskXX；对未完成/中断的 taskXX 会先备份目录再重跑）：

```bash
python scripts/batch_harmony_app_tester_KTask.py --resume-from docs/deploy/web_runs/20260123_235824_606992-ktask --base-url http://211.71.15.50:8100/v1 --model autoglm-phone-9b --max-steps 20 --delay 1
```

如果同一个 `runs_group_dir` 混有多个批次，可以显式指定 batch_id：

```bash
python scripts/batch_harmony_app_tester_KTask.py --dry-run --resume-from docs/deploy/web_runs/20260123_235824_606992-ktask::20260124_203524_118591
```

## 注意事项

- 脚本只支持内置重要应用集合：非重要 bundle 会被过滤并提示。
- `task` 模式会先生成 `taskbank_report_*` 做校验：如发现 50 条数量不对、area 覆盖不完整、任务重复、与 OLD10 重复，会直接退出并保留报告以便定位问题。
