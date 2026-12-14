# -*- coding: utf-8 -*-
"""汽水音乐 看广告领 VIP —— ADB 无线版（无 OCR 依赖）

原理：adb uiautomator dump 读取界面无障碍节点文字/描述，
匹配到目标按钮就 adb shell input tap 点它的 bounds 中心。
不截图、不认字、不抢鼠标，电脑可正常使用。

用法：
    python qishui_adb.py                 # 默认无线设备 10.33.158.9:5555
    python qishui_adb.py --max-ads 8     # 最多领 8 次
    python qishui_adb.py --dry-run       # 只打印识别结果，不点击
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

def _app_dir():
    """程序所在目录：打包成 exe 后是 exe 目录，源码运行是脚本目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _find_adb():
    for c in (os.environ.get("ADB"),
              os.path.join(_app_dir(), "adb.exe"),
              r"C:\Users\luo\Downloads\scrcpy-v5.0.1\scrcpy-win64-v5.0.1\adb.exe"):
        if c and os.path.exists(c):
            return c
    return "adb"  # 最后靠系统 PATH


ADB = _find_adb()
DEFAULT_SERIAL = "10.33.158.9:5555"
LOG_FILE = os.path.join(_app_dir(), "worker.log")
STATS_FILE = os.path.join(_app_dir(), "stats.json")
CONFIG_FILE = os.path.join(_app_dir(), "config.json")

# 坐标基准分辨率。运行时读手机实际分辨率按比例换算，换手机一般不用改坐标
BASE_W, BASE_H = 1080, 2400

# 「领取成功 / N秒后可领取奖励」胶囊中心（右上角），1080×2400 实测 2026-12-13。
# 部分广告形态（WebView 落地页）里胶囊不在无障碍树里，dump 读不到，只能盲点这里。
# 换手机/换分辨率要重新截图量坐标。
CAPSULE_PT = (900, 143)

# 汽水音乐内置直播间（LunaDefaultLivePlayerActivity）右上角 ✕，1080×2400 实测 2026-12-13。
# 这类页面的返回键常被拦截，必须点 ✕ 才能退出。
LIVE_CLOSE_PT = (1014, 164)

NODE_RE = re.compile(r"<node[^>]*?/?>")
ATTR_RE = {
    k: re.compile(k + r'="([^"]*)"')
    for k in ("text", "content-desc", "bounds", "clickable", "class")
}


LAST_BEAT = [time.time()]


def watchdog(serial, stop_evt):
    """75 秒没有任何进展就判定卡死，重启 adb 把流程拉回来"""
    while not stop_evt.wait(10):
        if time.time() - LAST_BEAT[0] > 75:
            log("看门狗：75 秒无进展，重启 adb 连接")
            adb(serial, "kill-server", timeout=10)
            time.sleep(2)
            adb(serial, "connect", serial, timeout=10)
            LAST_BEAT[0] = time.time()


def _setup_stdout():
    """输出到管道（被界面读取）时强制 UTF-8。

    PyInstaller 打包后在 Windows 上默认按 GBK 写管道，界面按 UTF-8 解码
    就会满屏乱码（2026-12-13 实测）。命令行直接跑（tty）保持原编码，
    中文照常显示。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        # GBK 控制台遇到 ✕ 之类的字符会炸，降级成可编码的替代字符，别让日志中断流程
        enc = sys.stdout.encoding or "utf-8"
        print(line.encode(enc, "replace").decode(enc, "replace"), flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def adb(serial, *args, timeout=15):
    cmd = [ADB, "-s", serial] + list(args)
    try:
        p = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return ""


def discover_wireless(serial):
    """无线调试端口是动态的（40000+），不能写死 5555。

    用 mDNS 找手机当前广播的 _adb-tls-connect 地址，连上就返回新 serial。
    """
    try:
        p = subprocess.run([ADB, "mdns", "services"], capture_output=True, timeout=12,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in p.stdout.decode("utf-8", "replace").splitlines():
            if ("_adb-tls-connect._tcp" in line or "_adb._tcp" in line) and ":" in line:
                addr = line.split()[-1]
                if addr == serial:
                    return None
                # connect 是 adb 全局命令，不能带 -s
                try:
                    p2 = subprocess.run([ADB, "connect", addr], capture_output=True, timeout=10,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    msg = (p2.stdout + p2.stderr).decode("utf-8", "replace").strip()
                except subprocess.TimeoutExpired:
                    msg = "超时"
                log(f"mDNS 发现无线调试 {addr}：{msg or '无返回'}")
                if device_online(addr):
                    return addr
    except Exception as e:
        log(f"mDNS 发现失败：{e}")
    return None


def screen_size(serial, timeout=8):
    """读手机实际分辨率；读不到就按基准 1080×2400。"""
    out = adb(serial, "shell", "wm", "size", timeout=timeout)
    m = re.search(r"(\d+)\s*x\s*(\d+)", out)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        if w > 0 and h > 0:
            return w, h
    return BASE_W, BASE_H


def scaled_pt(pt, size):
    """把基准分辨率下的坐标换算到实际分辨率。"""
    w, h = size
    return (round(pt[0] * w / BASE_W), round(pt[1] * h / BASE_H))


def load_config():
    """读坐标校准结果（gui 的「坐标校准」保存的 config.json）。"""
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _valid_capsule(pt):
    """胶囊必须在屏幕顶部右侧，否则视为错误记录（例如误点了屏幕中间）。"""
    try:
        x, y = pt
        return 0 <= x <= BASE_W and 0 <= y <= BASE_H * 0.20 and x >= BASE_W * 0.45
    except Exception:
        return False


def _valid_live(pt):
    try:
        x, y = pt
        return 0 <= x <= BASE_W and 0 <= y <= BASE_H * 0.20 and x >= BASE_W * 0.60
    except Exception:
        return False


def resolve_coords(cfg, serial, size, model=""):
    """取当前设备的校准坐标（1080×2400 基准）。

    查找顺序：devices[serial] → 同型号+同分辨率 → devices["宽x高"] → 旧顶层格式 → 默认。
    按型号匹配能兼容「同一台手机换 USB/无线地址」和同型号换机。
    """
    devices = cfg.get("devices") or {}
    entry = devices.get(serial)
    if not entry and model:
        size_key = f"{size[0]}x{size[1]}"
        for v in devices.values():
            if v.get("model") == model and v.get("size") == size_key:
                entry = v
                break
    if not entry:
        entry = devices.get(f"{size[0]}x{size[1]}", {})
    entry = entry or {}
    cap = tuple(entry.get("capsule") or cfg.get("capsule") or CAPSULE_PT)
    live = tuple(entry.get("live_close") or cfg.get("live_close") or LIVE_CLOSE_PT)
    if not _valid_capsule(cap):
        cap = CAPSULE_PT
    if not _valid_live(live):
        live = LIVE_CLOSE_PT
    return cap, live


def _today_stat():
    """读今天已领次数和累计有记录的天数（不改文件）。"""
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        with open(STATS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return 0, 0
    return data.get(today, {}).get("count", 0), len(data)


def bump_stat():
    """领奖记账：stats.json 按日期累计，返回 (今天次数, 有记录的天数)。"""
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        with open(STATS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    day = data.setdefault(today, {"count": 0})
    day["count"] += 1
    day["last"] = f"{datetime.now():%H:%M:%S}"
    try:
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return day["count"], len(data)


def device_online(serial, timeout=8):
    """设备真的在 adb 列表里才算在线。

    掉线时 dump 必然失败、tap 静默成功（点到了虚空），日志却一直有输出，
    上层的“卡死”判断会被骗过去。所以每轮开头先确认设备存在。
    """
    out = adb(serial, "get-state", timeout=timeout).strip()
    return out == "device"


def _focused_window(serial, timeout=12):
    """只取当前焦点窗口那行（手机端 grep，只回传一行，快）。

    整个 dumpsys window 会列出后台残留的窗口：退出直播间后旧 Activity
    还在列表里，按“输出里含某 Activity”判断会误判成还在直播间，
    结果一直点 ✕（实测 2026-12-13 卡死点）。
    """
    out = adb(serial, "shell", "dumpsys window | grep mCurrentFocus", timeout=timeout)
    for line in out.splitlines():
        if "mCurrentFocus" in line:
            return line
    return ""


def in_live_activity(serial, timeout=12):
    """当前是不是汽水音乐内置直播间。直播间里 BACK 常被拦截，要直接点 ✕。"""
    return "LunaDefaultLivePlayerActivity" in _focused_window(serial, timeout)


def in_ad_activity(serial, timeout=12):
    """当前是不是激励视频广告页（ExcitingVideoActivity）。

    这类页面里「领取成功」胶囊经常不在 uiautomator 树里：dump 能成功，
    但只返回落地页的几条 WebView 节点，脚本会一直“空闲”。所以空闲时
    先确认还在广告页，再盲点胶囊，避免在主界面误点。
    """
    return "ExcitingVideoActivity" in _focused_window(serial, timeout)


def dump(serial):
    """返回当前界面所有含文字的节点 [(text, desc, bounds, clickable), ...]

    注意：视频/直播广告的画面上 uiautomator 永远等不到界面静止，会挂死在手机上，
    变成僵尸进程后把之后所有 dump 都堵死（表现为脚本“卡住”）。
    所以用设备端的 timeout 包一层，超时直接杀掉它。
    """
    out = adb(serial, "shell", "timeout", "6", "uiautomator", "dump", "/sdcard/ui.xml", timeout=14)
    if "dumped" not in out:
        # 可能已经有僵尸 uiautomator 卡着，清掉再试一次
        adb(serial, "shell", "pkill", "-f", "uiautomator", timeout=8)
        out = adb(serial, "shell", "timeout", "6", "uiautomator", "dump", "/sdcard/ui.xml", timeout=14)
    if "dumped" not in out:
        # 两次都没成功：别再读旧文件（那是上一次的界面，会误判）
        return []
    xml = adb(serial, "shell", "cat", "/sdcard/ui.xml", timeout=12)
    nodes = []
    for m in NODE_RE.finditer(xml):
        g = m.group()
        a = {k: (r.search(g).group(1) if r.search(g) else "") for k, r in ATTR_RE.items()}
        text, desc = a["text"].strip(), a["content-desc"].strip()
        if text or desc:
            nodes.append((text, desc, a["bounds"], a["clickable"] == "true"))
    return nodes


def center(bounds):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def tap(serial, pt, dry_run=False):
    if dry_run:
        log(f"  [dry-run] 点击 {pt}")
        return
    adb(serial, "shell", "input", "tap", str(pt[0]), str(pt[1]), timeout=8)


def screencap(serial):
    cmd = [ADB, "-s", serial, "exec-out", "screencap", "-p"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.stdout if p.stdout[:8] == b"\x89PNG\r\n\x1a\n" else b""
    except subprocess.TimeoutExpired:
        return b""


def png_rgb(data):
    """纯标准库解 PNG（screencap 输出 8bit RGB/RGBA），返回 (w, h, ch, bytes)"""
    import zlib
    pos, idat = 8, b""
    w = h = bd = ct = 0
    while pos < len(data):
        ln = int.from_bytes(data[pos:pos + 4], "big")
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            w = int.from_bytes(chunk[0:4], "big")
            h = int.from_bytes(chunk[4:8], "big")
            bd, ct = chunk[8], chunk[9]
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
    if bd != 8 or ct not in (2, 6):
        return 0, 0, 0, b""
    ch = 3 if ct == 2 else 4
    bpp, stride = ch, w * ch
    raw = zlib.decompress(idat)
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]; p += 1
        line = bytearray(raw[p:p + stride]); p += stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, ch, out


def find_green_button(png):
    """找屏幕中部的大块绿色按钮（领取奖励），返回坐标或 None"""
    w, h, ch, px = png_rgb(png)
    if not w:
        return None
    stride = w * ch
    x1, x2 = int(w * 0.12), int(w * 0.88)
    y1, y2 = int(h * 0.45), int(h * 0.70)
    cnt = sx = sy = 0
    for y in range(y1, y2, 2):
        base = y * stride
        for x in range(x1, x2, 2):
            i = base + x * ch
            r, g, b = px[i], px[i + 1], px[i + 2]
            if g > 110 and g - r > 55 and g - b > 55:
                cnt += 1; sx += x; sy += y
    if cnt < 800:          # 约 3200 像素（隔行隔列采样）
        return None
    return sx // cnt, sy // cnt


def find_red_button(png):
    """找屏幕中部的大块红色按钮（「领取奖励」「立即领取」等），返回中心坐标或 None。"""
    w, h, ch, px = png_rgb(png)
    if not w:
        return None
    stride = w * ch
    x1, x2 = int(w * 0.10), int(w * 0.90)
    y1, y2 = int(h * 0.35), int(h * 0.75)
    cnt = sx = sy = 0
    for y in range(y1, y2, 2):
        base = y * stride
        for x in range(x1, x2, 2):
            i = base + x * ch
            r, g, b = px[i], px[i + 1], px[i + 2]
            if r > 170 and g < 90 and b < 90:
                cnt += 1
                sx += x
                sy += y
    if cnt < 1500:
        return None
    return sx // cnt, sy // cnt


COUNTDOWN_RE = re.compile(r"\d+\s*秒后")

# 直播间里才有的字样，用来判断“已经进去了”
LIVE_WORDS = ("在线观众", "本场点赞", "加入粉丝团")

# 顺序有意义：先匹配“能领奖/能继续”的，最后才是“直播取消”
ACTIONS = [
    # 「领取奖励」必须排在「领取成功」前面：弹窗出现时，背景里那个领取胶囊还在，
    # 如果先匹配「领取成功」就会一直点它，永远进不了下一支广告（实测卡死点）。
    ("领取奖励", "领取奖励"),     # 二次确认领奖（弹窗里的主按钮）
    ("领取成功", None),          # 看完广告后的领取胶囊
    ("立即领", "立即领"),
    ("继续领", "继续领"),
    ("去领取", "去领取"),
    ("跳过", "跳过"),             # 开屏/其他广告的跳过
    ("取消", "取消"),             # 直播广告倒计时内的取消
    ("关闭", "关闭"),             # 已经进入直播间的右上角 X
]

NEVER = {"坚持退出"}

# 出现这些字样说明今天刷到头了，自动停
STOP_WORDS = ("明日再来", "已达上限", "已领完", "今日已领", "明天再来")


def decide(nodes):
    """返回 (动作名, 坐标) 或 (None, None)"""
    # 倒计时阶段：整体处于“N秒后可领取奖励”，什么都不点，避免误点关闭
    joined = " ".join(t + " " + d for t, d, _, _ in nodes)
    if COUNTDOWN_RE.search(joined):
        return "等待倒计时", None

    # 「再看 N 秒得 第X天VIP」挽留弹窗：要点绿色「继续观看」，不是退出
    if any("秒得" in (t + d) for t, d, _, _ in nodes):
        for text, desc, bounds, _ in nodes:
            if (text or desc) == "继续观看":
                pt = center(bounds)
                if pt:
                    return f"继续观看<{pt}>", pt

    # 真正想退出直播时的「退出不看了」确认
    if any("退出不看了" in (t + d) for t, d, _, _ in nodes):
        for text, desc, bounds, _ in nodes:
            if (text or desc) == "退出":
                pt = center(bounds)
                if pt:
                    return f"确认退出<{pt}>", pt

    # 已经进到直播间：优先点右上角「关闭」，点不到就退回上一页
    if any(w in joined for w in LIVE_WORDS):
        for text, desc, bounds, clickable in nodes:
            if (text or desc) == "关闭":
                pt = center(bounds)
                if pt:
                    return f"关闭直播间<{pt}>", pt
        return "直播-BACK", None

    for key, exact in ACTIONS:
        for text, desc, bounds, clickable in nodes:
            blob = text or desc
            if key not in blob:
                continue
            if blob in NEVER or any(n in blob for n in NEVER):
                continue
            if exact and key != "领取成功" and blob != exact:
                # 允许略微不同的文案，但要求短（避免把长描述当按钮）
                if len(blob) > 8:
                    continue
            pt = center(bounds)
            if pt:
                return f"{key}<{blob}>", pt
    return None, None


def main():
    _setup_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default=DEFAULT_SERIAL)
    ap.add_argument("--max-ads", type=int, default=4, help="领奖次数上限，达到后退出")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    # 单实例锁：防止双击两次、两个进程抢同一个手机（会互相打断，表现为“卡住不动”）
    import msvcrt
    lock_path = os.path.join(_app_dir(), "run.lock")
    lock = open(lock_path, "a+")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        log("已经有一个实例在运行了，本窗口退出（不要同时开两个）")
        sys.exit(5)

    # 传进来的 serial 不在线就先自动找无线调试端口（bat 里写死 5555 也能用）
    if not device_online(args.serial):
        found = discover_wireless(args.serial)
        if found:
            args.serial = found

    log(f"启动 serial={args.serial} max_ads={args.max_ads} dry_run={args.dry_run}")
    size = screen_size(args.serial)
    model = adb(args.serial, "shell", "getprop", "ro.product.model", timeout=8).strip()
    if any(x in model.lower() for x in ("error", "not found", "adb")):
        model = ""
    cfg = load_config()
    cap_base, live_base = resolve_coords(cfg, args.serial, size, model)
    capsule = scaled_pt(cap_base, size)
    live_close = scaled_pt(live_base, size)
    src = "校准记录" if cfg.get("devices") else "默认坐标"
    log(f"{model or '未知机型'} {size[0]}x{size[1]}，胶囊 {capsule}，直播间关闭 {live_close}（{src}）")

    today_n, total_days = _today_stat()
    log(f"今日已领 {today_n} 次（累计 {total_days} 天）")

    rewards = 0
    exit_code = 0
    last_action = None
    idle = 0
    fails = 0
    last_tap = {}
    offline_since = None
    last_progress = time.time()
    stalls = 0

    import threading
    stop_evt = threading.Event()
    threading.Thread(target=watchdog, args=(args.serial, stop_evt), daemon=True).start()

    while rewards < args.max_ads:
        LAST_BEAT[0] = time.time()

        # 卡死恢复：3 分钟没有任何有效点击，按一次返回键；连按三次无效就退出重开
        if time.time() - last_progress > 180:
            stalls += 1
            last_progress = time.time()
            if stalls >= 3:
                log("多次恢复无效（连续 9 分钟无进展），退出交由界面/看护重开")
                exit_code = 4
                break
            log(f"3 分钟没有有效动作，第 {stalls} 次恢复：按返回键")
            adb(args.serial, "shell", "input", "keyevent", "4", timeout=8)
            time.sleep(2)
            continue

        # 设备掉线就直接停手，别再去盲点不存在的屏幕
        if not device_online(args.serial):
            fails = 0
            if offline_since is None:
                offline_since = time.time()
                log(f"设备不在线（{args.serial}）：检查数据线 / USB 调试，先暂停盲点")
            off = int(time.time() - offline_since)
            if off >= 120:
                # 退出让看护程序重新挑一台在线设备（可能换成无线或换了根线）
                log(f"掉线已 {off} 秒，退出交由看护程序重连")
                exit_code = 3
                break
            if off >= 30 and off % 30 < 10:
                log(f"仍在等待设备上线（{off}s），重新扫无线调试端口")
                found = discover_wireless(args.serial)
                if found:
                    args.serial = found
                    offline_since = None
                    log(f"已切到新地址 {found}")
                    continue
            time.sleep(10)
            continue
        if offline_since is not None:
            log(f"设备已恢复（掉线 {int(time.time() - offline_since)}s）")
            offline_since = None

        # 进了内置直播间：dump 在直播画面常读不到，BACK 也会被拦截，
        # 直接点右上角 ✕ 退出去，再继续领奖流程
        if in_live_activity(args.serial):
            log(f"在直播间，点右上角关闭 {live_close}")
            tap(args.serial, live_close, args.dry_run)
            last_progress = time.time()
            time.sleep(2)
            continue

        nodes = dump(args.serial)
        if not nodes:
            fails += 1
            log(f"界面读取失败 ×{fails}（可能正在切页）")
            if fails >= 2:
                # 界面读不到（直播广告画面一直在动，dump 永远等不到静止）
                # 改用截图找绿色「领取奖励」按钮
                pt2 = find_green_button(screencap(args.serial))
                if pt2:
                    log(f"截图兜底：发现绿色按钮 -> {pt2}")
                    tap(args.serial, pt2, args.dry_run)
                    last_progress = time.time()
                    time.sleep(2)
                    continue
                # 读不到界面说明画面一直在动（视频/落地页/直播），
                # 直接点右上角「领取成功」胶囊：广告还在播时点它只会弹提示，无害；
                # 播完后点它就是正常领奖。
                log(f"截图兜底：盲点领取成功胶囊 {capsule}")
                tap(args.serial, capsule, args.dry_run)
                last_progress = time.time()
                time.sleep(2)
            if fails >= 4:
                if ":" in args.serial:
                    msg = adb(args.serial, "connect", args.serial, timeout=10).strip()
                    log(f"连续读取失败，尝试无线重连：{msg or '无返回'}")
                else:
                    log("连续读取失败（USB 设备），下一轮先查设备是否还在")
                fails = 0
            time.sleep(2)
            continue
        fails = 0

        if any(any(w in t or w in d for w in STOP_WORDS) for t, d, _, _ in nodes):
            log("检测到今日额度用尽/明日再来，停止")
            break

        action, pt = decide(nodes)

        if action is None:
            idle += 1
            # 弹窗/落地页按钮读不到时，用截图找中部的大块红/绿按钮
            # （「再看N个视频」的红色领取奖励、绿色领取奖励等）
            if idle % 2 == 1:
                shot = screencap(args.serial)
                ptc = find_red_button(shot) or find_green_button(shot)
                if ptc:
                    log(f"截图兜底：发现中部按钮 -> {ptc}")
                    tap(args.serial, ptc, args.dry_run)
                    last_progress = time.time()
                    time.sleep(1.5)
                    continue
            # 广告页兜底：激励视频落地页的「领取成功」胶囊常在无障碍树外，
            # dump 成功却读不到按钮。空闲两轮以上且仍在广告页就盲点胶囊。
            # 广告没播完时会弹「还需等待」，无害；播完点它就是领奖。
            if idle >= 2 and idle % 2 == 0 and in_ad_activity(args.serial):
                log(f"广告页读不到按钮，盲点领取胶囊 {capsule}")
                tap(args.serial, capsule, args.dry_run)
                last_progress = time.time()
                time.sleep(1)
                continue
            if idle % 10 == 0:
                log(f"空闲中（第 {idle} 轮），未识别到可点按钮")
            time.sleep(args.interval)
            continue

        idle = 0
        if pt is None:
            if action == "直播-BACK":
                log("在直播间但找不到关闭按钮，按返回键退出")
                adb(args.serial, "shell", "input", "keyevent", "4", timeout=8)
                time.sleep(2)
                last_tap.clear()
                continue
            time.sleep(1)
            continue

        # 同一按钮 8 秒内只点一次：防止界面卡住时对同一个残影狂点、刷出虚的“已领”
        key = (action, pt)
        now = time.time()
        if key in last_tap and now - last_tap[key] < 8:
            time.sleep(2)
            continue
        last_tap[key] = now

        if action != last_action:
            log(f"识别到 {action} -> {pt}")
            last_action = action
        tap(args.serial, pt, args.dry_run)
        last_progress = time.time()
        stalls = 0

        if action.startswith("领取奖励"):
            rewards += 1
            log(f"✅ 已领 {rewards}/{args.max_ads}")
            if not args.dry_run:
                today_n, total_days = bump_stat()
                log(f"今日已领 {today_n} 次（累计 {total_days} 天）")
        time.sleep(1.5)

    log("结束")
    sys.exit(exit_code)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("手动中断")
        sys.exit(0)
