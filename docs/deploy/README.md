# 批量测试 + Web 查看（大图小用）

## 产物路径

- 运行数据（Web 读取）：`docs/deploy/web_runs/`
  - 批量测试：`docs/deploy/web_runs/<batch_ts>/<bundle_no_com>_t/taskXX/`
  - Web 单次运行：`docs/deploy/web_runs/<run_id>/`（保持旧结构）
  - `meta.json`、`events.ndjson`、`files/step-XXXX.png`、`files/step-XXXX.annotated.png`（仅有 issue 时生成）
  - `image_size_summary.json`、`image_size_all_issues.json`
- 批量报告：`docs/deploy/batch_app_test/report_*.md`
- 步数统计：`python scripts/batch_steps_report.py web_runs/<batch_ts>`（输出 `docs/deploy/batch_app_test/steps_report_<batch_ts>.{json,md}`）

## web_runs 目录整理工具

有时需要对 `docs/deploy/web_runs/` 下的批量运行目录做“任务编号重排”或“合并两个目录”。

- 批量重命名（将每个 app 下的 taskXX 从指定起始编号开始）：
  - 预览：`python scripts/rename_task_folders.py --root-dir docs/deploy/web_runs/<run_id> --start-index 11 --dry-run`
  - 执行：去掉 `--dry-run`
  - 连续编号：加 `--sequential`
- 合并两个目录（将 dir2 的 task 追加到 dir1 同名 app 下，编号在 dir1 最大 task 后续上）：
  - 预览：`python scripts/merge_task_dirs.py --dest-dir docs/deploy/web_runs/<dir1> --src-dir docs/deploy/web_runs/<dir2> --dry-run`
  - 执行：去掉 `--dry-run`
  - 直接搬运：加 `--move`

说明：以上脚本只处理形如 `task\\d+` 的子文件夹，其它文件/目录会被忽略。

## 启动批量测试（含大图小用检测）

```bash
python scripts/batch_harmony_app_tester.py \
  --device-id <DEVICE_ID> \
  --max-apps 2 \
  --tasks-per-app 1 \
  --max-steps 20 \
  --image-size-analyze \
  --image-size-excess-mb 0.1 \
  --image-size-max-issues 100 \
  --image-size-hidumper-timeout-s 60
```

可选：
- 指定模型后端：`--base-url http://211.71.15.50:8100/v1/`
- 只测指定 app：`--apps com.xxx.yyy com.aaa.bbb`

## 启动 Web 查看

```bash
cd web
npm install
npm run dev
```

打开 `http://localhost:3000`：
- 首页会列出 `docs/deploy/web_runs/` 下的 runs
- 进入单个 run 后：
  - 截图区域可勾选“显示标注”
  - 步骤列表可勾选“只显示 issue 步骤”

可选：自定义 Web 读取 runs 根目录（相对 repo 或绝对路径都可）
- `AUTOGLM_RUNS_ROOT=docs/deploy/web_runs npm run dev`

## 去重规则（批量测试）

- 单个 run 内：同一 `pixel_map_id` 只计一次（后续步骤重复则不标注、不计入 issue）。
- 同一次批量测试内（同一 app 多任务）：同一 `bundle_name` 下跨任务也按 `pixel_map_id` 去重（后续任务重复同样不标注、不计入 issue）。
- 补充：若 `pixel_map_id` 不同，但 `frame_rect_str` 相同且 `rendered_image_info_str` 中的 `Width/Height/Row Stride/Row Bytes/Byte Count` 全相同，也会视为同一张图并去重。
