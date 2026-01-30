from __future__ import annotations

"""
Generic 50-task generator for HarmonyOS apps.

Design goals:
- Produce 50 "read-only" tasks per bundle.
- Prefer orthogonality (low overlap) and broad page/feature coverage.
- Allow app-specific specialization inferred from bundleName/appName.

Notes:
- Tasks here are core tasks only (no guard/prefix). Callers should prepend a
  stable per-bundle guard ending with "任务：" before executing.
"""

from dataclasses import dataclass
import re
from typing import Iterable


@dataclass(frozen=True)
class TaskItem:
    area: str
    task: str


_PUNCT_RE = re.compile(
    r"""[,\.\u3002\uff0c\uff0e;；:：、/\\|（）()\[\]{}【】<>《》“”"'‘’!?！？…·—\-]"""
)


def normalize_task_key(text: str) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"\s+", "", s)
    s = _PUNCT_RE.sub("", s)
    return s


def _segments(bundle: str) -> list[str]:
    b = (bundle or "").lower()
    return [p for p in b.replace("-", ".").replace("_", ".").split(".") if p]


def infer_task_kind(bundle: str, category: str, app_name_cn: str | None) -> str:
    seg = set(_segments(bundle))
    name = app_name_cn or ""

    if "meeting" in seg or "会议" in name:
        return "meeting"
    if "amap" in seg or "地图" in name:
        return "map"
    if "alipay" in seg or "支付宝" in name:
        return "payment"
    if "wechat" in seg or "微信" in name:
        return "wechat"
    if "aweme" in seg or "抖音" in name:
        return "short_video"

    return category


def _t(area: str, task: str) -> TaskItem:
    return TaskItem(area=area, task=task)


def _dedup(items: Iterable[TaskItem]) -> list[TaskItem]:
    out: list[TaskItem] = []
    seen: set[str] = set()
    for it in items:
        key = normalize_task_key(it.task)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(TaskItem(area=str(it.area or ""), task=str(it.task or "").strip()))
    return out


def _select(items: list[TaskItem], *, desired_count: int, expected_areas: tuple[str, ...]) -> list[TaskItem]:
    picked: list[TaskItem] = []
    used_keys: set[str] = set()

    def pick_one(pred) -> None:
        nonlocal picked, used_keys
        for it in items:
            if pred(it):
                key = normalize_task_key(it.task)
                if key and key not in used_keys:
                    used_keys.add(key)
                    picked.append(it)
                    return

    # Coverage first: try to include at least one task per expected area.
    for area in expected_areas:
        pick_one(lambda it, a=area: it.area == a)

    # Fill remaining in order.
    for it in items:
        if len(picked) >= desired_count:
            break
        key = normalize_task_key(it.task)
        if key and key not in used_keys:
            used_keys.add(key)
            picked.append(it)

    # Fallback: extremely defensive, should rarely be needed.
    while len(picked) < desired_count:
        n = len(picked) + 1
        it = _t("通用/补齐", f"补齐任务{n}：在应用内随机打开一个二级页面，确认页面加载后返回。")
        key = normalize_task_key(it.task)
        if key in used_keys:
            continue
        used_keys.add(key)
        picked.append(it)

    return picked[:desired_count]


def _common_items() -> list[TaskItem]:
    return [
        _t("通用/导航", "浏览首页/主界面，切换至少 3 个 Tab/频道，每个停留 2 秒后回到首页。"),
        _t("通用/列表", "在任意列表页向下滑动 3 屏，打开一个条目详情页后返回。"),
        _t("通用/搜索", "打开搜索入口，查看搜索历史/联想词；搜索“测试”，打开一个结果后返回。"),
        _t("通用/设置", "进入设置页，浏览隐私/权限/通知/账号与安全等入口后返回（不做关键修改）。"),
        _t("通用/关于", "进入关于/版本信息页，查看版本号、用户协议/隐私政策入口后返回。"),
        _t("通用/帮助", "打开帮助中心/客服/反馈入口，浏览常见问题后返回。"),
        _t("通用/分享", "尝试任意分享入口，弹出系统分享面板后立即取消并返回应用。"),
        _t("通用/消息", "打开消息/通知中心入口（如有），浏览列表后返回（不发送/不发布）。"),
        _t("通用/权限", "如遇到登录/授权/定位/通知权限弹窗，优先选择取消/暂不/稍后/返回。"),
        _t("通用/返回", "完成一次返回链路：首页 -> 任意二级页面 -> 返回首页，重复 2 次，确认返回栈稳定。"),
        _t("通用/刷新", "在支持下拉刷新的页面执行一次下拉刷新，观察加载状态/刷新反馈后返回。"),
        _t("通用/收藏历史", "打开收藏/历史/最近浏览入口（如有），查看页面结构后返回。"),
    ]


def _meeting_items() -> list[TaskItem]:
    return [
        _t("会议列表", "浏览会议首页/会议列表，向下滑动 3 屏，观察“最近会议/历史会议/我的会议”等模块。"),
        _t("会议列表", "在会议首页切换顶部/底部的不同模块（如会议/通讯录/消息/我的），每个停留 2 秒。"),
        _t("加入会议", "打开“加入会议/加入会议号”入口，查看输入框、历史记录、扫码/粘贴入口后返回。"),
        _t("加入会议", "在“加入会议”页点进“加入历史/最近加入”，浏览列表后返回。"),
        _t("加入会议", "打开“加入会议”页的扫码入口（如有），看到预览后立即返回（不扫码）。"),
        _t("发起会议", "打开“发起会议/快速会议/新会议”入口，浏览入会选项（音频/视频/入会静音等）后取消返回。"),
        _t("发起会议", "在“发起会议”页进入更多/高级设置（如有），查看会议安全/入会权限说明后返回。"),
        _t("发起会议", "打开“发起会议”页的邀请/分享入口（如有），弹出系统分享面板后取消返回。"),
        _t("预定/日程", "打开“预定会议/安排会议”入口，查看会议主题/时间/参会人/提醒等字段后取消返回。"),
        _t("预定/日程", "进入日程/会议日程页面（如有），切换日期并打开一条日程详情后返回。"),
        _t("预定/日程", "在预定会议页面查看会议设置项（入会密码/等候室/主持人权限等，如有）后返回。"),
        _t("会议设置", "进入会议设置/通用设置，浏览“入会时静音/入会时关闭视频/自动接听”等开关说明后返回。"),
        _t("会议设置", "进入会议设置中的“会议安全/隐私”相关页面（如有），浏览说明/帮助后返回。"),
        _t("音视频/设备", "进入音频设置，查看麦克风/扬声器选择入口与测试入口（如有）后返回。"),
        _t("音视频/设备", "进入视频设置，查看摄像头选择、背景/美颜/虚拟背景入口（如有）后返回。"),
        _t("音视频/设备", "进入网络检测/设备检测入口（如有），浏览检测页面结构后返回。"),
        _t("消息/通知", "进入消息/通知中心，切换不同分类（如系统通知/会议通知）并打开一条详情后返回。"),
        _t("通讯录/企业", "进入通讯录/联系人/企业组织入口（如有），浏览列表结构后返回（不发消息）。"),
        _t("通讯录/企业", "在通讯录页打开某个联系人/群组详情页（如可见）后返回（不添加/不邀请）。"),
        _t("个人中心", "进入“我的/个人中心”，浏览头像、昵称、会议号、设置入口等布局后返回。"),
        _t("个人中心", "打开“我的”页的账号与安全/绑定信息入口（如有），浏览后返回（不修改）。"),
        _t("个人中心", "打开“我的”页的隐私/协议入口（如有），打开隐私政策浏览一屏后返回。"),
        _t("邀请/分享", "找到“邀请参会/分享会议链接/复制会议号”入口（如有），只浏览不实际分享。"),
        _t("邀请/分享", "打开会议邀请二维码页面（如有），查看二维码展示与保存/分享入口后返回。"),
        _t("记录/历史", "进入会议记录/历史会议入口（如有），浏览列表并打开一条记录详情后返回。"),
        _t("记录/历史", "进入录制/云录制/会议纪要/转写入口（如有），只浏览说明页后返回。"),
        _t("设置/隐私", "进入通用设置，查看缓存/存储/清理入口（如有），只浏览不清理返回。"),
        _t("设置/隐私", "进入通知设置/提醒设置页面（如有），浏览后返回（不做关键修改）。"),
        _t("帮助/客服", "进入帮助与客服，搜索“会议”相关问题，打开一条帮助文档后返回。"),
        _t("关于", "进入关于页面，查看版本号、更新日志/检查更新入口（如有）后返回。"),
    ]


def _map_items() -> list[TaskItem]:
    keywords = ["北京南站", "上海虹桥站", "天安门", "医院", "停车场", "加油站", "咖啡", "地铁站"]
    items: list[TaskItem] = [
        _t("地图主页", "在地图主页缩放地图（放大/缩小各一次），拖动地图浏览 2 屏后回到主页。"),
        _t("地图主页", "切换地图主页的不同模式/图层入口（如有：2D/3D/卫星/路况），只浏览不保存返回。"),
        _t("搜索", "打开搜索入口，查看搜索历史/联想词后返回到地图主页。"),
        _t("地点详情", "从地图点击一个标注点打开地点详情页，浏览地址/电话/营业时间模块后返回。"),
        _t("地点详情", "在地点详情页进入“到这里/路线/导航”入口，进入路线页后返回（不开始导航）。"),
        _t("路线规划", "规划路线：从“当前位置”到任意推荐地点，切换驾车/步行/公交方案后返回。"),
        _t("路线规划", "在路线结果页查看避开拥堵/高速/收费等设置入口（如有），只浏览说明后返回。"),
        _t("周边/附近", "打开“附近/周边”入口，选择一个类目（如餐饮）进入列表，打开一条详情后返回。"),
        _t("公交/地铁", "进入公交/地铁入口（如有），查看线路/站点查询页面结构后返回。"),
        _t("收藏/足迹", "打开收藏/足迹/历史入口（如有），浏览列表结构后返回（不登录可跳过）。"),
        _t("离线地图", "进入离线地图/下载管理入口（如有），浏览页面后返回（不下载）。"),
        _t("设置/帮助", "进入设置/隐私/帮助入口，浏览定位权限与隐私条款相关说明后返回。"),
        _t("分享", "在地点详情页尝试分享位置，弹出系统分享面板后取消并返回应用。"),
    ]
    for kw in keywords:
        items.append(_t("搜索", f"使用搜索功能搜索“{kw}”，打开一个结果的地点详情页后返回。"))
    return items


def _keyword_search_items(area: str, keywords: list[str], *, hint: str) -> list[TaskItem]:
    return [_t(area, f"使用搜索功能搜索“{kw}”，{hint}") for kw in keywords]


def _ecommerce_items() -> list[TaskItem]:
    search_keywords = [
        "蓝牙耳机",
        "充电宝",
        "运动鞋",
        "口红",
        "电饭煲",
        "纸巾",
        "牛奶",
        "羽绒服",
        "手表",
        "显示器",
    ]
    items: list[TaskItem] = [
        _t("首页/频道", "浏览首页，切换至少 4 个频道/Tab（如推荐/秒杀/直播/会员），每个浏览一屏后返回。"),
        _t("分类", "进入分类页，选择一个类目进入列表，滑动 2 屏并打开一个商品详情后返回。"),
        _t("商品详情", "在商品详情页浏览图文详情/规格参数/售后说明模块后返回。"),
        _t("商品详情", "在商品详情页打开评价/问答模块（如有），浏览一屏后返回（不评论）。"),
        _t("店铺/品牌", "从商品详情进入店铺/品牌页，浏览店铺首页与商品列表后返回。"),
        _t("筛选/排序", "在搜索结果页尝试筛选与排序各一次，打开一个商品详情后返回。"),
        _t("购物车", "进入购物车/待购清单入口，查看页面结构后返回（不下单）。"),
        _t("订单/物流", "进入订单/物流入口（如有），浏览列表结构后返回（不登录可跳过）。"),
        _t("优惠/会员", "进入优惠券/会员中心入口（如有），浏览页面后返回（不领取/不购买）。"),
        _t("客服/帮助", "进入客服/帮助中心，浏览常见问题/售后规则后返回。"),
        _t("地址/支付", "找到地址管理/支付设置入口（如有），只浏览不保存返回（不登录可跳过）。"),
        _t("分享", "在商品详情页尝试分享，弹出系统分享面板后取消并返回应用。"),
    ]
    items.extend(
        _keyword_search_items(
            "搜索",
            search_keywords,
            hint="在结果页进行筛选/排序，打开一个商品详情并浏览后返回。",
        )
    )
    return items


def _finance_items() -> list[TaskItem]:
    keywords = ["账单", "客服", "银行卡", "理财", "保险", "生活缴费", "转账", "红包", "设置"]
    items: list[TaskItem] = [
        _t("首页", "浏览首页常用入口（转账/理财/信用卡等），只进入信息展示页不提交任何交易。"),
        _t("付款/收款", "进入付款码/收款码入口（如有），浏览二维码与设置入口后返回。"),
        _t("转账/红包", "进入转账/红包入口（如有），查看表单字段与限额说明后返回（不提交）。"),
        _t("账单/明细", "进入账单/明细入口（如有），按时间/类型筛选一次并打开一条详情后返回。"),
        _t("理财/保险", "进入理财/基金/保险列表，打开一个产品详情后返回（不购买）。"),
        _t("生活服务", "进入生活缴费/充值入口（如有），查看需要填写的信息字段后返回（不提交）。"),
        _t("消息/通知", "进入消息/公告/通知中心，打开一条消息详情后返回。"),
        _t("设置/安全", "进入设置/隐私/安全中心，浏览权限/设备管理/登录保护说明后返回。"),
        _t("帮助/客服", "进入帮助/客服入口，浏览常见问题并返回。"),
        _t("网点/地图", "进入网点/ATM/附近入口（如有），打开地图页后返回。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="查看搜索结果页结构后返回。"))
    return items


def _video_items() -> list[TaskItem]:
    keywords = ["美食", "旅行", "科技", "搞笑", "音乐", "体育", "电影", "游戏", "知识"]
    items: list[TaskItem] = [
        _t("推荐/首页", "浏览推荐/首页内容流，滑动 3 屏并打开一个内容详情/播放页后返回。"),
        _t("频道/分类", "切换至少 4 个频道/Tab（如关注/同城/推荐/热门），每个浏览一屏。"),
        _t("播放页", "在播放页停留 5 秒，查看简介/选集/相关推荐模块后返回。"),
        _t("评论/弹幕", "在播放页打开评论/弹幕区域（如有），只浏览不发布后返回。"),
        _t("历史/收藏", "进入历史/收藏入口（如有），浏览列表结构后返回（不登录可跳过）。"),
        _t("消息", "进入消息/通知入口（如有），浏览后返回。"),
        _t("设置/隐私", "进入设置/隐私/青少年模式入口（如有），只浏览说明后返回（不启用）。"),
        _t("分享", "在播放页尝试分享，弹出系统分享面板后取消并返回应用。"),
        _t("搜索", "打开搜索入口，查看热搜/历史并返回。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="打开一个结果进入播放页，停留 5 秒后返回。"))
    return items


def _audio_reading_items() -> list[TaskItem]:
    keywords = ["小说", "历史", "财经", "悬疑", "儿童", "助眠", "英语", "相声"]
    items: list[TaskItem] = [
        _t("首页/推荐", "浏览首页推荐内容，滑动 3 屏并打开一个内容详情页后返回。"),
        _t("分类/频道", "进入分类/频道页，选择一个分类进入列表并打开一个详情后返回。"),
        _t("播放/阅读", "进入播放/阅读页后停留 5 秒，查看章节/目录入口后返回。"),
        _t("书架/收藏", "进入书架/收藏入口（如有），浏览列表结构后返回（不登录可跳过）。"),
        _t("历史", "进入历史/最近播放入口（如有），浏览列表结构后返回。"),
        _t("下载/离线", "进入下载/离线入口（如有），浏览页面后返回（不下载）。"),
        _t("设置/隐私", "进入设置/隐私/关于入口，浏览后返回。"),
        _t("分享", "在详情页尝试分享，弹出系统分享面板后取消并返回应用。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="打开一个结果详情页并返回。"))
    return items


def _social_items() -> list[TaskItem]:
    keywords = ["上海", "美食", "穿搭", "旅行", "科技", "情感", "游戏"]
    items: list[TaskItem] = [
        _t("首页/内容流", "浏览首页内容流，滑动 3 屏并打开一个内容详情页后返回。"),
        _t("频道/Tab", "切换至少 4 个 Tab/频道（如关注/推荐/发现/同城），每个浏览一屏。"),
        _t("搜索", "打开搜索入口，查看热搜/历史后返回。"),
        _t("消息/通知", "进入消息/通知中心，浏览列表后返回（不发送/不发布）。"),
        _t("个人中心", "进入个人主页/我的页面，浏览设置/隐私/帮助入口后返回。"),
        _t("话题/榜单", "打开话题/榜单/热搜入口，进入列表并打开一个详情后返回。"),
        _t("分享", "在内容详情页尝试分享，弹出系统分享面板后取消并返回应用。"),
        _t("设置/隐私", "进入设置/隐私/关于入口，浏览后返回。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="打开一个结果详情页后返回。"))
    return items


def _productivity_items() -> list[TaskItem]:
    items: list[TaskItem] = [
        _t("首页/工作台", "浏览首页/工作台，切换至少 3 个模块入口（如消息/日历/文件），每个浏览一屏。"),
        _t("文件/文档", "进入文件/文档列表，打开一个条目详情页后返回（不编辑/不上传）。"),
        _t("搜索", "打开搜索入口，搜索“会议/文档”之一，浏览结果页后返回。"),
        _t("日历/日程", "进入日历/日程入口（如有），切换日期并打开一条日程详情后返回。"),
        _t("消息", "进入消息/通知中心，浏览列表后返回（不发送）。"),
        _t("设置/隐私", "进入设置/隐私/关于入口，浏览后返回。"),
        _t("帮助/客服", "进入帮助/客服/反馈入口，浏览常见问题后返回。"),
    ]
    return items


def _news_items() -> list[TaskItem]:
    keywords = ["科技", "体育", "财经", "热点", "娱乐"]
    items: list[TaskItem] = [
        _t("首页/推荐", "浏览首页资讯流，滑动 3 屏并打开一条新闻详情后返回。"),
        _t("频道", "切换至少 5 个频道（推荐/热点/视频/本地等），每个浏览一屏。"),
        _t("详情页", "在新闻详情页浏览评论/相关推荐区域（不评论）后返回。"),
        _t("我的", "进入我的/个人中心，浏览历史/收藏/设置入口后返回。"),
        _t("消息", "进入消息/通知入口（如有），浏览后返回。"),
        _t("设置/隐私", "进入设置/隐私/关于入口，浏览后返回。"),
        _t("分享", "在新闻详情页尝试分享，弹出系统分享面板后取消并返回应用。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="打开一个结果详情页后返回。"))
    return items


def _photo_video_edit_items() -> list[TaskItem]:
    keywords = ["滤镜", "证件照", "拼图", "修图", "模板"]
    items: list[TaskItem] = [
        _t("首页/功能", "浏览首页功能入口（修图/模板/相机/工具等），打开一个功能页后返回。"),
        _t("导入/相册", "打开相册/导入入口，看到选择图片界面后立即返回（避免访问隐私内容）。"),
        _t("模板/素材", "进入模板/素材/教程页，打开一个条目详情后返回。"),
        _t("设置/隐私", "进入设置/隐私/权限入口，浏览后返回。"),
        _t("帮助", "进入帮助/教程/客服入口，浏览后返回。"),
        _t("分享", "尝试任意分享入口，弹出系统分享面板后取消并返回应用。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="浏览搜索结果页后返回。"))
    return items


def _education_items() -> list[TaskItem]:
    keywords = ["数学", "英语", "语文", "物理", "化学"]
    items: list[TaskItem] = [
        _t("首页", "浏览首页，查看课程/练习/错题/工具等入口，打开一个入口后返回。"),
        _t("搜索", "打开搜索入口，搜索“数学”，打开一个结果详情页后返回。"),
        _t("课程/练习", "进入课程/练习列表，浏览一屏并打开一个详情页后返回（不提交）。"),
        _t("我的", "进入我的/个人中心，浏览设置/帮助入口后返回。"),
        _t("计划/打卡", "进入学习计划/打卡入口（如有），只浏览不提交后返回。"),
        _t("设置/隐私", "进入设置/隐私/关于入口，浏览后返回。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="浏览结果页后返回。"))
    return items


def _life_items() -> list[TaskItem]:
    keywords = ["外卖", "咖啡", "火锅", "酒店", "电影"]
    items: list[TaskItem] = [
        _t("首页/频道", "浏览首页，切换至少 4 个频道/入口（外卖/到店/酒店/电影等），每个浏览一屏。"),
        _t("搜索", "打开搜索入口，搜索“咖啡”，打开一家店铺/商品详情后返回。"),
        _t("订单", "进入订单/券包入口（如有），浏览列表结构后返回（不登录可跳过）。"),
        _t("附近", "进入附近/推荐列表，打开一个详情页后返回。"),
        _t("设置/帮助", "进入设置/帮助/客服入口，浏览后返回。"),
        _t("分享", "在详情页尝试分享，弹出系统分享面板后取消并返回应用。"),
    ]
    items.extend(_keyword_search_items("搜索", keywords, hint="浏览结果页后返回。"))
    return items


def _general_items() -> list[TaskItem]:
    return [
        _t("通用/导航", "浏览首页/主界面，切换至少 3 个 Tab/模块，每个停留 2 秒后回到首页。"),
        _t("通用/搜索", "打开搜索入口，搜索“测试”，打开一个结果详情页后返回。"),
        _t("通用/设置", "进入设置/关于/隐私政策入口，浏览后返回。"),
        _t("通用/帮助", "进入帮助/客服/反馈入口，浏览常见问题后返回。"),
    ]


def expected_areas_for(kind: str, category: str) -> tuple[str, ...]:
    if kind == "meeting":
        return (
            "会议列表",
            "加入会议",
            "发起会议",
            "预定/日程",
            "会议设置",
            "音视频/设备",
            "消息/通知",
            "通讯录/企业",
            "个人中心",
            "邀请/分享",
            "记录/历史",
            "设置/隐私",
            "帮助/客服",
            "关于",
        )
    if kind == "map":
        return (
            "地图主页",
            "搜索",
            "地点详情",
            "路线规划",
            "周边/附近",
            "公交/地铁",
            "收藏/足迹",
            "离线地图",
            "设置/帮助",
            "分享",
        )
    # Generic coverage: include all common areas first.
    return (
        "通用/导航",
        "通用/列表",
        "通用/搜索",
        "通用/设置",
        "通用/关于",
        "通用/帮助",
        "通用/分享",
        "通用/消息",
        "通用/权限",
        "通用/返回",
    )


def generate_taskbank50(bundle: str, *, category: str, app_name_cn: str | None = None) -> list[TaskItem]:
    # 1) Prefer curated bank when available.
    try:
        from scripts.harmony_app_taskbank_important import IMPORTANT_APPS_TASKBANK50  # type: ignore

        curated = IMPORTANT_APPS_TASKBANK50.get(bundle)
        if curated:
            # Convert to local TaskItem to keep the type stable for callers.
            items = [_t(getattr(it, "area", ""), getattr(it, "task", "")) for it in curated]
            items = _dedup(items)
            if len(items) >= 50:
                return items[:50]
    except Exception:
        pass

    kind = infer_task_kind(bundle, category, app_name_cn)

    items: list[TaskItem] = []
    items.extend(_common_items())

    if kind == "meeting":
        items.extend(_meeting_items())
    elif kind == "map":
        items.extend(_map_items())
    elif kind == "payment" or category == "finance":
        items.extend(_finance_items())
    elif category == "ecommerce":
        items.extend(_ecommerce_items())
    elif category == "video" or kind == "short_video":
        items.extend(_video_items())
    elif category == "audio_reading":
        items.extend(_audio_reading_items())
    elif category == "social" or kind == "wechat":
        items.extend(_social_items())
    elif category == "productivity":
        items.extend(_productivity_items())
    elif category == "news":
        items.extend(_news_items())
    elif category == "photo_video_edit":
        items.extend(_photo_video_edit_items())
    elif category == "education":
        items.extend(_education_items())
    elif category == "life":
        items.extend(_life_items())
    elif category == "travel":
        # Non-map travel apps (ticketing/hotel/etc.) still benefit from map-like navigation tasks.
        items.extend(_map_items())
    else:
        items.extend(_general_items())

    items = _dedup(items)
    expected = expected_areas_for(kind, category)
    return _select(items, desired_count=50, expected_areas=expected)


def generate_core_tasks50(bundle: str, *, category: str, app_name_cn: str | None = None) -> list[str]:
    return [it.task for it in generate_taskbank50(bundle, category=category, app_name_cn=app_name_cn)]


def coverage_report(items: Iterable[TaskItem], *, expected_areas: tuple[str, ...]) -> dict[str, object]:
    items_list = list(items)
    covered = {it.area for it in items_list if it.area}
    missing = [a for a in expected_areas if a and a not in covered]
    uniq = {normalize_task_key(it.task) for it in items_list if it.task}
    return {
        "count": len(items_list),
        "unique_count": len(uniq),
        "areas_covered": sorted(covered),
        "missing_areas": missing,
    }


def near_duplicate_pairs(tasks: list[str], *, threshold: float = 0.92) -> list[tuple[int, int, float]]:
    def bigrams(s: str) -> set[str]:
        s = normalize_task_key(s)
        if len(s) <= 2:
            return {s} if s else set()
        return {s[i : i + 2] for i in range(len(s) - 1)}

    grams = [bigrams(t) for t in tasks]
    out: list[tuple[int, int, float]] = []
    for i in range(len(tasks)):
        for j in range(i + 1, len(tasks)):
            a, b = grams[i], grams[j]
            if not a or not b:
                continue
            inter = len(a & b)
            union = len(a | b)
            if union <= 0:
                continue
            sim = inter / union
            if sim >= threshold:
                out.append((i, j, round(sim, 3)))
    return out


if __name__ == "__main__":
    import argparse
    import json

    p = argparse.ArgumentParser(description="Validate generated 50-task banks (coverage + near-dup).")
    p.add_argument("--bundle", required=True)
    p.add_argument("--category", required=True)
    p.add_argument("--app-name-cn", default=None)
    p.add_argument("--threshold", type=float, default=0.92)
    args = p.parse_args()

    items = generate_taskbank50(args.bundle, category=args.category, app_name_cn=args.app_name_cn)
    kind = infer_task_kind(args.bundle, args.category, args.app_name_cn)
    expected = expected_areas_for(kind, args.category)
    report = coverage_report(items, expected_areas=expected)
    report["kind"] = kind
    report["near_duplicates"] = near_duplicate_pairs([it.task for it in items], threshold=float(args.threshold))
    print(json.dumps(report, ensure_ascii=False, indent=2))
