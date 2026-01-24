# 分析脚本（analysis/）

本目录用于对批量测试产物（`docs/deploy/web_runs/<batch_ts>/...`）做离线统计分析，并输出表格/图片/报告。

## 快速开始

以你本次批量目录为例：

```bash
source .venv/bin/activate
python analysis/analyze_batch_image_size.py \
  --batch-dir docs/deploy/web_runs/20260104_131345 \
  --out-dir analysis/20260104_131345 \
  --export-samples 30
```

输出：

- `analysis/20260104_131345/report.md`
- `analysis/20260104_131345/data/*.csv` / `*.json`
- `analysis/20260104_131345/plots/*.png`
- `analysis/20260104_131345/samples/index.md`（可选，截图样例）

## 统计：issue 随 step_index 变化

从合并产物（例如 `docs/deploy/batch_app_test/image_size_merged_*.json`）统计：

- `issue_count` 随 `step_index` 的变化（频率图）
- `excess_mb` 之和随 `step_index` 的变化（频率图）

```bash
python analysis/step_index_issue_stats.py \
  --input docs/deploy/batch_app_test/image_size_merged_20260105_175023.json \
  --out-dir analysis/batch_app_test_step_index_20260105_175023 \
  --title-prefix batch_app_test
```

输出：

- `analysis/batch_app_test_step_index_20260105_175023/plots/issues_count_by_step_index.png`
- `analysis/batch_app_test_step_index_20260105_175023/plots/issues_excess_mb_sum_by_step_index.png`
- `analysis/batch_app_test_step_index_20260105_175023/data/issues_by_step_index.csv`

## 统计：按多种规则去重（app 粒度）

对批量目录（例如 `docs/deploy/web_runs/20260105_175023-all`）下每个 app 的所有 task，汇总 `image_size_all_issues.json`，并在 app 粒度统计去重后的 issue（同时输出报告、Top10 case、CDF 图）。

去重规则：

1. 仅 `pixel_map_id`
2. 仅 `node_id`
3. 仅 `frameRectStr`（来自 `frame_rect_str` / `node_attributes.frameRectStr`）
4. 仅 `path`（节点路径）
5. `pixel_map_id` + `bounds_rect`（允许 ±1px 误差）
6. `node_id` + `bounds_rect`（允许 ±1px 误差）

```bash
python analysis/analyze_batch_image_size_dedup.py \
  --batch-dir docs/deploy/web_runs/20260105_175023-all \
  --out-dir analysis/20260105_175023-all_dedup \
  --tol-px 1
```

输出：

- `analysis/20260105_175023-all_dedup/stats_*.json`：每种去重规则 1 份（含全局统计、Top10）
- `analysis/20260105_175023-all_dedup/report_*.md`：每种去重规则 1 份（含统计量、app 排序、Top10）
- `analysis/20260105_175023-all_dedup/plots/cdf_*.png`：`excess_mb` / `ratio_x` 的 CDF 图

## AI 场景/区域/组件分析（可选）

在完成上面的统计分析后（已生成 `data/unique_issues.json`，包含截图 + 单个 issue + step_thinking），可用多模态模型对每个 issue 做 task/scene/region/component 归类，再汇总生成报告：

```bash
source .venv/bin/activate
python analysis/ai_scene_analyze.py \
  --analysis-dir analysis/20260104_131345 \
  --out-dir analysis/20260104_131345/ai_scene_qwen \
  --base-url http://211.71.15.50:8103/v1/ \
  --model Qwen/Qwen3-VL-8B-Instruct \
  --max-issues-per-app 20 \
  --workers 6
```

产物：

- `analysis/20260104_131345/ai_scene_qwen/report.md`
- `analysis/20260104_131345/ai_scene_qwen/data/issues_labeled.csv`
- `analysis/20260104_131345/ai_scene_qwen/raw/<bundle>/*.txt|.json`（模型原始输出与解析结果，便于回溯）

## Sankey：issue 发生模式（app -> scene -> region_component）

基于已标注的 `issues_labeled.json` 生成 Sankey（同时导出 links/triples CSV 便于二次分析）：

```bash
python analysis/sankey_issue_pattern.py \
  --input analysis/20260105_175023/ai_scene_qwen/data/issues_labeled.json \
  --out-dir analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component \
  --metric count
```

按浪费内存（`excess_mb` 之和）加权：

```bash
python analysis/sankey_issue_pattern.py \
  --input analysis/20260105_175023/ai_scene_qwen/data/issues_labeled.json \
  --out-dir analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component \
  --metric excess_mb_sum
```

输出：

- `analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component/plots/sankey_app_scene_region_component_count.png`
- `analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component/plots/sankey_app_scene_region_component_excess_mb_sum.png`
- `analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component/data/links_app_to_scene.csv`
- `analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component/data/links_scene_to_region_component.csv`
- `analysis/20260105_175023/ai_scene_qwen/sankey_app_scene_region_component/data/triples.csv`

## Web 人工验收（可选）

在生成 `analysis/<batch>/ai_scene_qwen/` 后，可用 Next.js 页面查看“标注截图 + 输入信息（节选）+ AI 打标”：

```bash
cd web
npm ci
npm run dev
```

打开：

- `http://localhost:3000/analysis`

提示：`ai_scene_analyze.py` 运行过程中会持续写入 `ai_scene_qwen/raw/<bundle>/*.json` 缓存，Web 页面也会自动从 `raw/` 中读取已完成的部分，方便边跑边验收。

如需自定义分析目录：

- `AUTOGLM_ANALYSIS_ROOT=analysis npm run dev`
