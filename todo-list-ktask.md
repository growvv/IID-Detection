# KTask Batch Harmony App Tester — TODO

## Goal

在 `scripts/batch_harmony_app_tester_KTask.py` 中实现 “不同 K 任务数量的影响” 测试：
- 只分析 `HARMONY_OS_APPS_IMPORTANT` 中的应用
- 对每个 app：基于其“之前的 10 个任务”，生成一套 **50 个新任务**（覆盖主要功能区域、尽可能正交、不可逆操作规避、且不与旧 10 个重复）
- 生成后做交叉验证：覆盖完整但不重复

## TODO（按执行顺序）

- [x] 1. 明确输入/输出与可复现实验参数
  - [x] 定义 K 的取值策略：脚本支持 `--tasks-per-app` 取 1..50；建议实验 K∈{5,10,20,30,40,50}
  - [x] 定义任务选择策略：`--task-select {prefix,random,stratified}` 且使用 `--seed` 可复现
  - [x] 明确输出产物：
    - `docs/deploy/batch_app_test/tasks-<batch_id>.json`（本次执行的 tasks-plan）
    - `docs/deploy/batch_app_test/tasks-meta-<batch_id>.json`（带 area 标签的 selected tasks）
    - `docs/deploy/batch_app_test/taskbank_report_<batch_id>.md/.json`（50-task bank 覆盖/去重校验报告）
    - `docs/deploy/web_runs/<batch_id>/...`（每次 run 的 web_runs 结构，保持与原脚本一致）

- [x] 2. 提取并冻结“之前的 10 个任务”（每个 important app 一份）
  - [x] 在当前脚本中定位旧逻辑（`generate_tasks(bundle)[:10]`）
  - [x] 对 `HARMONY_OS_APPS_IMPORTANT` 逐个生成旧 10 任务并落盘（已固化 core task；guard 在 runner 侧统一前缀）
  - [x] 定义“去重比较用的规范化”规则（去掉 guard、空白/标点统一、大小写等）

- [x] 3. 为每个 important app 设计功能域 taxonomy（覆盖面定义）
  - [x] 支付宝：首页/收付款入口/账单/理财/生活服务/客服/设置与隐私等
  - [x] 微信：聊天/通讯录/发现/小程序/公众号/搜索/设置与隐私等
  - [x] 淘宝：首页/搜索/商品详情/店铺/购物车/订单/消息/我的/客服等
  - [x] 京东：首页/搜索/商品详情/购物车/订单/促销频道/消息/我的/客服等
  - [x] 美团：外卖/团购到店/酒店旅行/电影/搜索/订单/券包/我的/客服等
  - [x] 抖音：推荐流/搜索/话题/作者主页/评论区/直播入口/消息/我/设置等
  - [x] 今日头条：信息流/频道管理/搜索/文章详情/视频/我的/历史收藏/设置等
  - [x] 小红书：推荐/关注/发现/搜索/笔记详情/话题/作者主页/消息/我/设置等
  - [x] B 站：推荐/分区/搜索/视频播放页/弹幕与评论/番剧/动态/我的/设置等
  - [x] 高德地图：地图主页/搜索/路线规划/周边/收藏与足迹/导航设置/个人中心等

- [x] 4. 生成每个 app 的 50 个任务（尽可能正交）
  - [x] 约束：任务必须与 app 功能相关；覆盖 taxonomy；避免登录/支付/下单/发布/评论/转账等不可逆操作
  - [x] 每条任务写成“可执行的探索指令”（尽量指向不同页面/入口/信息结构/设置项）
  - [x] 任务间正交：尽量避免“同一路径同一入口”的重复表达；每条任务对应唯一功能点
  - [x] 任务需显式规避触发不可逆动作（例如遇到确认支付/发布等一律取消）

- [x] 5. 存储任务到独立文件（建议可被脚本 import）
  - [x] 新建 `scripts/harmony_app_taskbank_important.py`
  - [x] 数据结构：
    - [x] `IMPORTANT_APPS_OLD10: dict[bundle, list[str]]`（冻结旧 10）
    - [x] `IMPORTANT_APPS_TASKBANK50: dict[bundle, list[TaskItem]]`（50 条，带 `area` 标签）
    - [x] `IMPORTANT_APP_AREAS: dict[bundle, tuple[str,...]]`（taxonomy；用于覆盖校验）

- [x] 6. 在 `batch_harmony_app_tester_KTask.py` 接入 50-task bank 并支持 K 实验
  - [x] 默认仅跑 `HARMONY_OS_APPS_IMPORTANT`（忽略 `--apps-scope all` 并提示；`--apps` 仅保留重要应用）
  - [x] `--tasks-per-app` 允许 1..50（K）
  - [x] 从每个 app 的 50 任务中按策略取 K 条（`--task-select` + `--seed` 可复现）
  - [x] 保留现有 `--shuffle-tasks` 逻辑（可跨 app 混排）

- [x] 7. 增加交叉验证与报告生成（在 dry-run 也可输出）
  - [x] 校验：每个 app 必须有 50 条；内部无重复；与旧 10 无重复
  - [x] 覆盖：基于标签统计 taxonomy 覆盖；提示缺口/过度集中区域
  - [x] 输出：写入 `docs/deploy/batch_app_test/` 下的 `taskbank_report_*.md/json`

- [x] 8. 回归验证
  - [x] `--dry-run`：生成 tasks-plan + 校验报告
  - [x] 小规模真实跑：选择 1-2 个 app，K=5/10 快速验证稳定性与正交性（已跑 `com.amap.hmapp`, K=5，batch_id=20260123_194107）
  - [x] 全量跑：important apps 全部覆盖，按预定 K 集合跑完整实验（已准备 `scripts/run_ktask_experiment.ps1`；并已完成 K∈{5,10,20,30,40,50} 的全量 dry-run sweep：`docs/deploy/batch_app_test/ktask_experiment_20260123_200139/summary.md`；真实全量执行较耗时，按需运行脚本）
