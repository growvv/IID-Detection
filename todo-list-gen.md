# TODO: Generate 50-task banks + better guard prefix

## Goals
- Prefix/guard uses **app中文名 + bundleName** and strongly discourages cross-app actions.
- Build/maintain **bundleName -> 中文名** mapping (prefer deriving from `phone_agent/config/apps_harmonyos.py`).
- For each app, generate **50 read-only tasks** that cover main features/pages with minimal overlap (orthogonal) and good coverage.
- Add a lightweight **orthogonality/coverage checker** so task lists don’t drift.

## Checklist
- [x] Locate all “task guard/prefix” definitions and usages (task mode + ktask mode).
- [x] use subagent: Design bundleName→中文名 mapping strategy (invert `APP_PACKAGES`, pick canonical name, add overrides for missing bundles).
- [x] Implement `get_app_name_cn(bundle)` (or similar) and update guard prefix to: `你正在测试鸿蒙应用《{中文名}》（bundleName: ...）...`
- [x] Fix bundle categorization false-positives (e.g. `"ting"` matching `"meeting"`) consistently in both task generators.
- [x] use subagent: Draft category→areas taxonomy (home/search/detail/profile/settings/permissions/notifications/… + category-specific areas).
- [x] Implement 50-task generation per app:
  - [x] Special-case obvious app types from bundle/app名（会议/地图/支付/电商/短视频/新闻/社交…）并补齐缺失页面任务
  - [x] Default to category templates when app-specific signals are weak
  - [x] Ensure every task is “read-only” and avoids irreversible actions
- [x] Implement orthogonality + coverage checks:
  - [x] Dedup/near-dup detection (normalized text + similarity threshold)
  - [x] Coverage report per app (areas covered, missing areas, count==50)
  - [x] Auto-adjust (replace duplicates / fill missing areas) until stable
- [x] Integrate into existing flows:
  - [x] `scripts/batch_harmony_app_tester.py` task mode uses 50-task generator
  - [x] `scripts/batch_harmony_app_tester_KTask.py` task mode uses the same mapping/guard and 50-task generator (reuse curated taskbank when present)
- [x] Validation
  - [x] Generate tasks for `com.tencent.meeting.app` and confirm no “推荐/播放”类任务误导 + 50 tasks output
  - [ ] Run a dry-run / quick run on device to ensure no cross-app `Launch(抖音)` is suggested/executed under task mode
