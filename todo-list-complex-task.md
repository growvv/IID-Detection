# Complex Taskbank Upgrade — TODO

目标：升级 `scripts/harmony_app_taskbank_important.py` 中 `IMPORTANT_APPS_TASKBANK50` 的任务质量：
- 每个功能域 5 条任务改为 **难度 1~5**（更复杂、跨页面、深入到更深层状态）
- 清理任务文本中的限制措辞：`（不要更改）`、`（不要开启）`、`返回`、`(不发布)`、`（如有）` 等
- 把任务里“或/或者”的可选项改成“和/分别/依次”的必做项
- 保持校验约束：每个 app 50 条、覆盖 taxonomy、内部不重复、与 `IMPORTANT_APPS_OLD10` 不重复

## TODO（逐一完成）

- [x] 1. 盘点现有 taskbank 的问题与约束（50/10/去重/area 覆盖/runner 校验）
- [x] 2. 定义 5 级难度写法模板：从浅层浏览 → 跨页面链路 → 深层设置/规则/历史/管理页
- [x] 3. 更新 taxonomy 文案，去掉 area 名称里的括号限制（保证校验 area 严格匹配）
- [x] 4. 重写 10 个 important apps 的 `TASKBANK50`（每个 area = 难度1~5）
  - [x] 支付宝 `com.alipay.mobile.client`
  - [x] 微信 `com.tencent.wechat`
  - [x] 淘宝 `com.taobao.taobao4hmos`
  - [x] 京东 `com.jd.hm.mall`
  - [x] 美团 `com.sankuai.hmeituan`
  - [x] 抖音 `com.ss.hm.ugc.aweme`
  - [x] 今日头条 `com.ss.hm.article.news`
  - [x] 小红书 `com.xingin.xhs_hos`
  - [x] B站 `yylx.danmaku.bili`
  - [x] 高德 `com.amap.hmapp`
- [x] 5. 清理任务文本：移除 `（不要更改）/（不要开启）/返回/(不发布)/(如有)` 等限制措辞
- [x] 6. 将“或/或者”改为“和/分别/依次”，避免可选分支导致覆盖不确定
- [x] 7. 交叉验证：50 条数量、area 覆盖、内部去重、与 OLD10 去重、关键字禁用检查
- [x] 8. 运行 `scripts/batch_harmony_app_tester_KTask.py` 重要应用 dry-run，确认 runner 侧校验通过

