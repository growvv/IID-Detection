# TODO: Custom 20-task list per app

- [x] Create/refresh this TODO list
- [x] use subagent: Analyze `events.ndjson` and confirm why it launched other apps
- [x] use subagent: Draft 20-task templates for system apps (设置/文件/浏览器/相机/图库/日历/时钟/天气/音乐/视频/应用市场等)
- [x] use subagent: Draft 20-task templates for third-party apps (电商/短视频/资讯/地图/出行/运营商/办公/AI等)
- [x] Decide the single taskbank file path/format (bundleName + 中文名 + 20 tasks)
- [x] Add `bundleName -> 中文名` mapping (if missing) and wire it into `make_task_guard()`
- [x] Create the single taskbank file with 20 tasks for every bundle in `BUNDLE_TO_APP_NAME_CN`
- [x] Implement a loader/parser for the taskbank file
- [x] Update `generate_tasks()` to prefer the custom 20-task bank (fallback to legacy tasks if missing)
- [x] Add validation (per bundle: exactly 20 tasks, de-dup, read-only constraints)
- [x] Run a quick local validation script and spot-check a few apps
