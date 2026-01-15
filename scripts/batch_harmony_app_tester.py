#!/usr/bin/env python3
"""
Batch app tester for HarmonyOS (HDC) that saves runs in the same format as the Web UI.

Output format (per run):
  docs/deploy/web_runs/<run_id>/
    meta.json
    events.ndjson
    files/step-0001.png

This script:
  - launches each app by bundleName via `hdc shell aa start ...`
  - runs 10 low-duplication, scenario-covering tasks per app
  - uses PhoneAgent loop (OpenAI-compatible backend)
  - max_steps defaults to 20, delays defaults to 0 second
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime
from pathlib import Path
from typing import Any

from phone_agent.hdc.device import kill_app_by_swipe

HARMONY_OS_APPS_IMPORTANT: list[str] = [
    "com.alipay.mobile.client",            # 支付宝 (Alipay)
    "com.tencent.wechat",                  # 微信 (WeChat - 官方正式包名)
    "com.taobao.taobao4hmos",             # 淘宝 (Taobao)
    "com.jd.hm.mall",                     # 京东 (JD.com)
    "com.meituan.hmeituan",               # 美团 (Meituan)
    "ss.hm.ugc.aweme",                  # 抖音 (Douyin/TikTok)
    "ss.hm.article.news",             # 今日头条 (Toutiao)
    "com.xingin.xhs_hos",            # 小红书 (Xiaohongshu/Red)
    "yylx.danmaku.bili",             # 哔哩哔哩 (Bilibili)
    "com.amap.hmapp",                # 高德地图 (Amap/Gaode)
]


HARMONY_OS_APPS: list[str] = [
    # Shopping & E-commerce (购物与电商)
    "com.jd.hm.mall",                # 京东 (JD.com)
    "com.xunmeng.pinduoduo.hos",     # 拼多多 (Pinduoduo)
    "com.taobao.taobao4hmos",        # 淘宝 (Taobao)
    "com.tmall.tmall4hmos",          # 天猫 (Tmall)
    "com.vip.hosapp",                # 唯品会 (Vipshop)
    "com.dewu.hos",                  # 得物 (Poizon/Dewu)
    "com.taobao.idlefish4ohos",      # 闲鱼 (Idle Fish)
    "com.zhuanzhuan.hmoszz",         # 转转 (Zhuanzhuan)
    "com.alibaba.wireless_hmos",     # 1688 (阿里巴巴)
    "cn.samsclub.hm.app",            # 山姆会员商店 (Sam's Club)
    "com.wudaokou.hippo_hmos",       # 盒马 (Freshippo/Hema)
    "com.100mi.ddmc",                # 叮咚买菜 (Dingdong Maicai)
    "cn.damai.hongmeng",             # 大麦 (Damai)

    # Finance & Banking (金融与银行)
    "com.alipay.mobile.client",            # 支付宝 (Alipay)
    "com.icbc.harmonyclient",              # 中国工商银行 (ICBC)
    "com.ccb.mobilebank.hm",               # 中国建设银行 (CCB)
    "com.bankabc.openharmonyapp.release",  # 中国农业银行 (ABC)
    "com.cmbchina.harmony",                # 招商银行 (CMB)
    "com.psbc.mbank.hm",                   # 邮储银行 (PSBC)
    "com.usb.right",                       # 北京银行 (Bank of Beijing - 京彩生活)
    "com.pingan.oharm.carowner",           # 平安好车主 (Ping An Auto Owner)

    # Social & Communication (社交与通讯)
    "com.sina.weibo.stage",          # 微博 (Weibo)
    "com.tencent.mqq",               # QQ
    "com.xingin.xhs_hos",            # 小红书 (Xiaohongshu/Red)
    "com.larus.nova.hm",             # Soul
    "com.baidu.baiduapp",            # 百度 (Baidu App)
    "com.zhihu.hmos",                # 知乎 (Zhihu)
    "cn.icheny.wechat",              # 微信 (WeChat - 鸿蒙原生版)

    # Office & Productivity (办公与效率)
    "com.dingtalk.hmos",             # 钉钉 (DingTalk)
    "com.ss.feishu",                 # 飞书 (Lark/Feishu)
    "com.tencent.meeting.app",       # 腾讯会议 (Tencent Meeting/VooV)
    "cn.wps.mobileoffice.hap",       # WPS Office
    "com.tencent.docsohos",          # 腾讯文档 (Tencent Docs)
    "com.baidu.netdisk.hmos",        # 百度网盘 (Baidu Netdisk)
    "com.qihoo.hms.browser",         # 360浏览器 (360 Browser)
    "com.quark.ohosbrowser",         # 夸克 (Quark Browser)
    "com.uc.mobile",                 # UC浏览器 (UC Browser)
    "com.hos.moonshot.kimichat",     # Kimi智能助手 (Moonshot AI)
    "com.tianyancha.skyeye.hm",      # 天眼查 (Tianyancha)

    # Video, Music & Entertainment (影音娱乐)
    "com.ss.hm.ugc.aweme",           # 抖音 (Douyin/TikTok)
    "com.kuaishou.hmapp",            # 快手 (Kuaishou)
    "yylx.danmaku.bili",             # 哔哩哔哩 (Bilibili)
    "com.tencent.videohm",           # 腾讯视频 (Tencent Video)
    "com.qiyi.video.hmy",            # 爱奇艺 (iQIYI)
    "com.youku.next",                # 优酷 (Youku)
    "com.cctv.yangshipin.app.harmonyp", # 央视频 (Yangshipin/CCTV)
    "com.cmcc.cmvideohm",            # 咪咕视频 (Migu Video)
    "com.taobao.taobaolive4hmos",    # 淘宝直播 (Taobao Live)
    "com.tencent.hm.qqmusic",        # QQ音乐 (QQ Music)
    "com.kugou.hmmusic",             # 酷狗音乐 (Kugou Music)
    "com.luna.hm.music",             # 酷我音乐 (Kuwo Music)
    "com.ximalaya.ting.xmharmony",   # 喜马拉雅 (Ximalaya)
    "com.xs.fm.next",                # 番茄畅听 (Fanqie Listen)
    "com.hm.cat.readall",            # 猫耳FM (Missevan/Maoer FM)
    "com.dragon.read.next",          # 番茄免费小说 (Fanqie Novel)
    "com.qimao.novel",               # 七猫免费小说 (Qimao Novel)
    "com.taobao.movie.hongmeng",     # 淘票票 (Tao Piao Piao)

    # Life & Local Services (生活服务)
    "com.sankuai.hmeituan",          # 美团 (Meituan)
    "com.meituan.takeaway",          # 美团外卖 (Meituan Waimai)
    "me.ele.eleme",                  # 饿了么 (Ele.me)
    "com.sankuai.dianping",          # 大众点评 (Dianping)
    "com.wuba.life",                 # 58同城 (58.com)
    "com.beike.hongmeng",            # 贝壳找房 (Beike)
    "com.anjuke.home",               # 安居客 (Anjuke)
    "com.cainiao.cainiao4hmos",      # 菜鸟 (Cainiao)
    "com.lucky.luckincoffee",        # 瑞幸咖啡 (Luckin Coffee)
    "com.yumc.kfc.superapp",         # 肯德基 (KFC)
    "com.sunboxsoft.charge.institute.hmos", # 网上国网 (State Grid / e-Charging)

    # Travel & Transport (出行与旅游)
    "com.amap.hmapp",                # 高德地图 (Amap/Gaode)
    "com.tencent.mtthm",             # 腾讯地图 (Tencent Maps)
    "com.sdu.didi.hmos.psnger",      # 滴滴出行 (Didi Chuxing)
    "com.ctrip.harmonynext",         # 携程旅行 (Ctrip)
    "com.qunar.hos",                 # 去哪儿旅行 (Qunar)
    "com.tongcheng.hmos",            # 同程旅行 (Tongcheng Travel)
    "com.fliggy.hmos",               # 飞猪 (Fliggy)
    "com.kanyun.hos.leo",            # 飞常准 (VariFlight - 可能是主包或特定模块)
    "com.kanyun.hos.solar",          # 飞常准 (VariFlight - 对应企业版或Pro版)
    "com.umetrip.hm.app",            # 航旅纵横 (Umetrip)
    "com.htinns.application",        # 华住会 (Huazhu Hotels)
    "com.droi.tong",                 # 交管12123 (Traffic Management)
    "com.easy.hmos.abroad",          # 无忧行 (JegoTrip/China Mobile International)

    # News & Information (新闻资讯)
    "com.ss.hm.article.news",        # 今日头条 (Toutiao)
    "com.tencent.hm.news",           # 腾讯新闻 (Tencent News)
    "com.sina.news.hm.next",         # 新浪新闻 (Sina News)
    "com.ss.dcar.auto",              # 懂车帝 (Dongchedi)
    "com.autohome.main",             # 汽车之家 (Autohome)
    "com.yiche.autoeasyh",           # 易车 (Bitauto/Yiche)
    "com.hupu.heroes",               # 虎扑 (Hupu)
    "com.zhibo8.hmclient",           # 直播吧 (Zhibo8)

    # Photo & Video Editing (摄影与修图)
    "com.meitu.meitupic",            # 美图秀秀 (Meitu)
    "com.meitu.beautycam",           # 美颜相机 (BeautyCam)
    "com.app.xt.retouch",            # 醒图 (Xingtu/Wake)
    "com.lemon.hm.lv",               # 剪映 (CapCut CN/Jianying)
    "com.jinrishuiyinxiangji.camera", # 今日水印相机 (Watermark Camera)

    # Education (教育学习)
    "com.zuoyebang.homework",        # 作业帮 (Zuoyebang)
    "com.kuaiduizuoye.hm",           # 快对 (Kuaiduizuoye)
    "com.baicizhan.bcz.hm",          # 百词斩 (Baicizhan)
    "com.hm.youdao",                 # 网易有道词典 (Youdao Dictionary)
    "com.ihuman.words",              # 洪恩识字 (iHuman)
    "com.jiaxiao.driveharmony",      # 驾考宝典 (Jiakaobaodian)
    "com.sinyee.babybus.recommendapp.hos", # 宝宝巴士 (BabyBus)

    # Tools & System (工具与系统)
    "com.xunlei.thunder",            # 迅雷 (Xunlei)
    "com.wifiservice.portallogin",   # WiFi万能钥匙 (WiFi Master)
    "com.liuzh.deviceinfo.hmos",     # 设备配置/设备信息 (Device Info)
    "com.sinovatech.unicom.ha",      # 中国联通 (China Unicom)
]

HARMONY_OS_APPS_SUPPLEMENT: list[str] = [
    # Social & Communication (社交与通讯)
    "com.tencent.wechat",            # 微信 (WeChat - 官方正式包名，区别于之前的 cn.icheny.wechat)
    "com.douban.frodo.hap",          # 豆瓣 (Douban)

    # Travel & Transport (出行与旅游)
    "com.chinarailway.ticketingHM",  # 铁路12306 (China Railway - 核心刚需)
    "com.airchina.harmonynext",      # 中国国航 (Air China)

    # Finance & Banking (金融与银行)
    "com.unionpay.hmos.wallet",      # 云闪付 (UnionPay)
    "com.hexin.hmn.sjcg",            # 同花顺 (Tonghuashun - 股票证券)
    "com.eastmoney.hmn.berlin",      # 东方财富 (East Money - 财经证券)

    # Office & Productivity (办公与效率)
    "com.tencent.wework.hmos",       # 企业微信 (WeCom / WeChat Work)

    # Video, Music & Entertainment (影音娱乐)
    "com.mgtv.phone",                # 芒果TV (Mango TV)
    # "com.legado.app",                # 阅读 (Legado - 开源小说阅读器)
    # "com.eternaljust.msea.huawei",   # 第五人格 (Identity V - 游戏)

    # Life & Local Services (生活服务)
    # "com.lianjia.hongmeng",          # 链家 (Lianjia - 房产)
    # "com.cmcc.DigitalHome",          # 和家亲 (Hejiaqin - 中国移动智能家居)

    # Tools & System (工具与系统)
    # "com.chinamobile.cmcc",          # 中国移动 (China Mobile - 营业厅)
    # "com.wifi.hm",                   # WiFi万能钥匙 (WiFi Master)
]

REPO_ROOT = Path(__file__).resolve().parents[1]


def _redact_secret(value: str, *, keep: int = 3) -> str:
    v = str(value or "").strip()
    if not v or v == "EMPTY":
        return v
    if len(v) <= keep * 2:
        return "*" * len(v)
    return v[:keep] + "*" * (len(v) - keep * 2) + v[-keep:]


def ensure_repo_on_syspath() -> None:
    # When executed as `python scripts/batch_harmony_app_tester.py`, sys.path[0] is `scripts/`.
    # Ensure repo root is importable so local `phone_agent/` is used.
    repo_root = str(REPO_ROOT)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export ") :].lstrip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        return


def now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_bundle(bundle: str) -> str:
    return bundle.strip()


def safe_run_id(s: str) -> str:
    # Keep compatible with web history routes: /^[a-zA-Z0-9._-]+$/
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "run"


def make_run_id(bundle: str, task_index: int) -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    rand = f"{random.randrange(0, 16**6):06x}"
    return safe_run_id(f"{ts}_{rand}_{bundle}_t{task_index:02d}")


def write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def append_ndjson(path: Path, obj: Any) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def decode_base64_to_file(b64: str, out_path: Path) -> None:
    out_path.write_bytes(base64.b64decode(b64))


def hdc_cmd(device_id: str | None, *args: str) -> list[str]:
    cmd = ["hdc"]
    if device_id:
        cmd += ["-t", device_id]
    cmd += list(args)
    return cmd


def get_running_bundles(device_id: str | None) -> list[str]:
    """Get list of running app bundle names using aa dump -a."""
    cmd = hdc_cmd(device_id, "shell", "aa", "dump", "-a")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, encoding="utf-8")
    except subprocess.TimeoutExpired:
        return []
    except Exception:
        return []

    bundles: list[str] = []
    for line in (result.stdout or "").split("\n"):
        line = line.strip()
        if line.startswith("bundle name [") and line.endswith("]"):
            bundle_name = line[len("bundle name ["):-1]
            if bundle_name and bundle_name not in bundles:
                bundles.append(bundle_name)
    return bundles


def kill_all_running_apps(device_id: str | None, exclude_bundles: list[str] | None = None, use_swipe: bool = True, screen_width: int = 1216, screen_height: int = 2688) -> dict[str, Any]:
    """Kill running apps that are in HARMONY_OS_APPS list.

    Args:
        device_id: HDC device ID.
        exclude_bundles: Bundles to skip.
        use_swipe: If True, also use swipe gesture to kill apps from recent apps view.
        screen_width: Screen width for swipe gesture.
        screen_height: Screen height for swipe gesture.
    """
    exclude_bundles = exclude_bundles or []
    # Only kill apps that are in our test list
    target_bundles = set(HARMONY_OS_APPS + HARMONY_OS_APPS_SUPPLEMENT)

    running = get_running_bundles(device_id)
    killed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []

    for bundle in running:
        # Only kill apps in our target list
        if bundle not in target_bundles:
            skipped.append(bundle)
            continue
        # Skip excluded bundles
        if bundle in exclude_bundles:
            skipped.append(bundle)
            continue

        cmd = hdc_cmd(device_id, "shell", "aa", "force-stop", bundle)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                killed.append(bundle)
            else:
                failed.append(bundle)
        except Exception:
            failed.append(bundle)

    # Also use swipe gesture to kill apps from recent apps view
    if use_swipe:
        try:
            kill_app_by_swipe(device_id, screen_width, screen_height)
        except Exception:
            pass

    return {
        "running_before": running,
        "killed": killed,
        "failed": failed,
        "skipped": skipped,
    }


def launch_by_bundle(bundle: str, device_id: str | None, ability: str | None = None, delay_s: float = 1.0) -> dict[str, Any]:
    ability = ability or "EntryAbility"
    cmd1 = hdc_cmd(device_id, "shell", "aa", "start", "-b", bundle, "-a", ability)
    try:
        r1 = subprocess.run(cmd1, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired as e:
        return {
            "ok": False,
            "cmd": cmd1,
            "returncode": None,
            "stdout": (e.stdout or "") if isinstance(e.stdout, str) else "",
            "stderr": f"launch_timeout_20s",
        }
    if r1.returncode == 0:
        time.sleep(delay_s)
        return {
            "ok": True,
            "cmd": cmd1,
            "returncode": r1.returncode,
            "stdout": r1.stdout,
            "stderr": r1.stderr,
        }

    # Fallback: some systems may accept starting without explicit ability.
    cmd2 = hdc_cmd(device_id, "shell", "aa", "start", "-b", bundle)
    try:
        r2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired as e:
        return {
            "ok": False,
            "cmd": cmd2,
            "returncode": None,
            "stdout": (e.stdout or "") if isinstance(e.stdout, str) else "",
            "stderr": f"launch_timeout_20s",
        }
    time.sleep(delay_s)
    return {
        "ok": r2.returncode == 0,
        "cmd": cmd2 if r2.returncode == 0 else cmd1,
        "returncode": r2.returncode,
        "stdout": (r1.stdout or "") + (r2.stdout or ""),
        "stderr": (r1.stderr or "") + (r2.stderr or ""),
        "attempts": [
            {"cmd": cmd1, "returncode": r1.returncode, "stdout": r1.stdout, "stderr": r1.stderr},
            {"cmd": cmd2, "returncode": r2.returncode, "stdout": r2.stdout, "stderr": r2.stderr},
        ],
    }


def detect_hdc_device() -> str:
    from phone_agent.hdc import list_devices as hdc_list_devices

    devices = hdc_list_devices()
    if not devices:
        raise RuntimeError("No HDC devices found (hdc list targets is empty).")
    return devices[0].device_id


def categorize_bundle(bundle: str) -> str:
    b = bundle.lower()
    if any(k in b for k in ("taobao", "tmall", "jd.", "pinduoduo", "vip", "dewu", "idlefish", "zhuanzhuan", "hippo", "ddmc", "samsclub", "damai", "cainiao")):
        return "ecommerce"
    if any(k in b for k in ("unionpay", "hexin", "eastmoney", "alipay", "bank", "icbc", "ccb", "cmb", "psbc", "pingan")):
        return "finance"
    if any(k in b for k in ("meituan", "lianjia", "dianping", "eleme", "wuba", "beike", "anjuke", "luckin", "kfc", "charge")):
        return "life"
    if any(k in b for k in ("chinarailway", "airchina", "amap", "mtthm", "didi", "ctrip", "qunar", "tongcheng", "fliggy", "umetrip", "htinns", "abroad", "leo", "solar", "etc")):
        return "travel"
    if any(k in b for k in ("aweme", "mgtv", "kuaishou", "bili", "videohm", "qiyi", "youku", "yangshipin", "cmvideohm", "taobaolive")):
        return "video"
    if any(k in b for k in ("qqmusic", "kugou", "music", "ximalaya", "ting", "fm", "read", "novel")):
        return "audio_reading"
    if any(k in b for k in ("weibo", "mqq", "xhs", "zhihu", "wechat", "douban")):
        return "social"
    if any(k in b for k in ("dingtalk", "wework", "feishu", "meeting", "wps", "docs", "netdisk", "browser", "quark", "uc.", "tianyancha", "kimi")):
        return "productivity"
    if any(k in b for k in ("news", "article", "dcar", "autohome", "yiche", "hupu", "zhibo8")):
        return "news"
    if any(k in b for k in ("meitu", "beautycam", "retouch", "lemon", "camera")):
        return "photo_video_edit"
    if any(k in b for k in ("zuoyebang", "kuaiduizuoye", "baicizhan", "youdao", "ihuman", "jiaxiao", "babybus")):
        return "education"
    return "general"


def generate_tasks(bundle: str) -> list[str]:
    category = categorize_bundle(bundle)
    # All tasks are designed to be "read-only" and avoid irreversible actions (pay/order/post/transfer).
    base_guard = (
        f"你正在测试鸿蒙应用（bundleName: {bundle}），应用已通过 bundle 启动。"
        "请尽量探索不同页面/功能，但避免登录、支付、下单、转账、发帖/评论发布等不可逆操作。"
        "如遇到登录/授权/定位/通知权限弹窗，优先选择取消/暂不/稍后/返回。"
        "不要打开其他应用。任务："
    )

    if category == "ecommerce":
        core = [
            "浏览首页，切换至少 3 个 Tab/频道，随机打开 2 个商品/内容详情后返回。",
            "使用搜索功能搜索“蓝牙耳机”，在结果页尝试筛选/排序，打开一个商品详情并查看图片/详情区域。",
            "进入分类/频道页，选择一个类目进入列表，滑动浏览两屏并打开一个详情后返回。",
            "进入购物车/待购清单相关入口，查看页面结构后返回（不下单）。",
            "进入“我的/个人中心”，查看订单/收藏/足迹/设置等入口（不登录可跳过）。",
            "在商品详情页尝试“收藏/关注/加入购物车”等入口，如要求登录则取消并返回。",
            "尝试打开“活动/优惠/会员”相关页面，浏览后返回首页。",
            "打开客服/帮助中心/售后规则等入口，查看常见问题后返回。",
            "尝试分享入口（分享到系统分享面板）后立即取消，返回应用。",
            "通过搜索进入一个店铺/品牌页（或商品关联页面），浏览后返回首页。",
        ]
    elif category == "finance":
        core = [
            "浏览首页，查看常见功能入口（转账/理财/信用卡等），不要进入真实交易流程。",
            "进入登录/注册页面，查看支持的登录方式后返回（不要输入真实信息）。",
            "寻找“网点/ATM/附近”相关入口（如有），打开地图页后返回。",
            "浏览理财/基金/保险等产品列表页，打开一个产品详情后返回（不购买）。",
            "打开消息/公告/通知中心相关入口，浏览后返回。",
            "打开设置/隐私/安全中心相关入口，浏览后返回（不修改关键设置）。",
            "寻找“帮助/客服/在线客服”入口，打开后返回。",
            "查看“我的/账户/个人中心”入口，停留 3 秒后返回（不登录可跳过）。",
            "在首页尝试下拉刷新/滑动浏览，打开一个卡片详情后返回。",
            "完成一次完整的页面回环：首页 → 任意二级页面 → 再返回首页。",
        ]
    elif category == "travel":
        core = [
            "浏览首页，切换至少 2 个 Tab/频道，打开一个推荐内容/卡片后返回。",
            "使用搜索功能搜索“北京南站”（或任意地点），打开详情页并查看周边信息后返回。",
            "尝试规划路线：从“当前位置”到“附近商场/车站”（可选推荐），进入路线页后返回（不下单）。",
            "打开“附近/周边/推荐”入口，浏览列表并打开一个详情后返回。",
            "打开“收藏/历史/我的”入口，查看页面结构后返回（不登录可跳过）。",
            "尝试在地图/列表中缩放/滑动浏览 2 屏，打开一个标注点详情后返回。",
            "在搜索结果页尝试筛选/排序（如有），打开一个结果详情后返回。",
            "打开设置/帮助/客服相关入口，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成一次：首页 → 任意详情页 → 返回首页，并确保界面稳定。",
        ]
    elif category == "video":
        core = [
            "浏览首页推荐内容，滑动浏览 3 屏并打开一个内容详情/播放页后返回。",
            "使用搜索功能搜索“美食”，打开一个结果并进入播放页，停留 5 秒后返回。",
            "切换频道/Tab（如关注/同城/推荐/热门），每个 Tab 浏览一屏。",
            "在播放页尝试打开评论/弹幕/简介等区域，浏览后返回（不发布）。",
            "打开“我的/个人中心”，查看历史/收藏/设置等入口（不登录可跳过）。",
            "尝试在播放页点赞/收藏/关注，如要求登录则取消并返回。",
            "尝试打开“消息/通知/私信”入口（如有），浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "进入设置/隐私/关于等页面，浏览后返回。",
            "完成：首页 → 搜索 → 播放 → 返回首页 的链路。",
        ]
    elif category == "audio_reading":
        core = [
            "浏览首页推荐内容，滑动 3 屏并打开一个内容详情页后返回。",
            "使用搜索功能搜索“历史”，打开一个结果详情页并浏览后返回。",
            "切换频道/分类（如推荐/榜单/分类/书架），每个频道浏览一屏。",
            "打开一个内容并尝试开始播放/阅读，停留 5 秒后返回。",
            "打开“书架/收藏/历史”入口，查看列表后返回（不登录可跳过）。",
            "在内容详情页尝试收藏/加入书架，如要求登录则取消并返回。",
            "尝试打开评论/简介/章节列表等入口，浏览后返回（不发布）。",
            "进入设置/定时/下载/清理缓存等入口（如有），只浏览不执行危险操作。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 搜索 → 详情 → 返回首页 的链路。",
        ]
    elif category == "social":
        core = [
            "浏览首页内容流，滑动 3 屏并打开一个内容详情页后返回。",
            "使用搜索功能搜索“上海”，打开一个结果详情页后返回。",
            "切换至少 3 个 Tab/频道（如关注/推荐/热搜/发现），每个浏览一屏。",
            "打开消息/通知中心，浏览后返回（不发送/不发布）。",
            "打开个人主页/我的页面，查看设置/隐私/帮助入口后返回。",
            "打开一个话题/榜单/热搜入口，进入列表并打开一个详情后返回。",
            "尝试点赞/收藏一个内容，如要求登录则取消并返回。",
            "尝试分享入口并取消分享，返回应用。",
            "进入设置/关于/隐私政策页面，浏览后返回。",
            "完成：首页 → 详情 → 返回首页 的链路，确保 UI 稳定。",
        ]
    elif category == "productivity":
        core = [
            "浏览首页，切换至少 2 个 Tab/模块（如文档/消息/云盘/工具），每个浏览一屏。",
            "打开“搜索”，搜索“测试”，打开一个结果或空结果页后返回。",
            "打开“我的/个人中心”，查看设置/帮助/关于等入口后返回。",
            "打开消息/通知/协作相关入口，浏览后返回（不发送/不修改）。",
            "打开一个列表项（文档/文件/会话等），进入详情页后返回。",
            "尝试新建入口（新建文档/上传等），进入到下一步前停止并返回（不创建）。",
            "进入设置页面，查看隐私/权限/清理缓存入口后返回。",
            "打开帮助中心/客服入口，浏览常见问题后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成一次：首页 → 任意二级页面 → 返回首页。",
        ]
    elif category == "news":
        core = [
            "浏览首页资讯流，滑动 3 屏并打开一条新闻详情后返回。",
            "使用搜索功能搜索“科技”，打开一条结果详情后返回。",
            "切换频道（如推荐/热点/视频/本地），每个频道浏览一屏。",
            "在新闻详情页浏览评论/相关推荐区域（不发评论），然后返回。",
            "打开“我的/个人中心”，查看历史/收藏/设置等入口后返回。",
            "尝试收藏/关注频道，如要求登录则取消并返回。",
            "打开通知/消息/公告入口（如有），浏览后返回。",
            "进入设置/隐私/关于页面，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 搜索 → 详情 → 返回首页 的链路。",
        ]
    elif category == "photo_video_edit":
        core = [
            "浏览首页功能入口（修图/模板/相机/工具），打开一个功能页后返回。",
            "打开“相册/导入”入口，看到选择图片界面后立即返回（避免访问隐私内容）。",
            "打开一个模板/教程/素材推荐页，浏览一屏后返回。",
            "尝试搜索“证件照/滤镜”，打开一个结果页后返回。",
            "打开设置/隐私/权限相关页面，浏览后返回。",
            "打开帮助/教程/客服入口，浏览后返回。",
            "在首页滑动浏览 3 屏，打开一个推荐内容详情后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 任意二级页面 → 返回首页。",
            "尝试切换主题/语言/水印等设置入口（如有），只浏览不保存修改。",
        ]
    elif category == "education":
        core = [
            "浏览首页，查看常见功能入口（课程/练习/错题/工具），打开一个入口后返回。",
            "使用搜索功能搜索“数学”，打开一个结果/课程详情页后返回。",
            "切换频道/年级/科目（如有），每个浏览一屏。",
            "打开“我的/个人中心”，查看设置/帮助入口后返回（不登录可跳过）。",
            "打开“消息/通知”入口（如有），浏览后返回。",
            "打开“学习计划/打卡/积分”等入口（如有），只浏览不提交。",
            "打开“工具箱/拍照搜题”等入口，看到权限提示后取消并返回。",
            "进入设置/隐私/关于页面，浏览后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "完成：首页 → 任意详情页 → 返回首页。",
        ]
    else:
        core = [
            "浏览首页/主界面，切换至少 2 个 Tab/模块，打开一个二级页面后返回。",
            "使用搜索功能搜索“测试”，查看结果页后返回。",
            "打开设置/关于/隐私政策入口，浏览后返回。",
            "打开帮助/客服/反馈入口，浏览后返回。",
            "打开消息/通知入口（如有），浏览后返回。",
            "打开“我的/个人中心”入口（如有），查看主要入口后返回。",
            "滑动浏览列表 3 屏，打开一个详情页后返回。",
            "尝试分享入口并取消分享，返回应用。",
            "尝试收藏/关注/点赞（如有），如要求登录则取消并返回。",
            "完成：主界面 → 任意二级页面 → 返回主界面。",
        ]

    # Prefix each with a stable guard to reduce cross-app drift.
    return [base_guard + t for t in core[:10]]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Batch test HarmonyOS apps and save Web UI-compatible runs.")
    p.add_argument("--base-url", default=os.getenv("PHONE_AGENT_BASE_URL", "http://211.71.15.50:8100/v1/"))
    p.add_argument("--model", default=os.getenv("PHONE_AGENT_MODEL", "autoglm-phone-9b"))
    p.add_argument("--apikey", default=os.getenv("PHONE_AGENT_API_KEY", "EMPTY"))
    p.add_argument(
        "--mode",
        choices=["task", "explore", "monkey"],
        default=os.getenv("PHONE_AGENT_TRAVERSE_MODE", "task"),
        help="Traversal mode: task=predefined tasks; explore=generic exploration prompt; monkey=random layout-based actions.",
    )
    p.add_argument("--device-id", default=os.getenv("PHONE_AGENT_DEVICE_ID"))
    p.add_argument("--apps", nargs="*", default=None, help="Bundle names to test (space-separated). Default: built-in list")
    p.add_argument("--max-apps", type=int, default=0, help="Limit number of apps (0 means no limit).")
    p.add_argument("--tasks-per-app", type=int, default=10)
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument("--image-size-analyze", action="store_true", help="Enable per-step image size misuse analysis (hidumper).")
    p.add_argument("--no-image-size-analyze", action="store_true", help="Disable per-step image size misuse analysis.")
    p.add_argument(
        "--image-size-excess-mb",
        type=float,
        default=float(os.getenv("PHONE_AGENT_IMAGE_SIZE_EXCESS_MB", "0.1")),
        help="Excess memory threshold in MB (default 0.1).",
    )
    p.add_argument(
        "--image-size-max-issues",
        type=int,
        default=int(os.getenv("PHONE_AGENT_IMAGE_SIZE_MAX_ISSUES", "20")),
        help="Max issues to keep per step (default 20).",
    )
    p.add_argument(
        "--image-size-hidumper-timeout-s",
        type=int,
        default=int(os.getenv("PHONE_AGENT_IMAGE_SIZE_HIDUMPER_TIMEOUT_S", "60")),
        help="Hidumper timeout seconds (default 60).",
    )
    p.add_argument(
        "--delays",
        "--delay",
        dest="delay_s",
        type=float,
        default=1.0,
        help="Sleep seconds between steps/actions (default: 0). Alias: --delay.",
    )
    p.add_argument(
        "--shuffle-tasks",
        action="store_true",
        help="Shuffle all generated tasks across apps and execute in random order (no loss/dup).",
    )
    p.add_argument(
        "--clear-before-task",
        action="store_true",
        help="Clear background apps before each task (default: disabled).",
    )
    p.add_argument(
        "--clear-between-apps",
        action="store_true",
        help="Clear background apps when switching to a different app (only when shuffle is off, default: disabled).",
    )
    p.add_argument("--runs-root", default=str((REPO_ROOT / "docs/deploy/web_runs").resolve()))
    p.add_argument("--dry-run", action="store_true", help="Only generate tasks + report placeholders, do not execute.")
    p.add_argument("--seed", type=int, default=0, help="Random seed for run_id generation.")
    p.add_argument(
        "--no-write-task-plan",
        dest="write_task_plan",
        action="store_false",
        help="Do not write docs/deploy/batch_app_test/tasks-<batch_id>.json",
    )
    p.set_defaults(write_task_plan=True)
    return p.parse_args()


def main() -> int:
    load_dotenv(str(REPO_ROOT / ".env"))
    ensure_repo_on_syspath()
    args = parse_args()
    if getattr(args, "base_url", None):
        args.base_url = str(args.base_url).rstrip("/")

    if args.seed:
        random.seed(args.seed)

    mode = str(getattr(args, "mode", "task") or "task").strip().lower()
    need_model = mode in ("task", "explore")

    if need_model and not args.base_url:
        print("Missing --base-url (or set PHONE_AGENT_BASE_URL in .env)", file=sys.stderr)
        return 2

    os.environ.setdefault("PHONE_AGENT_DEVICE_TYPE", "hdc")
    if args.no_image_size_analyze:
        os.environ["PHONE_AGENT_IMAGE_SIZE_ANALYZE"] = "0"
    elif args.image_size_analyze:
        os.environ["PHONE_AGENT_IMAGE_SIZE_ANALYZE"] = "1"
    os.environ["PHONE_AGENT_IMAGE_SIZE_EXCESS_MB"] = str(args.image_size_excess_mb)
    os.environ["PHONE_AGENT_IMAGE_SIZE_MAX_ISSUES"] = str(args.image_size_max_issues)
    os.environ["PHONE_AGENT_IMAGE_SIZE_HIDUMPER_TIMEOUT_S"] = str(args.image_size_hidumper_timeout_s)
    delay_s = max(0.0, float(args.delay_s))
    # Ensure action delays follow the step delay knob (default 0s).
    os.environ["PHONE_AGENT_TAP_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_DOUBLE_TAP_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_LONG_PRESS_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_SWIPE_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_BACK_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_HOME_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_LAUNCH_DELAY"] = str(delay_s)
    os.environ["PHONE_AGENT_TEXT_INPUT_DELAY"] = str(delay_s)

    bundles = [normalize_bundle(b) for b in (args.apps if args.apps else  HARMONY_OS_APPS_SUPPLEMENT)]
    bundles = [b for b in bundles if b]
    # De-duplicate while preserving order.
    seen: set[str] = set()
    uniq_bundles: list[str] = []
    for b in bundles:
        if b in seen:
            continue
        seen.add(b)
        uniq_bundles.append(b)
    bundles = uniq_bundles
    if args.max_apps and args.max_apps > 0:
        bundles = bundles[: args.max_apps]

    from phone_agent.traversal_modes import make_explore_prompt, stable_int_seed

    if mode == "task":
        tasks_plan: dict[str, list[str]] = {b: generate_tasks(b)[: args.tasks_per_app] for b in bundles}
    elif mode == "explore":
        tasks_plan = {}
        for b in bundles:
            tasks: list[str] = []
            for i in range(1, int(args.tasks_per_app) + 1):
                s = stable_int_seed("batch_explore", str(args.seed or 0), b, str(i))
                tasks.append(make_explore_prompt(lang="cn", bundle=b, seed=s))
            tasks_plan[b] = tasks
    elif mode == "monkey":
        tasks_plan = {}
        for b in bundles:
            tasks = []
            for i in range(1, int(args.tasks_per_app) + 1):
                s = stable_int_seed("batch_monkey", str(args.seed or 0), b, str(i))
                tasks.append(f"[monkey] random layout traversal (seed={s}) bundle={b}")
            tasks_plan[b] = tasks
    else:
        print(f"Unknown mode: {mode}", file=sys.stderr)
        return 2

    batch_started_at = datetime.now()
    batch_id = batch_started_at.strftime("%Y%m%d_%H%M%S")

    report_dir = REPO_ROOT / "docs/deploy/batch_app_test"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"report_{batch_id}.md"
    tasks_plan_path = report_dir / f"tasks-{batch_id}.json"

    if args.write_task_plan:
        write_json(tasks_plan_path, tasks_plan)

    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        report_path.write_text(
            "# Batch App Test (dry-run)\n\n"
            f"- created_at: {iso_now()}\n"
            f"- mode: {mode}\n"
            f"- apps: {len(bundles)}\n"
            f"- shuffle_tasks: {bool(args.shuffle_tasks)}\n"
            f"- seed: {args.seed or 'default'}\n"
            f"- tasks_per_app: {args.tasks_per_app}\n"
            f"- max_steps: {args.max_steps}\n"
            f"- delay_s: {delay_s}\n\n"
            "已生成任务计划（未执行）。\n",
            encoding="utf-8",
        )
        print(f"[dry-run] wrote: {report_path}")
        return 0

    # Imports after env is loaded and after dry-run short-circuit.
    import ast

    from phone_agent.actions.handler import ActionHandler
    from phone_agent.actions.handler import finish as finish_action
    from phone_agent.config.apps_harmonyos import APP_ABILITIES
    from phone_agent.config import get_system_prompt
    from phone_agent.device_factory import DeviceType, get_device_factory, set_device_type
    from phone_agent.hdc import set_hdc_verbose
    from phone_agent.hdc.image_size_misuse import analyze_image_size_misuse_and_write_files
    from phone_agent.model.client import MessageBuilder
    from phone_agent.traversal_modes import MonkeyConfig, pick_monkey_action, stable_int_seed

    set_device_type(DeviceType.HDC)
    set_hdc_verbose(False)

    device_id = args.device_id or detect_hdc_device()
    model_timeout_s = float(os.getenv("PHONE_AGENT_MODEL_TIMEOUT_S", "120"))

    client = None
    system_prompt = ""
    if need_model:
        from openai import OpenAI

        client = OpenAI(base_url=args.base_url, api_key=args.apikey, timeout=90.0)
        system_prompt = get_system_prompt("cn")
    device_factory = get_device_factory()
    model_executor = ThreadPoolExecutor(max_workers=1) if need_model else None
    image_executor = ThreadPoolExecutor(max_workers=1)
    print_lock = threading.Lock()

    logs_dir = REPO_ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"batch_harmony_app_tester-{batch_id}.log"
    log_fp = None
    try:
        log_fp = open(log_path, "w", encoding="utf-8")
        log_cfg = dict(vars(args))
        if "apikey" in log_cfg:
            log_cfg["apikey"] = _redact_secret(str(log_cfg.get("apikey") or ""))
        header = {
            "ts": iso_now(),
            "script": "scripts/batch_harmony_app_tester.py",
            "batch_id": batch_id,
            "mode": mode,
            "need_model": need_model,
            "device_id": device_id,
            "runs_root": str(runs_root),
            "report_path": str(report_path),
            "tasks_plan_path": str(tasks_plan_path),
            "config": log_cfg,
        }
        log_fp.write("# batch_harmony_app_tester run\n")
        log_fp.write(json.dumps(header, ensure_ascii=False, indent=2) + "\n\n")
        log_fp.flush()
    except Exception:
        log_fp = None

    def _write_log_line(line: str) -> None:
        if log_fp is None:
            return
        try:
            log_fp.write(line + "\n")
            log_fp.flush()
        except Exception:
            return

    def log(msg: str) -> None:
        with print_lock:
            line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
            print(line, flush=True)
            _write_log_line(line)

    def shorten_text(s: str, max_len: int = 120) -> str:
        t = " ".join((s or "").split())
        if len(t) <= max_len:
            return t
        return t[: max_len - 1] + "…"

    def is_retryable_model_error(exc: Exception) -> bool:
        # Best-effort parsing for OpenAI-compatible clients.
        text = str(exc)
        if "Error code: 429" in text:
            return True
        if any(f"Error code: {c}" in text for c in (500, 502, 503, 504)):
            return True
        if any(k in text.lower() for k in ("timeout", "timed out", "connection", "connect", "read error")):
            return True
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status_code, int) and status_code in (429, 500, 502, 503, 504):
            return True
        return False

    def request_model(messages: list[dict[str, Any]]) -> str:
        if client is None:
            raise RuntimeError("model_not_configured")
        last: Exception | None = None
        for attempt in range(1, 6):
            try:
                completion = client.chat.completions.create(
                    messages=messages,
                    model=args.model,
                    max_tokens=3000,
                    temperature=0.1,
                    top_p=0.85,
                    frequency_penalty=0.2,
                    stream=False,
                )
                return (completion.choices[0].message.content or "").strip()
            except Exception as e:
                last = e
                if attempt >= 5 or not is_retryable_model_error(e):
                    raise
                time.sleep(1.0 * (2 ** (attempt - 1)))
        raise last or RuntimeError("model_request_failed")

    def split_thinking_action(raw: str) -> tuple[str, str]:
        raw = raw or ""
        if "finish(message=" in raw:
            thinking_part, rest = raw.split("finish(message=", 1)
            return thinking_part.strip(), "finish(message=" + rest.strip()
        if "do(action=" in raw:
            thinking_part, rest = raw.split("do(action=", 1)
            return thinking_part.strip(), "do(action=" + rest.strip()
        return "", raw.strip()

    def parse_action_silent(raw: str) -> tuple[str, dict[str, Any]]:
        thinking, response = split_thinking_action(raw)
        if response.startswith('do(action="Type"') or response.startswith('do(action="Type_Name"'):
            text = response.split("text=", 1)[1][1:-2]
            return thinking, {"_metadata": "do", "action": "Type", "text": text}
        if response.startswith("do"):
            response_escaped = response.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
            tree = ast.parse(response_escaped, mode="eval")
            if not isinstance(tree.body, ast.Call):
                raise ValueError("Expected a function call")
            action: dict[str, Any] = {"_metadata": "do"}
            for keyword in tree.body.keywords:
                key = keyword.arg
                value = ast.literal_eval(keyword.value)
                action[key] = value
            return thinking, action
        if response.startswith("finish"):
            return thinking, {"_metadata": "finish", "message": response.replace("finish(message=", "")[1:-2]}
        raise ValueError(f"Failed to parse action: {response}")

    summary_rows: list[dict[str, Any]] = []

    execution_plan: list[tuple[str, int, str]] = []
    if args.shuffle_tasks:
        per_bundle: dict[str, list[tuple[int, str]]] = {}
        for bundle in bundles:
            per_bundle[bundle] = list(enumerate(tasks_plan[bundle], start=1))
            random.shuffle(per_bundle[bundle])

        last_bundle: str | None = None
        while True:
            candidates = [b for b, items in per_bundle.items() if items and b != last_bundle]
            if not candidates:
                candidates = [b for b, items in per_bundle.items() if items]
            if not candidates:
                break
            pick = random.choice(candidates)
            idx, task = per_bundle[pick].pop()
            execution_plan.append((pick, idx, task))
            last_bundle = pick
    else:
        for bundle in bundles:
            for idx, task in enumerate(tasks_plan[bundle], start=1):
                execution_plan.append((bundle, idx, task))

    total_runs = len(execution_plan)
    log("Batch run starting")
    log(f"device_id={device_id} base_url={args.base_url} model={args.model}")
    log(f"runs_root={runs_root}")
    log(f"batch_id={batch_id}")
    log(f"report_path={report_path}")
    log(f"tasks_plan_path={tasks_plan_path}")
    log(
        f"apps={len(bundles)} total_runs={total_runs} tasks_per_app={args.tasks_per_app} max_steps={args.max_steps} delay_s={delay_s}"
    )
    log(
        "image_size_analyze="
        + (
            "0"
            if args.no_image_size_analyze
            else "1"
            if args.image_size_analyze
            else os.getenv("PHONE_AGENT_IMAGE_SIZE_ANALYZE", "auto")
        )
        + f" excess_mb={args.image_size_excess_mb} max_issues={args.image_size_max_issues} hidumper_timeout_s={args.image_size_hidumper_timeout_s}"
    )

    # Dedup "image size misuse" across tasks within the same batch run, per app bundle.
    # Key: bundle_name, Value: set of pixel_map_id already reported.
    seen_issue_keys_by_bundle: dict[str, set[str]] = {}

    prev_bundle: str | None = None
    for run_no, (bundle, idx, task) in enumerate(execution_plan, start=1):
        if True:
            ability = APP_ABILITIES.get(bundle, "EntryAbility")
            bundle_no_prefix = bundle[4:] if bundle.startswith("com.") else bundle
            app_dir = f"{bundle_no_prefix}_t"
            test_dir = f"task{int(idx):02d}"
            run_id = f"{batch_id}~{app_dir}~{test_dir}"
            run_dir = runs_root / batch_id / app_dir / test_dir
            files_dir = run_dir / "files"
            files_dir.mkdir(parents=True, exist_ok=True)

            meta_path = run_dir / "meta.json"
            events_path = run_dir / "events.ndjson"

            run_seed = stable_int_seed("batch_run", mode, str(args.seed or 0), bundle, str(idx))
            rng = random.Random(run_seed)
            monkey_cfg = MonkeyConfig()
            recent_bounds: set[tuple[int, int, int, int]] = set()

            meta: dict[str, Any] = {
                "run_id": run_id,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "source": "batch_harmony_app_tester.py",
                "bundle_name": bundle,
                "ability": ability,
                "device_type": "hdc",
                "device_id": device_id,
                "base_url": args.base_url,
                "model": args.model,
                "mode": mode,
                "seed": args.seed or 0,
                "run_seed": run_seed,
                "max_steps": args.max_steps,
                "delay_s": delay_s,
                "task_index": idx,
                "task": task,
                "status": "RUNNING",
            }
            write_json(meta_path, meta)

            # Use RLock because callbacks may call helpers that also take this lock.
            events_lock = threading.RLock()

            def persist_event(evt: dict[str, Any]) -> None:
                with events_lock:
                    append_ndjson(events_path, evt)

            def persist_meta(patch: dict[str, Any]) -> None:
                with events_lock:
                    meta.update(patch)
                    meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
                    write_json(meta_path, meta)

            persist_event({"type": "run", "ts": now_ts(), "run_id": run_id})
            log(
                f"[run {run_no}/{total_runs}] start bundle={bundle} task_index={idx} run_id={run_id} run_dir={run_dir}"
            )
            log(f"[run {run_no}/{total_runs}] events_path={events_path} meta_path={meta_path} files_dir={files_dir}")

            # Decide whether to kill background apps
            should_kill = args.clear_before_task or (args.clear_between_apps and not args.shuffle_tasks and prev_bundle is not None and prev_bundle != bundle)
            if should_kill:
                kill_info = kill_all_running_apps(device_id)
                if kill_info.get("killed"):
                    log(f"[run {run_no}/{total_runs}] killed {len(kill_info['killed'])} apps: {kill_info['killed'][:5]}{'...' if len(kill_info['killed']) > 5 else ''}")
                persist_event({"type": "kill_apps", "ts": now_ts(), **kill_info})
            prev_bundle = bundle

            launch_info = launch_by_bundle(bundle=bundle, device_id=device_id, ability=ability, delay_s=delay_s)
            persist_event({"type": "launch", "ts": now_ts(), "bundle": bundle, "ability": ability, **launch_info})
            if not launch_info.get("ok"):
                log(f"[run {run_no}/{total_runs}] launch failed; skip")
                persist_event(
                    {
                        "type": "done",
                        "ts": now_ts(),
                        "status": "SKIP",
                        "message": f"Failed to launch bundle: {bundle}",
                        "steps": 0,
                        "meta": meta,
                    }
                )
                persist_meta({"status": "SKIP", "message": "launch_failed", "ended_at": datetime.now().isoformat(timespec="seconds")})
                summary_rows.append(
                    {
                        "bundle": bundle,
                        "task_index": idx,
                        "run_id": run_id,
                        "run_dir": str(run_dir),
                        "status": "SKIP",
                    }
                )
                continue

            persist_event({"type": "start", "ts": now_ts(), "meta": meta})

            action_handler = ActionHandler(
                device_id=device_id,
                confirmation_callback=lambda _msg: False,
                takeover_callback=lambda msg: persist_event({"type": "takeover", "ts": now_ts(), "message": msg}),
            )

            context: list[dict[str, Any]] = (
                [MessageBuilder.create_system_message(system_prompt)] if need_model else []
            )

            image_size_summary_path = run_dir / "image_size_summary.json"
            image_size_summary: dict[str, Any] = {
                "run_id": run_id,
                "created_at": meta.get("created_at"),
                "bundle_name": bundle,
                "ability": ability,
                "task_index": idx,
                "task": task,
                "device_type": "hdc",
                "device_id": device_id,
                "steps": [],
                "total_issues": 0,
                "total_excess_mb": 0.0,
            }
            write_json(image_size_summary_path, image_size_summary)

            image_size_all_issues_path = run_dir / "image_size_all_issues.json"
            image_size_all_issues: list[dict[str, Any]] = []
            write_json(image_size_all_issues_path, image_size_all_issues)

            seen_issue_keys = seen_issue_keys_by_bundle.setdefault(bundle, set())
            if seen_issue_keys:
                log(
                    f"[run {run_no}/{total_runs}] image_size dedup: app_seen={len(seen_issue_keys)} keys"
                )
            image_size_seen_path = files_dir / "image_size_seen.json"
            image_size_seen: dict[str, dict[str, Any]] = {}
            write_json(image_size_seen_path, [])

            def persist_image_size_summary_step(
                step_no: int,
                current_app_name: str,
                screenshot_name: str | None,
                analysis: dict[str, Any] | None,
                annotated_name: str | None,
            ) -> None:
                if not isinstance(analysis, dict):
                    return
                step_row = {
                    "index": step_no,
                    "current_app": current_app_name,
                    "screenshot_file": screenshot_name,
                    "annotated_screenshot_file": annotated_name,
                    "issues_count": analysis.get("issues_count"),
                    "total_excess_mb": analysis.get("total_excess_mb"),
                    "analysis_file": analysis.get("analysis_file"),
                    "issues_file": analysis.get("issues_file"),
                    "dump_file": analysis.get("dump_file"),
                }
                image_size_summary["steps"].append(step_row)
                try:
                    image_size_summary["total_issues"] = int(image_size_summary.get("total_issues") or 0) + int(
                        analysis.get("issues_count") or 0
                    )
                except Exception:
                    pass
                try:
                    image_size_summary["total_excess_mb"] = round(
                        float(image_size_summary.get("total_excess_mb") or 0.0)
                        + float(analysis.get("total_excess_mb") or 0.0),
                        3,
                    )
                except Exception:
                    pass
                write_json(image_size_summary_path, image_size_summary)

                try:
                    issues_file = analysis.get("issues_file")
                    if (
                        isinstance(issues_file, str)
                        and issues_file
                        and isinstance(analysis.get("issues_count"), int)
                        and int(analysis.get("issues_count") or 0) > 0
                    ):
                        issues_path = files_dir / issues_file
                        if issues_path.exists():
                            issues = json.loads(issues_path.read_text(encoding="utf-8"))
                            if isinstance(issues, list):
                                for it in issues:
                                    if not isinstance(it, dict):
                                        continue
                                    try:
                                        pixel_map_id = it.get("pixel_map_id")
                                        frame_rect_str = it.get("frame_rect_str")
                                        if isinstance(pixel_map_id, str) and pixel_map_id.strip():
                                            k = pixel_map_id.strip()
                                            if k not in image_size_seen:
                                                image_size_seen[k] = {
                                                    "pixel_map_id": k,
                                                    "first_seen_step": step_no,
                                                }
                                    except Exception:
                                        pass
                                    image_size_all_issues.append(
                                        {
                                            "step_index": step_no,
                                            "current_app": current_app_name,
                                            "screenshot_file": screenshot_name,
                                            "annotated_screenshot_file": annotated_name,
                                            **it,
                                        }
                                    )
                                write_json(image_size_all_issues_path, image_size_all_issues)
                                write_json(image_size_seen_path, list(image_size_seen.values()))
                except Exception:
                    pass

            log(
                f"[run {run_no}/{total_runs}] image_size_summary={image_size_summary_path} all_issues={image_size_all_issues_path} seen={image_size_seen_path}"
            )

            def build_user_message(is_first: bool, user_task: str | None = None) -> tuple[dict[str, Any], Any]:
                screenshot = device_factory.get_screenshot(device_id)
                # Avoid per-step hidumper call in get_current_app (can be slow/blocking).
                # Use the run's target bundle as a stable hint for the model.
                current_app = bundle

                if getattr(screenshot, "is_sensitive", False):
                    return (
                        MessageBuilder.create_user_message(text="SENSITIVE_SCREEN", image_base64=screenshot.base64_data),
                        {"screenshot": screenshot, "current_app": current_app},
                    )

                screen_info = MessageBuilder.build_screen_info(current_app)
                if is_first:
                    text_content = f"{user_task}\n\n{screen_info}"
                else:
                    text_content = f"** Screen Info **\n\n{screen_info}"

                return (
                    MessageBuilder.create_user_message(text=text_content, image_base64=screenshot.base64_data),
                    {"screenshot": screenshot, "current_app": current_app},
                )

            finished = False
            final_message = ""
            step_index = 0
            image_size_future = None

            for _ in range(args.max_steps):
                step_index += 1
                is_first = step_index == 1
                step_wall_t0 = time.time()
                log(f"[run {run_no}/{total_runs} step {step_index}] start capture screenshot")
                user_msg, obs = build_user_message(is_first=is_first, user_task=task if is_first else None)
                screenshot = obs["screenshot"]
                current_app = obs["current_app"]
                log(f"[run {run_no}/{total_runs} step {step_index}] got screenshot in {time.time() - step_wall_t0:.3f}s")

                screenshot_file = f"step-{step_index:04d}.png"
                screenshot_path: Path | None = files_dir / screenshot_file
                try:
                    decode_base64_to_file(screenshot.base64_data, screenshot_path)
                except Exception:
                    screenshot_file = ""
                    screenshot_path = None

                if getattr(screenshot, "is_sensitive", False):
                    msg = "[sensitive] 触发敏感屏幕保护，需人工接管。"
                    log(f"[run {run_no}/{total_runs} step {step_index}] NEEDS_MANUAL reason=sensitive_screen app={current_app}")
                    persist_event(
                        {
                            "type": "step",
                            "ts": now_ts(),
                            "index": step_index,
                            "status": "NEEDS_MANUAL",
                            "reason": "sensitive_screen",
                            "current_app": current_app,
                            "screenshot_file": screenshot_file or None,
                            "action": {"_metadata": "finish", "message": msg},
                            "thinking": "",
                            "message": msg,
                            "finished": True,
                            "duration_s": 0.0,
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta({"status": "NEEDS_MANUAL", "message": msg, "manual_required": True, "steps": step_index})
                    break

                if need_model:
                    context.append(user_msg)

                started = time.time()

                step_prefix = f"step-{step_index:04d}"
                predicted_image_size_file = f"{step_prefix}.image_size.json"
                predicted_issues_file = f"{step_prefix}.image_issues.json"
                predicted_dump_file = f"{step_prefix}.hidumper.txt"
                predicted_annotated_file = f"{step_prefix}.annotated.png"

                image_size_future = None
                image_size_env = os.getenv("PHONE_AGENT_IMAGE_SIZE_ANALYZE", "").strip().lower()
                image_size_default = image_size_env in ("", "1", "true", "yes", "on")
                image_size_enabled = (
                    False
                    if args.no_image_size_analyze
                    else True
                    if args.image_size_analyze
                    else image_size_default
                )
                if image_size_enabled:
                    image_size_started = time.time()
                    remote_dump_dir = f"/data/local/tmp/autoglm_hidumper/{run_id}"
                    image_size_future = image_executor.submit(
                        analyze_image_size_misuse_and_write_files,
                        device_id=device_id,
                        screenshot_path=screenshot_path,
                        screenshot_base64=None if screenshot_path else screenshot.base64_data,
                        analysis_path=files_dir / predicted_image_size_file,
                        issues_path=files_dir / predicted_issues_file,
                        dump_path=files_dir / predicted_dump_file,
                        marked_screenshot_path=files_dir / predicted_annotated_file,
                        excess_mb_threshold=float(args.image_size_excess_mb),
                        max_issues=int(args.image_size_max_issues),
                        hidumper_timeout_s=int(args.image_size_hidumper_timeout_s),
                        seen_issue_keys=seen_issue_keys,
                        remote_dump_dir=remote_dump_dir,
                        remote_name_prefix=step_prefix,
                    )

                    def _on_image_done(
                        fut,
                        *,
                        step_no: int = step_index,
                        app_name: str = current_app,
                        screenshot_name: str | None = (screenshot_file or None),
                        start_t: float = image_size_started,
                        image_size_file: str = predicted_image_size_file,
                        issues_file: str = predicted_issues_file,
                        dump_file: str = predicted_dump_file,
                        annotated_file: str = predicted_annotated_file,
                    ) -> None:
                        try:
                            res = fut.result()
                        except Exception as e:
                            res = {"ok": False, "error": f"image_size_future:{type(e).__name__}:{e}"}
                        if not isinstance(res, dict):
                            return

                        annotated_name = res.get("marked_screenshot_file")
                        if not isinstance(annotated_name, str) or not annotated_name:
                            annotated_name = None

                        duration_s = round(time.time() - start_t, 3)
                        with events_lock:
                            persist_image_size_summary_step(
                                step_no,
                                app_name,
                                screenshot_name,
                                res,
                                annotated_name,
                            )
                            persist_event(
                                {
                                    "type": "image_size",
                                    "ts": now_ts(),
                                    "index": step_no,
                                    "current_app": app_name,
                                    "image_size_analysis": res,
                                    "image_size_file": image_size_file,
                                    "image_issues_file": issues_file,
                                    "annotated_screenshot_file": annotated_name,
                                    "hidumper_file": dump_file,
                                    "image_size_seen_file": "image_size_seen.json",
                                    "image_size_duration_s": duration_s,
                                }
                            )
                        try:
                            log(
                                f"[run {run_no}/{total_runs} step {step_no}] image_size ok={bool(res.get('ok'))} "
                                f"issues={int(res.get('issues_count') or 0)} "
                                f"excess_mb={float(res.get('total_excess_mb') or 0.0):.3f} "
                                f"skipped_dup={int(res.get('skipped_duplicate_issues') or 0)} "
                                f"t={duration_s:.3f}s "
                                f"err={shorten_text(str(res.get('error') or ''), 80)} "
                                f"timings={res.get('timings_s') if isinstance(res.get('timings_s'), dict) else None}"
                            )
                        except Exception:
                            pass

                    image_size_future.add_done_callback(_on_image_done)
                    log(f"[run {run_no}/{total_runs} step {step_index}] image_size submitted")

                raw = ""
                thinking = ""
                action: dict[str, Any] | None = None

                if need_model:
                    try:
                        if model_executor is None:
                            raise RuntimeError("model_executor_not_configured")
                        model_future = model_executor.submit(request_model, context)
                        log(
                            f"[run {run_no}/{total_runs} step {step_index}] model submitted (timeout={model_timeout_s:.0f}s)"
                        )
                        deadline = time.time() + float(model_timeout_s)
                        while True:
                            remaining = deadline - time.time()
                            if remaining <= 0:
                                raise FuturesTimeoutError()
                            try:
                                raw = model_future.result(timeout=min(5.0, remaining))
                                break
                            except FuturesTimeoutError:
                                waited = float(model_timeout_s) - max(0.0, remaining)
                                log(
                                    f"[run {run_no}/{total_runs} step {step_index}] waiting model... {waited:.0f}s/{model_timeout_s:.0f}s"
                                )
                    except FuturesTimeoutError:
                        try:
                            model_future.cancel()
                        except Exception:
                            pass
                        msg = f"Model error: timeout after {model_timeout_s:.0f}s"
                        log(f"[run {run_no}/{total_runs} step {step_index}] FAIL {msg}")
                        persist_event(
                            {
                                "type": "step",
                                "ts": now_ts(),
                                "index": step_index,
                                "status": "FAIL",
                                "current_app": current_app,
                                "screenshot_file": screenshot_file or None,
                                "action": None,
                                "thinking": "",
                                "message": msg,
                                "image_size_file": predicted_image_size_file,
                                "image_issues_file": predicted_issues_file,
                                "annotated_screenshot_file": None,
                                "hidumper_file": predicted_dump_file,
                                "image_size_pending": bool(image_size_future),
                                "duration_s": round(time.time() - started, 3),
                                "finished": True,
                            }
                        )
                        finished = True
                        final_message = msg
                        persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                        break
                    except Exception as e:
                        msg = f"Model error: {e}"
                        log(f"[run {run_no}/{total_runs} step {step_index}] FAIL {msg}")
                        persist_event(
                            {
                                "type": "step",
                                "ts": now_ts(),
                                "index": step_index,
                                "status": "FAIL",
                                "current_app": current_app,
                                "screenshot_file": screenshot_file or None,
                                "action": None,
                                "thinking": "",
                                "message": msg,
                                "image_size_file": predicted_image_size_file,
                                "image_issues_file": predicted_issues_file,
                                "annotated_screenshot_file": None,
                                "hidumper_file": predicted_dump_file,
                                "image_size_pending": bool(image_size_future),
                                "duration_s": round(time.time() - started, 3),
                                "finished": True,
                            }
                        )
                        finished = True
                        final_message = msg
                        persist_meta({"status": "FAIL", "message": msg, "steps": step_index})
                        break

                    try:
                        thinking, action = parse_action_silent(raw)
                    except Exception:
                        thinking, action = "", finish_action(message=raw)
                    log(
                        f"[run {run_no}/{total_runs} step {step_index}] model done action={action.get('action') or action.get('_metadata')}"
                    )

                image_size_result_for_step: dict[str, Any] | None = None
                # Mode B: wait for image-size analysis before executing the action
                # (so hidumper dump corresponds to the pre-action UI).
                if image_size_future:
                    wait_t0 = time.time()
                    if not image_size_future.done():
                        log(f"[run {run_no}/{total_runs} step {step_index}] waiting image_size...")
                    deadline = time.time() + max(5.0, float(args.image_size_hidumper_timeout_s) + 15.0)
                    while True:
                        remaining = deadline - time.time()
                        if remaining <= 0:
                            log(f"[run {run_no}/{total_runs} step {step_index}] image_size wait timeout")
                            break
                        try:
                            image_size_future.result(timeout=min(5.0, remaining))
                            break
                        except FuturesTimeoutError:
                            waited = time.time() - wait_t0
                            log(f"[run {run_no}/{total_runs} step {step_index}] waiting image_size... {waited:.0f}s")
                        except Exception as e:
                            log(
                                f"[run {run_no}/{total_runs} step {step_index}] image_size wait error: {type(e).__name__}: {e}"
                            )
                            break
                    log(f"[run {run_no}/{total_runs} step {step_index}] image_size wait done in {time.time() - wait_t0:.3f}s")
                    try:
                        v = image_size_future.result(timeout=0)
                        if isinstance(v, dict):
                            image_size_result_for_step = v
                    except Exception:
                        pass

                if mode == "monkey":
                    dump_text: str | None = None
                    dump_path = files_dir / predicted_dump_file
                    try:
                        if dump_path.exists():
                            dump_text = dump_path.read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        dump_text = None

                    if not dump_text:
                        try:
                            from phone_agent.hdc.hidumper import dump_focused_window_tree

                            d = dump_focused_window_tree(
                                device_id=device_id,
                                timeout_s=min(30, int(args.image_size_hidumper_timeout_s)),
                            )
                            dump_text = d.content if d else None
                        except Exception:
                            dump_text = None

                    if dump_text:
                        try:
                            if not dump_path.exists():
                                dump_path.write_text(dump_text, encoding="utf-8")
                        except Exception:
                            pass

                    candidates: list[Any] = []
                    try:
                        from phone_agent.hdc.layout import filter_actionable_elements, parse_hidumper_layout

                        layout_elements = parse_hidumper_layout(dump_text or "")
                        candidates = filter_actionable_elements(
                            layout_elements,
                            screen_width=int(screenshot.width),
                            screen_height=int(screenshot.height),
                            min_size_px=monkey_cfg.min_size_px,
                            max_cover_ratio=monkey_cfg.max_cover_ratio,
                        )
                        (files_dir / f"{step_prefix}.layout.json").write_text(
                            json.dumps(
                                [
                                    {"idx": el.idx, "name": el.name, "depth": el.depth, "bounds": el.bounds}
                                    for el in candidates[:500]
                                ],
                                ensure_ascii=False,
                                indent=2,
                            ),
                            encoding="utf-8",
                        )
                    except Exception:
                        pass

                    thinking, action = pick_monkey_action(
                        rng=rng,
                        elements=candidates,
                        screen_width=int(screenshot.width),
                        screen_height=int(screenshot.height),
                        cfg=monkey_cfg,
                        recent_bounds=recent_bounds,
                    )
                    raw = ""

                if action is None:
                    action = finish_action(message="No action generated")

                if action.get("_metadata") == "do" and action.get("action") in ("Take_over", "Interact"):
                    msg = action.get("message") or "User intervention required"
                    log(f"[run {run_no}/{total_runs} step {step_index}] NEEDS_MANUAL {msg}")
                    persist_event(
                        {
                            "type": "step",
                            "ts": now_ts(),
                            "index": step_index,
                            "status": "NEEDS_MANUAL",
                            "current_app": current_app,
                            "screenshot_file": screenshot_file or None,
                            "action": action,
                            "thinking": thinking,
                            "raw": raw,
                            "message": msg,
                            "image_size_file": predicted_image_size_file,
                            "image_issues_file": predicted_issues_file,
                            "annotated_screenshot_file": (
                                image_size_result_for_step.get("marked_screenshot_file")
                                if isinstance(image_size_result_for_step, dict)
                                else None
                            ),
                            "hidumper_file": predicted_dump_file,
                            "image_size_pending": bool(image_size_future and not image_size_future.done()),
                            "finished": True,
                            "duration_s": round(time.time() - started, 3),
                        }
                    )
                    finished = True
                    final_message = msg
                    persist_meta(
                        {
                            "status": "NEEDS_MANUAL",
                            "message": msg,
                            "manual_required": True,
                            "steps": step_index,
                        }
                    )
                    break

                if need_model and context:
                    context[-1] = MessageBuilder.remove_images_from_message(context[-1])

                log(f"[run {run_no}/{total_runs} step {step_index}] execute action={action.get('action')}")
                result = action_handler.execute(action, screenshot.width, screenshot.height)
                log(
                    f"[run {run_no}/{total_runs} step {step_index}] action result success={bool(result.success)} finish={bool(result.should_finish)}"
                )

                if need_model:
                    context.append(
                        MessageBuilder.create_assistant_message(
                            f"<think></think><answer>{raw}</answer>"
                        )
                    )

                finished = action.get("_metadata") == "finish" or result.should_finish
                msg = result.message or action.get("message") or ""

                persist_event(
                    {
                        "type": "step",
                        "ts": now_ts(),
                        "index": step_index,
                        "status": "PASS" if result.success else "FAIL",
                        "current_app": current_app,
                        "screenshot_file": screenshot_file or None,
                        "action": action,
                        "thinking": thinking,
                        "raw": raw,
                        "message": msg,
                        "image_size_file": predicted_image_size_file,
                        "image_issues_file": predicted_issues_file,
                        "annotated_screenshot_file": (
                            image_size_result_for_step.get("marked_screenshot_file")
                            if isinstance(image_size_result_for_step, dict)
                            else None
                        ),
                        "hidumper_file": predicted_dump_file,
                        "image_size_pending": bool(image_size_future and not image_size_future.done()),
                        "finished": finished,
                        "duration_s": round(time.time() - started, 3),
                    }
                )
                log(
                    f"[run {run_no}/{total_runs} step {step_index}] "
                    f"{'PASS' if result.success else 'FAIL'} finished={bool(finished)} app={current_app} "
                    f"t={round(time.time() - started, 3):.3f}s image_size_pending={bool(image_size_future and not image_size_future.done())} "
                    f"msg={shorten_text(msg, 120)}"
                )

                persist_meta(
                    {
                        "status": "RUNNING",
                        "steps": step_index,
                        "last_step_status": "PASS" if result.success else "FAIL",
                        "last_step_message": msg,
                    }
                )

                if finished:
                    final_message = msg or "Task completed"
                    break
                if delay_s > 0:
                    time.sleep(delay_s)

            if not finished:
                final_message = "Max steps reached"

            done_status = "PASS"
            if final_message.startswith("Model error:"):
                done_status = "FAIL"
            if meta.get("status") == "NEEDS_MANUAL":
                done_status = "NEEDS_MANUAL"

            persist_event(
                {
                    "type": "done",
                    "ts": now_ts(),
                    "status": done_status,
                    "message": final_message,
                    "steps": step_index,
                    "meta": meta,
                }
            )
            persist_meta(
                {
                    "status": meta.get("status", "DONE") if meta.get("status") == "NEEDS_MANUAL" else done_status,
                    "message": final_message,
                    "ended_at": datetime.now().isoformat(timespec="seconds"),
                    "steps": step_index,
                }
            )
            summary_rows.append(
                {
                    "bundle": bundle,
                    "task_index": idx,
                    "run_id": run_id,
                    "run_dir": str(run_dir),
                    "status": done_status,
                }
            )
            try:
                total_issues = int(image_size_summary.get("total_issues") or 0)
                total_excess_mb = float(image_size_summary.get("total_excess_mb") or 0.0)
                pending_image = bool(image_size_future and not image_size_future.done())
                log(
                    f"[run {run_no}/{total_runs}] done status={done_status} steps={step_index} "
                    f"image_total_issues={total_issues} image_total_excess_mb={total_excess_mb:.3f} "
                    f"image_pending={pending_image} run_dir={run_dir}"
                )
            except Exception:
                log(f"[run {run_no}/{total_runs}] done status={done_status} steps={step_index} run_dir={run_dir}")

    def _normalize_space(s: str) -> str:
        return " ".join((s or "").split()).strip()

    def _parse_rendered_metrics(s: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for key, pat in (
            ("width", r"Width:\s*(\d+)"),
            ("height", r"Height:\s*(\d+)"),
            ("row_stride", r"Row\s*Stride:\s*(\d+)"),
            ("row_bytes", r"Row\s*Bytes:\s*(\d+)"),
            ("byte_count", r"Byte\s*Count:\s*(\d+)"),
        ):
            m = re.search(pat, s or "")
            if not m:
                continue
            try:
                out[key] = int(m.group(1))
            except Exception:
                pass
        return out

    def _issue_key(issue: dict[str, Any]) -> str:
        pm = issue.get("pixel_map_id")
        if isinstance(pm, str) and pm.strip():
            return f"pm:{pm.strip()}"

        fr = issue.get("frame_rect_str")
        ri = issue.get("rendered_image_info_str")
        if isinstance(fr, str) and isinstance(ri, str):
            metrics = _parse_rendered_metrics(ri)
            required = ("width", "height", "row_stride", "row_bytes", "byte_count")
            if all(isinstance(metrics.get(k), int) and int(metrics.get(k) or 0) > 0 for k in required):
                sig = (
                    f"frame={_normalize_space(fr)}"
                    f"|w={metrics['width']}"
                    f"|h={metrics['height']}"
                    f"|rs={metrics['row_stride']}"
                    f"|rb={metrics['row_bytes']}"
                    f"|bc={metrics['byte_count']}"
                )
                return f"sig:{sig}"

        # Fallback: stable hash of a few identifying fields (best-effort).
        payload = {
            "pixel_map_id": pm,
            "frame_rect_str": fr,
            "rendered_image_info_str": ri,
            "bounds_rect": issue.get("bounds_rect"),
            "frame_size": issue.get("frame_size"),
            "rendered_size": issue.get("rendered_size"),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return "hash:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()

    # Merge image-size issues across tasks for each app (bundle) and write a final report.
    try:
        merged_by_bundle: dict[str, dict[str, Any]] = {}
        for row in summary_rows:
            bundle = row.get("bundle")
            run_dir_str = row.get("run_dir")
            task_index = row.get("task_index")
            run_id = row.get("run_id")
            if not isinstance(bundle, str) or not isinstance(run_dir_str, str) or not run_dir_str:
                continue
            if not isinstance(task_index, int):
                try:
                    task_index = int(task_index)
                except Exception:
                    task_index = 0
            app = merged_by_bundle.setdefault(
                bundle,
                {
                    "bundle_name": bundle,
                    "batch_id": batch_id,
                    "tasks_ran": set(),
                    "issues_by_key": {},
                    "total_excess_mb": 0.0,
                },
            )
            app["tasks_ran"].add(task_index)

            issues_by_key: dict[str, dict[str, Any]] = app["issues_by_key"]
            issues_path = Path(run_dir_str) / "image_size_all_issues.json"
            if not issues_path.exists():
                continue
            try:
                issues = json.loads(issues_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(issues, list) or not issues:
                continue
            for it in issues:
                if not isinstance(it, dict):
                    continue
                key = _issue_key(it)
                if key in issues_by_key:
                    continue
                issues_by_key[key] = {
                    "key": key,
                    "bundle_name": bundle,
                    "task_index": task_index,
                    "step_index": it.get("step_index"),
                    "run_id": run_id,
                    "run_dir": run_dir_str,
                    "current_app": it.get("current_app"),
                    "screenshot_file": it.get("screenshot_file"),
                    "annotated_screenshot_file": it.get("annotated_screenshot_file"),
                    "pixel_map_id": it.get("pixel_map_id"),
                    "frame_rect_str": it.get("frame_rect_str"),
                    "rendered_image_info_str": it.get("rendered_image_info_str"),
                    "ratio_x": it.get("ratio_x"),
                    "excess_mb": it.get("excess_mb"),
                    "raw_mb": it.get("raw_mb"),
                    "raw_bytes": it.get("raw_bytes"),
                    "frame_bytes": it.get("frame_bytes"),
                    "excess_bytes": it.get("excess_bytes"),
                    "bounds_rect": it.get("bounds_rect"),
                    "frame_size": it.get("frame_size"),
                    "rendered_size": it.get("rendered_size"),
                }
                try:
                    app["total_excess_mb"] = float(app["total_excess_mb"]) + float(it.get("excess_mb") or 0.0)
                except Exception:
                    pass

        merged_json_path = report_dir / f"image_size_merged_{batch_id}.json"
        merged_md_path = report_dir / f"image_size_merged_{batch_id}.md"
        report_payload: dict[str, Any] = {
            "batch_id": batch_id,
            "created_at": iso_now(),
            "device_id": device_id,
            "runs_root": str(runs_root),
            "apps": {},
        }
        for bundle, app in merged_by_bundle.items():
            issues_by_key = app.get("issues_by_key") or {}
            issues_list = list(issues_by_key.values()) if isinstance(issues_by_key, dict) else []
            try:
                issues_list.sort(key=lambda x: float(x.get("excess_mb") or 0.0), reverse=True)
            except Exception:
                pass

            tasks_ran = sorted(list(app.get("tasks_ran") or []))
            try:
                total_excess_mb = round(float(app.get("total_excess_mb") or 0.0), 3)
            except Exception:
                total_excess_mb = 0.0

            report_payload["apps"][bundle] = {
                "bundle_name": bundle,
                "batch_id": batch_id,
                "tasks_ran": tasks_ran,
                "unique_issues": len(issues_list),
                "total_excess_mb": total_excess_mb,
                "issues": issues_list,
            }

        merged_json_path.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        md_lines: list[str] = []
        md_lines.append("# Image Size Misuse (Merged by App)")
        md_lines.append("")
        md_lines.append(f"- batch_id: {batch_id}")
        md_lines.append(f"- created_at: {report_payload.get('created_at')}")
        md_lines.append(f"- device_id: {device_id}")
        md_lines.append(f"- runs_root: {runs_root}")
        md_lines.append("")
        md_lines.append("## Summary")
        md_lines.append("")
        md_lines.append("| bundle | tasks | unique_issues | total_excess_mb |")
        md_lines.append("|---|---:|---:|---:|")
        for bundle, app in sorted(report_payload["apps"].items(), key=lambda x: x[0]):
            tasks_ran = app.get("tasks_ran") or []
            md_lines.append(
                f"| {bundle} | {len(tasks_ran)} | {app.get('unique_issues', 0)} | {app.get('total_excess_mb', 0.0)} |"
            )
        md_lines.append("")

        for bundle, app in sorted(report_payload["apps"].items(), key=lambda x: x[0]):
            md_lines.append(f"## {bundle}")
            md_lines.append("")
            md_lines.append(f"- tasks_ran: {app.get('tasks_ran')}")
            md_lines.append(f"- unique_issues: {app.get('unique_issues')}")
            md_lines.append(f"- total_excess_mb: {app.get('total_excess_mb')}")
            md_lines.append("")
            md_lines.append("| task | step | excess_mb | ratio_x | pixel_map_id | run_id | screenshot | annotated |")
            md_lines.append("|---:|---:|---:|---:|---|---|---|---|")
            for it in (app.get("issues") or [])[:200]:
                try:
                    md_lines.append(
                        "| "
                        + str(it.get("task_index") or 0)
                        + " | "
                        + str(it.get("step_index") or 0)
                        + " | "
                        + f"{float(it.get('excess_mb') or 0.0):.3f}"
                        + " | "
                        + f"{float(it.get('ratio_x') or 0.0):.2f}"
                        + " | "
                        + str(it.get("pixel_map_id") or "")
                        + " | "
                        + str(it.get("run_id") or "")
                        + " | "
                        + str(it.get("screenshot_file") or "")
                        + " | "
                        + str(it.get("annotated_screenshot_file") or "")
                        + " |"
                    )
                except Exception:
                    continue
            md_lines.append("")

        merged_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        log(f"Merged image-size report: {merged_md_path}")
        log(f"Merged image-size json: {merged_json_path}")
    except Exception as e:
        log(f"Failed to write merged image-size report: {type(e).__name__}: {e}")

    # Write report
    lines: list[str] = []
    lines.append("# Batch App Test Report")
    lines.append("")
    lines.append(f"- created_at: {iso_now()}")
    lines.append(f"- device_id: {device_id}")
    lines.append(f"- base_url: {args.base_url}")
    lines.append(f"- model: {args.model}")
    lines.append(f"- apps: {len(bundles)}")
    lines.append(f"- shuffle_tasks: {bool(args.shuffle_tasks)}")
    lines.append(f"- seed: {args.seed or 'default'}")
    lines.append(f"- tasks_per_app: {args.tasks_per_app}")
    lines.append(f"- max_steps: {args.max_steps}")
    lines.append(f"- delay_s: {delay_s}")
    lines.append("")
    lines.append("## Runs")
    lines.append("")
    lines.append("| bundle | task | status | run_id |")
    lines.append("|---|---:|---|---|")
    for row in summary_rows:
        lines.append(f"| {row['bundle']} | {row['task_index']} | {row['status']} | {row['run_id']} |")
    lines.append("")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")     

    if log_fp is not None:
        try:
            log_fp.write(f"\n# finished_at: {iso_now()}\n")
            log_fp.flush()
        except Exception:
            pass
        try:
            log_fp.close()
        except Exception:
            pass

    print(f"Saved runs to: {runs_root}")
    print(f"Wrote report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
