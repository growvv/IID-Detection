# Phone Agent 任务执行流程技术文档

## 概述

Phone Agent 是一个基于视觉语言模型 (VLM) 的手机自动化代理系统，能够理解屏幕截图并生成操作指令来完成用户任务。本文档详细描述了任务执行的完整流程。

## 1. 系统架构

```
┌─────────────────────────────────────────────────────────────┐
│                        用户任务                              │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                      PhoneAgent                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────┐  │
│  │ AgentConfig │  │ ModelClient │  │   ActionHandler     │  │
│  └─────────────┘  └─────────────┘  └─────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
        ┌──────────┐   ┌──────────┐   ┌──────────┐
        │   ADB    │   │   HDC    │   │   iOS    │
        │ (Android)│   │(HarmonyOS│   │(XCTest)  │
        └──────────┘   └──────────┘   └──────────┘
```

### 核心组件

| 组件 | 文件路径 | 职责 |
|------|----------|------|
| PhoneAgent | `phone_agent/agent.py` | 主循环控制、上下文管理 |
| ModelClient | `phone_agent/model/client.py` | VLM 模型交互 |
| ActionHandler | `phone_agent/actions/handler.py` | 操作解析与执行 |
| DeviceFactory | `phone_agent/device_factory.py` | 设备抽象层 |

## 2. System Prompt 设计

### 2.1 Prompt 结构

System Prompt 定义在 `phone_agent/config/prompts_zh.py`（中文）和 `prompts_en.py`（英文）中。

```python
SYSTEM_PROMPT = (
    "今天的日期是: " + formatted_date + """
你是一个智能体分析专家，可以根据操作历史和当前状态图执行一系列操作来完成任务。
你必须严格按照要求输出以下格式：
<think>{think}</think>
<answer>{action}</answer>
...
"""
)
```

### 2.2 输出格式要求

模型必须输出两部分：
- `<think>`: 推理说明，解释为什么选择这个操作
- `<answer>`: 具体操作指令

## 3. 操作定义

### 3.1 基础操作列表

| 操作 | 语法 | 说明 |
|------|------|------|
| Launch | `do(action="Launch", app="xxx")` | 启动应用 |
| Tap | `do(action="Tap", element=[x,y])` | 点击坐标 (0-999) |
| Type | `do(action="Type", text="xxx")` | 输入文本 |
| Swipe | `do(action="Swipe", start=[x1,y1], end=[x2,y2])` | 滑动手势 |
| Back | `do(action="Back")` | 返回上一页 |
| Home | `do(action="Home")` | 返回主屏幕 |
| Wait | `do(action="Wait", duration="x seconds")` | 等待加载 |
| Long Press | `do(action="Long Press", element=[x,y])` | 长按 |
| Double Tap | `do(action="Double Tap", element=[x,y])` | 双击 |
| Take_over | `do(action="Take_over", message="xxx")` | 请求用户接管 |
| finish | `finish(message="xxx")` | 结束任务 |

### 3.2 坐标系统

- 坐标范围: (0, 0) 到 (999, 999)
- 左上角为原点
- 相对坐标会在执行时转换为绝对像素坐标

```python
# phone_agent/actions/handler.py:110-116
def _convert_relative_to_absolute(
    self, element: list[int], screen_width: int, screen_height: int
) -> tuple[int, int]:
    x = int(element[0] / 1000 * screen_width)
    y = int(element[1] / 1000 * screen_height)
    return x, y
```

## 4. 任务执行主循环

### 4.1 执行流程

```
┌─────────────────────────────────────────────────────────────┐
│                     PhoneAgent.run(task)                     │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  1. 初始化上下文 (_context = [])                             │
│  2. 重置步数计数器 (_step_count = 0)                         │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  3. 执行第一步 _execute_step(task, is_first=True)           │
│     - 添加 System Prompt                                     │
│     - 添加用户任务 + 截图                                    │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  4. 循环执行直到完成或达到最大步数                           │
│     while step_count < max_steps:                            │
│         result = _execute_step(is_first=False)               │
│         if result.finished: break                            │
└─────────────────────────────────────────────────────────────┘
```

### 4.2 单步执行详情 (`_execute_step`)

```python
# phone_agent/agent.py:136-243
def _execute_step(self, user_prompt=None, is_first=False) -> StepResult:
    # 1. 截取当前屏幕
    screenshot = device_factory.get_screenshot(device_id)
    current_app = device_factory.get_current_app(device_id)

    # 2. 构建消息
    if is_first:
        # 添加 System Prompt
        self._context.append(MessageBuilder.create_system_message(system_prompt))
        # 添加用户任务 + 截图
        self._context.append(MessageBuilder.create_user_message(
            text=f"{user_prompt}\n\n{screen_info}",
            image_base64=screenshot.base64_data
        ))
    else:
        # 只添加新截图和屏幕信息
        self._context.append(MessageBuilder.create_user_message(
            text=f"** Screen Info **\n\n{screen_info}",
            image_base64=screenshot.base64_data
        ))

    # 3. 调用模型
    response = self.model_client.request(self._context)

    # 4. 解析操作
    action = parse_action(response.action)

    # 5. 移除图片节省空间
    self._context[-1] = MessageBuilder.remove_images_from_message(self._context[-1])

    # 6. 执行操作
    result = self.action_handler.execute(action, screenshot.width, screenshot.height)

    # 7. 添加助手响应到上下文
    self._context.append(MessageBuilder.create_assistant_message(
        f"<think>{response.thinking}</think><answer>{response.action}</answer>"
    ))

    return StepResult(...)
```

## 5. 模型交互

### 5.1 消息格式

使用 OpenAI 兼容的消息格式：

```python
# System Message
{"role": "system", "content": "System Prompt..."}

# User Message (带图片)
{
    "role": "user",
    "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}},
        {"type": "text", "text": "任务描述\n\n{\"current_app\": \"微信\"}"}
    ]
}

# Assistant Message
{"role": "assistant", "content": "<think>...</think><answer>do(action=...)</answer>"}
```

### 5.2 流式响应处理

```python
# phone_agent/model/client.py:71-140
stream = self.client.chat.completions.create(
    messages=messages,
    model=self.config.model_name,
    stream=True,
)

# 实时打印 thinking 部分，隐藏 action 部分
for chunk in stream:
    content = chunk.choices[0].delta.content
    if not in_action_phase:
        # 检测 action 标记
        if "finish(message=" in buffer or "do(action=" in buffer:
            in_action_phase = True
        else:
            print(buffer, end="", flush=True)
```

### 5.3 响应解析

```python
# phone_agent/model/client.py:176-216
def _parse_response(self, content: str) -> tuple[str, str]:
    # 规则 1: 检查 finish(message=
    if "finish(message=" in content:
        parts = content.split("finish(message=", 1)
        return parts[0].strip(), "finish(message=" + parts[1]

    # 规则 2: 检查 do(action=
    if "do(action=" in content:
        parts = content.split("do(action=", 1)
        return parts[0].strip(), "do(action=" + parts[1]

    # 规则 3: 回退到 XML 标签解析
    if "<answer>" in content:
        ...
```

## 6. 历史记录管理

### 6.1 上下文结构

```
_context = [
    {system_prompt},           # 固定的系统提示
    {user: task + screenshot1}, # 第1步：任务 + 截图
    {assistant: think + action},# 第1步：模型响应
    {user: screenshot2},        # 第2步：新截图
    {assistant: think + action},# 第2步：模型响应
    ...
]
```

### 6.2 图片优化

为节省上下文空间，每步执行后会移除历史消息中的图片：

```python
# phone_agent/agent.py:204-205
self._context[-1] = MessageBuilder.remove_images_from_message(self._context[-1])
```

只保留最新截图，历史截图被移除，但文本描述保留。

## 7. 错误恢复机制

### 7.1 System Prompt 中的规则

```
规则 2: 如果进入到了无关页面，先执行 Back
规则 3: 如果页面未加载出内容，最多连续 Wait 三次，否则执行 Back 重新进入
规则 4: 如果页面显示网络问题，需要重新加载，请点击重新加载
规则 14: 执行下一步操作前请一定要检查上一步的操作是否生效
规则 15: 如果滑动不生效，请调整起始点位置，增大滑动距离重试
规则 17: 如果没有合适的搜索结果，返回上一级尝试重新搜索
规则 18: 结束任务前请仔细检查任务是否完整准确的完成
```

### 7.2 操作失败处理

```python
# phone_agent/agent.py:207-217
try:
    result = self.action_handler.execute(action, width, height)
except Exception as e:
    # 操作失败时，生成 finish 操作并返回错误信息
    result = self.action_handler.execute(
        finish(message=str(e)), width, height
    )
```

### 7.3 模型错误处理

```python
# phone_agent/agent.py:172-187
try:
    response = self.model_client.request(self._context)
except Exception as e:
    return StepResult(
        success=False,
        finished=True,
        action=None,
        thinking="",
        message=f"Model error: {e}",
    )
```

### 7.4 解析失败处理

```python
# phone_agent/agent.py:189-195
try:
    action = parse_action(response.action)
except ValueError:
    # 解析失败时，将原始响应作为 finish message
    action = finish(message=response.action)
```

## 8. 敏感操作确认

### 8.1 确认机制

对于涉及财产、支付、隐私等敏感操作，需要用户确认：

```python
# phone_agent/actions/handler.py:139-145
if "message" in action:
    if not self.confirmation_callback(action["message"]):
        return ActionResult(
            success=False,
            should_finish=True,
            message="User cancelled sensitive operation",
        )
```

### 8.2 接管机制

对于需要用户手动操作的场景（如登录、验证码）：

```python
# phone_agent/actions/handler.py:235-239
def _handle_takeover(self, action, width, height) -> ActionResult:
    message = action.get("message", "User intervention required")
    self.takeover_callback(message)
    return ActionResult(True, False)
```

## 9. 遍历模式

### 9.1 探索模式 (Explore)

用于 UI 遍历测试，定义在 `phone_agent/traversal_modes.py`：

```python
def make_explore_prompt_cn(*, bundle=None, seed=None) -> str:
    return (
        "你正在做探索式 UI 遍历测试。"
        "目标：自由、随机地浏览应用尽可能多的页面/功能入口，增加覆盖面。\n"
        "约束：\n"
        "1) 避免不可逆操作：登录、注册、支付、下单...\n"
        "2) 如遇权限弹窗，优先点"取消/暂不/稍后"...\n"
        ...
    )
```

### 9.2 Monkey 模式

随机操作模式，用于压力测试：

```python
@dataclass(frozen=True)
class MonkeyConfig:
    tap_weight: float = 0.65      # 点击权重
    swipe_weight: float = 0.20    # 滑动权重
    back_weight: float = 0.10     # 返回权重
    home_weight: float = 0.05     # 主页权重
```

## 10. 性能指标

模型客户端会记录以下性能指标：

```python
@dataclass
class ModelResponse:
    thinking: str
    action: str
    raw_content: str
    time_to_first_token: float | None    # 首 token 时间
    time_to_thinking_end: float | None   # thinking 结束时间
    total_time: float | None             # 总推理时间
```

## 11. 多设备支持

### 11.1 设备类型

```python
class DeviceType(Enum):
    ADB = "adb"      # Android
    HDC = "hdc"      # HarmonyOS
    IOS = "ios"      # iPhone
```

### 11.2 设备工厂模式

通过 `DeviceFactory` 抽象不同设备的操作：

```python
device_factory = get_device_factory()
device_factory.tap(x, y, device_id)
device_factory.swipe(x1, y1, x2, y2, device_id)
device_factory.get_screenshot(device_id)
```

## 12. 配置参数

### 12.1 Agent 配置

```python
@dataclass
class AgentConfig:
    max_steps: int = 100           # 最大步数
    device_id: str | None = None   # 设备 ID
    lang: str = "cn"               # 语言
    system_prompt: str | None = None
    verbose: bool = True           # 详细输出
```

### 12.2 Model 配置

```python
@dataclass
class ModelConfig:
    base_url: str = "http://localhost:8000/v1"
    api_key: str = "EMPTY"
    model_name: str = "autoglm-phone-9b"
    max_tokens: int = 3000
    temperature: float = 0.0
    top_p: float = 0.85
    frequency_penalty: float = 0.2
```

## 13. 完整执行示例

```
用户任务: "打开微信，给张三发送消息：你好"

Step 1:
  截图: [主屏幕]
  Thinking: 当前在主屏幕，需要先启动微信
  Action: do(action="Launch", app="微信")

Step 2:
  截图: [微信首页]
  Thinking: 微信已打开，需要搜索联系人张三
  Action: do(action="Tap", element=[500, 80])  # 点击搜索框

Step 3:
  截图: [搜索页面]
  Thinking: 搜索框已激活，输入张三
  Action: do(action="Type", text="张三")

Step 4:
  截图: [搜索结果]
  Thinking: 找到张三，点击进入聊天
  Action: do(action="Tap", element=[500, 200])

Step 5:
  截图: [聊天页面]
  Thinking: 进入聊天页面，点击输入框
  Action: do(action="Tap", element=[400, 950])

Step 6:
  截图: [输入框激活]
  Thinking: 输入框已激活，输入消息
  Action: do(action="Type", text="你好")

Step 7:
  截图: [消息已输入]
  Thinking: 消息已输入，点击发送按钮
  Action: do(action="Tap", element=[950, 950])

Step 8:
  截图: [消息已发送]
  Thinking: 消息已成功发送，任务完成
  Action: finish(message="已成功给张三发送消息：你好")
```

## 14. 总结

Phone Agent 的任务执行流程可以概括为：

1. **初始化**: 加载 System Prompt，准备上下文
2. **感知**: 截取屏幕，获取当前应用信息
3. **决策**: 将截图和历史发送给 VLM，获取下一步操作
4. **执行**: 解析操作指令，通过设备接口执行
5. **反馈**: 将执行结果加入上下文，继续下一轮
6. **终止**: 达到目标或最大步数时结束

整个系统通过 VLM 的视觉理解能力和精心设计的 Prompt，实现了对手机 UI 的智能自动化操作。
