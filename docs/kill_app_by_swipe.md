# Kill App by Swipe 功能文档

## 概述

通过模拟 HarmonyOS 手势操作来关闭后台应用。该方法从屏幕底部中间向上滑动触发最近任务视图，然后点击删除图标关闭所有后台应用。

## 实现原理

### 手势参数（基于屏幕比例）

| 步骤 | 操作 | X坐标 | Y坐标 | 说明 |
|------|------|-------|-------|------|
| 1 | 滑动起点 | 50% | 99.6% | 屏幕底部中心 |
| 1 | 滑动终点 | 50% | 80% | 屏幕中下部 |
| 2 | 点击删除 | 50% | 90% | 删除图标位置 |

### 核心代码

```python
def kill_app_by_swipe(
    device_id: str | None = None,
    screen_width: int = 1216,
    screen_height: int = 2688,
    delay: float = 0.5,
) -> None:
    # Step 1: 从底部向上滑动触发任务视图
    start_x = int(screen_width * 0.5)
    start_y = int(screen_height * 0.996)
    end_x = start_x
    end_y = int(screen_height * 0.8)

    # uitest uiInput swipe 命令，速度 500ms
    hdc shell uitest uiInput swipe {start_x} {start_y} {end_x} {end_y} 500

    # Step 2: 点击删除图标
    delete_x = int(screen_width * 0.5)
    delete_y = int(screen_height * 0.9)

    hdc shell uitest uiInput click {delete_x} {delete_y}
```

## 批量测试脚本参数

`batch_harmony_app_tester.py` 新增两个参数控制后台清理行为：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--clear-before-task` | 关闭 | 每个任务开始前清理后台应用 |
| `--clear-between-apps` | 关闭 | 切换到不同 app 时清理后台（仅在非 shuffle 模式下生效） |

### 使用示例

```bash
# 默认不清理后台
python scripts/batch_harmony_app_tester.py --mode task

# 每个任务前清理后台
python scripts/batch_harmony_app_tester.py --mode task --clear-before-task

# 切换 app 时清理后台
python scripts/batch_harmony_app_tester.py --mode task --clear-between-apps
```

## 测试脚本

`scripts/test_kill_by_swipe.py` 用于验证滑动关闭功能：

```bash
python scripts/test_kill_by_swipe.py [device_id] [screen_width] [screen_height]
```

会生成 `before_kill_swipe.png` 和 `after_kill_swipe.png` 截图用于验证效果。

## 适配说明

- 默认屏幕尺寸：1216x2688（华为设备）
- 所有坐标使用屏幕比例计算，可适配不同分辨率设备
- 如需适配其他设备，调整 `screen_width` 和 `screen_height` 参数即可
