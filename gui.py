# -*- coding: utf-8 -*-
"""汽水音乐自动领VIP —— 图形界面

双击「启动界面.bat」运行。点「开始」接管手机自动领奖，日志实时滚动，
顶部显示设备状态、当前动作和已领次数。
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import messagebox, scrolledtext, simpledialog, ttk

try:
    from qishui_adb import png_rgb
except Exception:  # 打包异常时退回手动校准
    png_rgb = None

FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    BASE = os.path.dirname(sys.executable)
    SCRIPT = os.path.join(BASE, "qishui_worker.exe")
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
    SCRIPT = os.path.join(BASE, "qishui_adb.py")


def _find_adb():
    for c in (os.environ.get("ADB"),
              os.path.join(BASE, "adb.exe"),
              r"C:\Users\luo\Downloads\scrcpy-v5.0.1\scrcpy-win64-v5.0.1\adb.exe"):
        if c and os.path.exists(c):
            return c
    return "adb"


ADB = _find_adb()

VERSION = "1.5.0"


def _sane_cap(v):
    try:
        x, y = v
        return 0 <= y <= 480 and x >= 486
    except Exception:
        return False


def _sane_live(v):
    try:
        x, y = v
        return 0 <= y <= 480 and x >= 648
    except Exception:
        return False
GITHUB_REPO = "65316/qishui-auto-vip"


def auto_detect_capsule(png_path):
    """在截图顶部条带里找最右侧的「白字胶囊」（领取成功 / N秒后可领取奖励）。

    广告页顶部是「深色底 + 白字」的一排胶囊：左「广告」、中「反馈」、
    右「领取成功 / N秒后可领取奖励」。按白色像素分列，取最右的一组白字，
    它的中心就是胶囊要点的位置。找不到返回 None（交给手动点）。
    """
    if png_rgb is None:
        return None
    try:
        with open(png_path, "rb") as f:
            w, h, ch, px = png_rgb(f.read())
    except Exception:
        return None
    if not w:
        return None
    stride = w * ch
    y1, y2 = int(h * 0.02), int(h * 0.10)
    step_y = max(1, (y2 - y1) // 40)
    step_x = max(1, w // 500)

    rows = []
    for x in range(0, w, step_x):
        cnt = total = 0
        for y in range(y1, y2, step_y):
            i = y * stride + x * ch
            r, g, b = px[i], px[i + 1], px[i + 2]
            total += 1
            if r > 200 and g > 200 and b > 200:
                cnt += 1
        rows.append((x, cnt / total if total else 0))

    cols = [x for x, ratio in rows if ratio > 0.02]
    if not cols:
        return None

    merge_gap = max(step_x * 6, int(w * 0.06))
    groups = []
    start = prev = cols[0]
    for x in cols[1:]:
        if x - prev <= merge_gap:
            prev = x
        else:
            groups.append((start, prev))
            start = prev = x
    groups.append((start, prev))
    groups = [g for g in groups if 20 <= (g[1] - g[0]) <= w * 0.5]
    if not groups:
        return None

    x1, x2 = groups[-1]  # 最右侧一组白字（领取成功 / ✕）
    ys = []
    for y in range(y1, y2, step_y):
        for x in range(x1, x2, max(1, step_x)):
            i = y * stride + x * ch
            r, g, b = px[i], px[i + 1], px[i + 2]
            if r > 200 and g > 200 and b > 200:
                ys.append(y)
                break
    if not ys:
        return None
    return ((x1 + x2) // 2, (min(ys) + max(ys)) // 2)

HELP_TEXT = """【日常使用】
1. 手机打开汽水音乐 →「看广告领 VIP」页面
2. 点「测试连接」确认设备在线（会显示 USB 还是无线）
3. 点「开始」，窗口最小化就行，别关
4. 刷到当天额度用完会自动停，日志显示「明日再来」

【连接失败怎么重连】
① 提示「没检测到手机」
   - 手机开发者选项 → 无线调试：确认是打开的（手机重启后经常自己关）
   - 手机和电脑必须连同一个 Wi-Fi：电脑 IP 192.168.10.x，手机也必须是 192.168.10.x
   - 手机无线调试页面里能看到当前的 IP:端口

② 提示「shell 没返回」或经常「界面读取失败」
   - 手机省电把后台杀了：把汽水音乐加入「不受电池优化限制」，充电时不要锁屏

③ 手动重连（电脑按 Win+R 输入 cmd 回车，逐条执行）：
   adb kill-server
   adb connect 手机IP:端口
   （IP:端口 用手机无线调试页面显示的，常见是 192.168.10.66:5555）
   然后界面点「测试连接」

④ 以上都不行 → 插数据线：
   开发者选项 → USB 调试 打开 → 插线 → 手机上点「允许」→ 界面点「测试连接」

【换新手机：无线配对，只需一次】
1. 手机开无线调试 → 点「使用配对码配对设备」
   → 屏幕显示 IP:配对端口 和 6 位配对码
2. 电脑开 cmd，执行：
   adb pair 手机IP:配对端口
   提示输入配对码时输入那 6 位，看到 Successfully paired 就成
3. 再执行：
   adb connect 手机IP:5555
   （地址用无线调试页面显示的，不一定是 5555）
4. 界面点「测试连接」→ 显示「（无线）」即成功

【换新手机：要改坐标（重点）】
坐标已按分辨率自动换算，多数手机不用改。如果日志一直「空闲中」、领不到，
说明按钮位置对不上，用界面上的「📐 坐标校准」：
1. 手机停在广告页（能看到右上角胶囊 / 直播间）
   ⚠️ 画面中间是「再看 N 个视频」弹窗时先点掉弹窗，等下一支广告再校准，
   顶部没有胶囊的画面自动检测会找不到
2. 点「📐 坐标校准」，它会自动截当前手机屏幕
3. 点「🤖 自动检测胶囊」自动标位置，检测不到再手动在图上点按钮中心
4. 点「🧪 测试点击」看手机上有没有点中（没中就在图上再点准一点）
5. 点「💾 保存」，关掉后重新点「开始」生效

也可以手动改 qishui_adb.py 顶部：
   CAPSULE_PT = (x, y)
   LIVE_CLOSE_PT = (x, y)
（这两个是 1080×2400 基准坐标，程序按实际分辨率换算）

【日志怎么看】
- 「盲点领取胶囊」「识别到 领取奖励」 → 正常在刷
- 「空闲中」连续一分钟以上不领 → 卡住了，按上面的重连步骤查
- 「明日再来」「已达上限」 → 今天的刷完了
- 「设备不在线」 → 连接掉了，按【连接失败怎么重连】处理
"""

ACTION_RE = re.compile(r"识别到 (.+?) ->")
REWARD_RE = re.compile(r"已领 (\d+)/(\d+)")
CLAIM_RE = re.compile(r"识别到 领取奖励")
LIVE_RE = re.compile(r"在直播间")
CAPSULE_RE = re.compile(r"盲点领取胶囊")
FAIL_RE = re.compile(r"界面读取失败")
DONE_RE = re.compile(r"结束|明日再来|达到上限|已领完")
STAT_RE = re.compile(r"今日已领 (\d+) 次（累计 (\d+) 天）")
LOCK_RE = re.compile(r"已经有一个实例")


class App:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.q = queue.Queue()
        self.auto_restart = tk.BooleanVar(value=True)
        self.user_stopped = False
        self.reward_count = 0
        self.claim_count = 0
        self._sched_last = ""

        root.title(f"汽水音乐 自动领VIP  v{VERSION}")
        root.geometry("680x560")
        root.minsize(520, 420)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self._refresh_profiles()
        self._poll()
        self.root.after(5000, self._sched_tick)

    # ---------- 界面 ----------
    def _build(self):
        top = tk.Frame(self.root, padx=10, pady=8)
        top.pack(fill="x")

        self.btn_start = tk.Button(top, text="▶ 开始", width=10, command=self.start)
        self.btn_start.pack(side="left")
        self.btn_stop = tk.Button(top, text="■ 停止", width=10, command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.btn_test = tk.Button(top, text="🔍 测试连接", width=10, command=self.test_connection)
        self.btn_test.pack(side="left")
        self.btn_help = tk.Button(top, text="❓ 使用说明", width=10, command=self.show_help)
        self.btn_help.pack(side="left", padx=6)
        self.btn_update = tk.Button(top, text="🔄 检查更新", width=10, command=self.check_update)
        self.btn_update.pack(side="left")

        tk.Label(top, text="次数上限").pack(side="left", padx=(14, 2))
        self.var_max = tk.StringVar(value="999")
        tk.Entry(top, textvariable=self.var_max, width=6).pack(side="left")
        self.chk_auto = tk.Checkbutton(top, text="掉线自动重开", variable=self.auto_restart)
        self.chk_auto.pack(side="left", padx=10)

        self.lbl_state = tk.Label(top, text="就绪", fg="#555")
        self.lbl_state.pack(side="right")

        sched = tk.Frame(self.root, padx=10)
        sched.pack(fill="x")
        self.var_sched_on = tk.BooleanVar(value=False)
        tk.Checkbutton(sched, text="定时开始", variable=self.var_sched_on,
                       command=self._toggle_sched).pack(side="left")
        self.var_sched_time = tk.StringVar(value="09:00")
        tk.Entry(sched, textvariable=self.var_sched_time, width=8).pack(side="left", padx=4)
        self.lbl_sched = tk.Label(sched, text="每天到点自动开始（界面要开着）", fg="#888")
        self.lbl_sched.pack(side="left", padx=6)
        tk.Button(sched, text="📐 坐标校准", command=self.show_calibrate).pack(side="right")
        tk.Button(sched, text="🧹 清理后台", command=self.cleanup_background).pack(side="right", padx=6)
        tk.Button(sched, text="📱 设备档案", command=self.show_devices).pack(side="right")

        info = tk.Frame(self.root, padx=10)
        info.pack(fill="x")
        prof = tk.Frame(info)
        prof.pack(fill="x")
        tk.Label(prof, text="档案：").pack(side="left")
        self.var_profile = tk.StringVar()
        self.cmb_profile = ttk.Combobox(prof, textvariable=self.var_profile,
                                        state="readonly", width=26)
        self.cmb_profile.pack(side="left")
        self.cmb_profile.bind("<<ComboboxSelected>>", self._apply_profile)
        tk.Button(prof, text="➕ 新建", command=self._new_profile).pack(side="left", padx=6)
        self.lbl_device = tk.Label(info, text="设备：检查中…", anchor="w")
        self.lbl_device.pack(fill="x")
        self.lbl_coord = tk.Label(info, text="坐标：默认（按分辨率换算）", anchor="w", fg="#555")
        self.lbl_coord.pack(fill="x")
        self.lbl_action = tk.Label(info, text="当前：—", anchor="w")
        self.lbl_action.pack(fill="x")
        self.lbl_reward = tk.Label(info, text="今日已领：0 次（累计 0 天）", anchor="w")
        self.lbl_reward.pack(fill="x")

        self.txt = scrolledtext.ScrolledText(self.root, height=18, state="disabled",
                                             font=("Microsoft YaHei UI", 9), wrap="word")
        self.txt.pack(fill="both", expand=True, padx=10, pady=6)
        self.txt.tag_configure("ok", foreground="#0a7d0a")
        self.txt.tag_configure("warn", foreground="#b06a00")
        self.txt.tag_configure("muted", foreground="#888888")

        self._log("点「开始」接管手机：请先在手机上打开汽水音乐「看广告领VIP」页面。", "muted")
        self._check_device()

    def _set_state(self, text, color="#555"):
        self.lbl_state.config(text=text, fg=color)

    # ---------- 日志 ----------
    def _log(self, line, tag=None):
        self.txt.config(state="normal")
        self.txt.insert("end", line + "\n", tag or ())
        # 只保留最近 2000 行，防止越跑越卡
        try:
            lines = int(self.txt.index("end-1c").split(".")[0])
            if lines > 2000:
                self.txt.delete("1.0", "200.0")
        except ValueError:
            pass
        self.txt.config(state="disabled")
        self.txt.see("end")

    # ---------- 设备 ----------
    def _adb_devices(self):
        try:
            out = subprocess.run(
                [ADB, "devices"], capture_output=True, text=True, timeout=12,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except Exception as e:
            return [], f"adb 检查失败：{e}"
        serials = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[-1] == "device":
                serials.append(parts[0])
        if serials:
            return serials, None
        return [], "没检测到手机（插好数据线，或手机和电脑连同一 Wi-Fi 开无线调试）"

    def _pick(self, serials):
        """优先无线（带 : 的地址），这样拔掉数据线也能继续刷。"""
        wireless = [s for s in serials if ":" in s]
        return (wireless or serials)[0]

    def _connect_wireless(self, timeout=12):
        """mDNS 找手机当前广播的调试端口并 adb connect，返回地址或 None。

        Android 11+ 配对后广播 _adb-tls-connect._tcp，部分机型（如 MIUI）
        广播 _adb._tcp（固定 5555），两种都认，IP 变了也能找到。
        """
        try:
            out = subprocess.run(
                [ADB, "mdns", "services"], capture_output=True, text=True, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except Exception:
            return None
        cands = []
        for line in out.splitlines():
            if ("_adb-tls-connect._tcp" in line or "_adb._tcp" in line) and ":" in line:
                addr = line.split()[-1]
                if re.match(r"^[\d.]+:\d+$", addr):
                    cands.append(addr)
        for addr in cands:
            try:
                r = subprocess.run(
                    [ADB, "connect", addr], capture_output=True, text=True, timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if "connected to" in (r.stdout + r.stderr):
                    return addr
            except Exception:
                continue
        return None

    def _ensure_serial(self):
        serials, err = self._adb_devices()
        if serials:
            return self._pick(serials), err
        found = self._connect_wireless()
        if found:
            time.sleep(1)
            serials, err = self._adb_devices()
            if serials:
                return self._pick(serials), None
            return found, None
        return None, err

    def _check_device(self):
        def work():
            serial, err = self._ensure_serial()
            if serial:
                model = ""
                try:
                    model = subprocess.run(
                        [ADB, "-s", serial, "shell", "getprop", "ro.product.model"],
                        capture_output=True, text=True, timeout=8,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    ).stdout.strip()
                    if any(x in model.lower() for x in ("error", "not found", "adb")):
                        model = ""
                except Exception:
                    pass
                name = self._device_name(serial, model)
                head = f"{name}（{model}）" if (name and model) else (name or model or serial)
                label = ("设备：✅ " + head + " · " + serial +
                         ("（无线）" if ":" in serial else "（USB）"))
            else:
                label = "设备：❌ " + (err or "")

            def done():
                self.lbl_device.config(
                    text=label, fg=("#0a7d0a" if serial else "#a00000"))
                self._update_coord_label(serial)
                self._refresh_profiles()
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _update_coord_label(self, serial=None):
        serial = serial or getattr(self, "serial", None)
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                devices = (json.load(f).get("devices") or {})
        except Exception:
            devices = {}
        rec = devices.get(serial) or {}
        cap = rec.get("capsule") if _sane_cap(rec.get("capsule")) else None
        live = rec.get("live_close") if _sane_live(rec.get("live_close")) else None
        if cap or live:
            parts = []
            if cap:
                parts.append("胶囊 " + str(tuple(cap)))
            if live:
                parts.append("直播间✕ " + str(tuple(live)))
            self.lbl_coord.config(text="坐标：本机校准 " + "，".join(parts), fg="#0a7d0a")
        elif rec.get("capsule") or rec.get("live_close"):
            self.lbl_coord.config(text="坐标：记录无效已忽略，用默认", fg="#b06a00")
        else:
            self.lbl_coord.config(text="坐标：默认（按分辨率换算）", fg="#555")

    # ---------- 档案（登录/选择页） ----------
    def _load_profiles(self):
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                devices = (json.load(f).get("devices") or {})
        except Exception:
            return []
        return [(v.get("name"), k) for k, v in devices.items() if v.get("name")]

    def _refresh_profiles(self):
        self._profiles = self._load_profiles()
        self.cmb_profile.config(values=[n for n, _ in self._profiles])
        serial = getattr(self, "serial", None)
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                devices = (json.load(f).get("devices") or {})
        except Exception:
            devices = {}
        e = devices.get(serial) or {}
        if e.get("name"):
            self.var_profile.set(e["name"])

    def _apply_profile(self, event=None):
        name = self.var_profile.get()
        key = next((k for n, k in getattr(self, "_profiles", []) if n == name), None)
        if not key:
            return
        serial = getattr(self, "serial", None)
        if not serial:
            serials, _ = self._adb_devices()
            serial = self._pick(serials) if serials else None
        if not serial:
            messagebox.showwarning("没设备", "先连上手机，再选择档案")
            return
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
        devices = cfg.setdefault("devices", {})
        src = devices.get(key) or {}
        dst = devices.setdefault(serial, {})
        for k in ("name", "brand", "model", "size"):
            if src.get(k):
                dst[k] = src[k]
        if _sane_cap(src.get("capsule")):
            dst["capsule"] = src["capsule"]
        if _sane_live(src.get("live_close")):
            dst["live_close"] = src["live_close"]
        dst["last_seen"] = time.strftime("%Y-%m-%d %H:%M")
        with open(os.path.join(BASE, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        self.serial = serial
        self._update_coord_label(serial)
        self._log(f"已应用档案「{name}」到 {serial}，点开始生效", "ok")

    def _new_profile(self):
        win = tk.Toplevel(self.root)
        win.title("新建手机档案")
        win.geometry("420x400")
        serial = getattr(self, "serial", None)
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                pre = (json.load(f).get("devices") or {}).get(serial) or {}
        except Exception:
            pre = {}
        cap = pre.get("capsule") or ["", ""]
        live = pre.get("live_close") or ["", ""]
        rows = [
            ("名称（必填）", "name", pre.get("name", "")),
            ("品牌", "brand", pre.get("brand", "")),
            ("型号", "model", pre.get("model", "")),
            ("分辨率（如 1080x2412）", "size", pre.get("size", "1080x2400")),
            ("胶囊 X（手机像素）", "capx", cap[0]),
            ("胶囊 Y（手机像素）", "capy", cap[1]),
            ("直播间✕ X", "livex", live[0]),
            ("直播间✕ Y", "livey", live[1]),
        ]
        fields = {}
        for label, key, default in rows:
            row = tk.Frame(win)
            row.pack(fill="x", padx=12, pady=3)
            tk.Label(row, text=label, width=20, anchor="w").pack(side="left")
            var = tk.StringVar(value=str(default if default not in (None, "") else ""))
            tk.Entry(row, textvariable=var, width=22).pack(side="left", fill="x", expand=True)
            fields[key] = var
        tk.Label(win, text="点位填手机截图上看到的实际像素（留空则用默认坐标）",
                 fg="#888", font=("Microsoft YaHei UI", 9)).pack(pady=(6, 2))

        def save():
            name = fields["name"].get().strip()
            if not name:
                messagebox.showwarning("缺少名称", "名称必填")
                return
            try:
                sw, sh = [int(x) for x in re.split(r"[xX×*]", fields["size"].get().strip())]
                if sw <= 0 or sh <= 0:
                    raise ValueError
            except Exception:
                messagebox.showwarning("分辨率不对", "格式如 1080x2412")
                return

            def num(key):
                try:
                    return int(float(fields[key].get().strip()))
                except Exception:
                    return None

            entry = {"name": name,
                     "brand": fields["brand"].get().strip(),
                     "model": fields["model"].get().strip(),
                     "size": f"{sw}x{sh}",
                     "last_seen": time.strftime("%Y-%m-%d %H:%M")}
            cx, cy = num("capx"), num("capy")
            lx, ly = num("livex"), num("livey")
            if cx is not None and cy is not None:
                entry["capsule"] = [round(cx * 1080 / sw), round(cy * 2400 / sh)]
                if not _sane_cap(entry["capsule"]):
                    messagebox.showwarning(
                        "坐标不对", "胶囊坐标看起来在屏幕中部/左侧。\n胶囊应在右上角，请重新填写")
                    return
            if lx is not None and ly is not None:
                entry["live_close"] = [round(lx * 1080 / sw), round(ly * 2400 / sh)]
                if not _sane_live(entry["live_close"]):
                    messagebox.showwarning(
                        "坐标不对", "直播间✕坐标看起来在屏幕中部/左侧。\n✕应在右上角，请重新填写")
                    return
            s = getattr(self, "serial", None)
            key = s or ("manual-" + time.strftime("%Y%m%d%H%M%S"))
            try:
                with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}
            cfg.setdefault("devices", {})[key] = entry
            with open(os.path.join(BASE, "config.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
            self._refresh_profiles()
            self.var_profile.set(name)
            self._update_coord_label(key)
            self._log(f"已新建档案「{name}」（{sw}x{sh}），点开始生效", "ok")
            win.destroy()

        tk.Button(win, text="💾 保存", width=12, command=save).pack(pady=10)

    def _device_name(self, serial, model=""):
        """查这台手机在档案里的名字：先按序列号，再按同型号兜底。"""
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                devices = (json.load(f).get("devices") or {})
        except Exception:
            return ""
        e = devices.get(serial) or {}
        if e.get("name"):
            return e["name"]
        if model:
            for v in devices.values():
                if v.get("model") == model and v.get("name"):
                    return v["name"]
        return ""

    # ---------- 设备档案 ----------
    def show_devices(self):
        cfg_path = os.path.join(BASE, "config.json")
        win = tk.Toplevel(self.root)
        win.title("设备档案")
        win.geometry("800x430")
        cols = ("name", "brand", "model", "size", "serial", "capsule", "live")
        heads = {"name": "名称", "brand": "品牌", "model": "型号", "size": "分辨率",
                 "serial": "序列号", "capsule": "胶囊", "live": "直播间✕"}
        widths = {"name": 120, "brand": 80, "model": 100, "size": 90,
                  "serial": 150, "capsule": 90, "live": 90}
        tv = ttk.Treeview(win, columns=cols, show="headings", height=14)
        for c in cols:
            tv.heading(c, text=heads[c])
            tv.column(c, width=widths[c], anchor="w")
        tv.pack(fill="both", expand=True, padx=10, pady=8)

        def load_cfg():
            try:
                with open(cfg_path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}

        def save_cfg(cfg):
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)

        def refresh():
            tv.delete(*tv.get_children())
            for k, v in (load_cfg().get("devices") or {}).items():
                tv.insert("", "end", iid=k, values=(
                    v.get("name", ""), v.get("brand", ""), v.get("model", ""),
                    v.get("size", ""), k,
                    str(tuple(v.get("capsule") or ())),
                    str(tuple(v.get("live_close") or ())),
                ))
        refresh()

        def selected():
            sel = tv.selection()
            return sel[0] if sel else None

        def rename():
            k = selected()
            if not k:
                messagebox.showinfo("提示", "先选一条档案")
                return
            cfg = load_cfg()
            cur = (cfg.get("devices", {}).get(k) or {}).get("name", "")
            new = simpledialog.askstring("重命名", "给这台手机起个名字：",
                                         initialvalue=cur, parent=win)
            if not new:
                return
            cfg.setdefault("devices", {}).setdefault(k, {})["name"] = new.strip()
            save_cfg(cfg)
            refresh()
            self._check_device()

        def delete():
            k = selected()
            if not k:
                messagebox.showinfo("提示", "先选一条档案")
                return
            if not messagebox.askyesno("删除", f"删除「{k}」的坐标档案？"):
                return
            cfg = load_cfg()
            (cfg.get("devices") or {}).pop(k, None)
            save_cfg(cfg)
            refresh()

        def apply_current():
            k = selected()
            if not k:
                messagebox.showinfo("提示", "先选一条档案")
                return
            serial, _ = self._ensure_serial()
            if not serial:
                messagebox.showwarning("没设备", "先连上手机")
                return
            cfg = load_cfg()
            src = (cfg.get("devices") or {}).get(k) or {}
            dst = cfg.setdefault("devices", {}).setdefault(serial, {})
            for key in ("capsule", "live_close"):
                if src.get(key):
                    dst[key] = src[key]
            dst.setdefault("name", src.get("name") or serial)
            for key in ("model", "brand", "size"):
                if src.get(key):
                    dst[key] = src[key]
            save_cfg(cfg)
            refresh()
            self._update_coord_label(serial)
            messagebox.showinfo("已应用", "坐标已复制到当前手机，重新点「开始」生效")

        btns = tk.Frame(win)
        btns.pack(pady=6)
        tk.Button(btns, text="✏️ 重命名", command=rename).pack(side="left", padx=4)
        tk.Button(btns, text="🗑 删除", command=delete).pack(side="left", padx=4)
        tk.Button(btns, text="📌 应用到当前手机", command=apply_current).pack(side="left", padx=4)
        tk.Button(btns, text="关闭", command=win.destroy).pack(side="left", padx=4)

    # ---------- 检查更新 ----------
    def check_update(self):
        self.btn_update.config(state="disabled")

        def work():
            latest = None
            info = ""
            try:
                req = urllib.request.Request(
                    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                    headers={"User-Agent": "qishui-auto-vip"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = json.load(r)
                latest = (data.get("tag_name") or "").lstrip("v") or None
                info = data.get("html_url") or ""
            except Exception as e:
                info = str(e)
            self.q.put(("__UPDATE__", latest, info))
        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, latest, info):
        self.btn_update.config(state="normal")
        if latest is None:
            messagebox.showwarning(
                "检查更新失败",
                "网络连不上 GitHub：\n" + str(info) +
                f"\n\n可以手动打开 https://github.com/{GITHUB_REPO}/releases")
            return

        def key(v):
            return tuple(int(x) for x in (re.findall(r"\d+", v) or ["0"])[:3])

        if key(latest) > key(VERSION):
            if messagebox.askyesno("发现新版本",
                                   f"当前 v{VERSION}，最新 v{latest}。\n\n打开下载页？"):
                import webbrowser
                webbrowser.open(info or f"https://github.com/{GITHUB_REPO}/releases")
        else:
            messagebox.showinfo("检查更新", f"已是最新版本（v{VERSION}）")

    # ---------- 清理后台 ----------
    def cleanup_background(self):
        """结束所有残留的 worker / qishui_adb / supervisor 进程并释放锁。

        界面被直接关掉/任务管理器杀掉时，子进程会变成孤儿继续持锁，
        之后点「开始」就会一直提示「已经有一个实例在运行」。
        """
        self.stop()
        # 打包版 worker 叫 qishui_worker.exe，命令行里没有 qishui_adb.py，
        # 必须按进程名单独匹配（之前只按命令行过滤，所以「没找到」却仍持锁）
        ps = (
            "Get-CimInstance Win32_Process | Where-Object { "
            "($_.Name -like 'qishui_worker*') "
            "-or (($_.Name -like 'python*' -or $_.Name -like 'pythonw*') "
            "-and ($_.CommandLine -like '*qishui_adb.py*' -or $_.CommandLine -like '*supervisor.py*')) "
            "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; "
            "Write-Output ('killed ' + $_.ProcessId) }"
        )
        gui_count = 0
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=25,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (r.stdout or "").strip()
            r2 = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_Process | Where-Object { $_.Name -like '*VIP.exe' } | Measure-Object).Count"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            gui_count = int((r2.stdout or "0").strip() or 0)
        except Exception as e:
            out = f"清理失败：{e}"
        try:
            os.remove(os.path.join(BASE, "run.lock"))
        except OSError:
            pass
        self.proc = None
        self.user_stopped = True
        self._reset_buttons()
        self._set_state("已清理后台", "#0a7d0a")
        self._log("—— 清理后台 ——", "ok")
        if out:
            for line in out.splitlines():
                self._log("  " + line, "muted")
        else:
            self._log("  没有找到残留进程", "muted")
        if gui_count > 1:
            self._log(f"⚠️ 检测到 {gui_count} 个界面窗口在开，请关掉多余的，否则还会抢锁", "warn")
        self._log("锁已释放，可以重新点「开始」", "ok")

    # ---------- 坐标校准 ----------
    def show_calibrate(self):
        """截当前手机屏幕，在图上点位置，保存成 config.json 的基准坐标。"""
        serial = getattr(self, "serial", None)
        if not serial:
            serial, _ = self._ensure_serial()
        if not serial:
            messagebox.showwarning("没设备", "先点「测试连接」确认手机连上了")
            return
        png = os.path.join(BASE, "_screen.png")
        brand = model = ""
        try:
            out = subprocess.run(
                [ADB, "-s", serial, "shell",
                 "getprop ro.product.brand; getprop ro.product.model"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            lines = [l.strip() for l in out.splitlines() if l.strip()]
            brand = lines[0] if len(lines) > 0 else ""
            model = lines[1] if len(lines) > 1 else ""
        except Exception:
            pass

        def take_shot():
            try:
                with open(png, "wb") as f:
                    subprocess.run(
                        [ADB, "-s", serial, "exec-out", "screencap", "-p"],
                        stdout=f, timeout=20,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
            except Exception as e:
                return None, str(e)
            try:
                im = tk.PhotoImage(file=png)
            except Exception as e:
                return None, str(e)
            if im.width() < 100 or im.height() < 100:
                return None, "手机截图是空的，确认手机亮屏"
            return im, None

        def fit(im):
            """按宽度 700 缩放，尽量大地显示；高度超出窗口时用滚动条。"""
            im_w, im_h = im.width(), im.height()
            f = max(1, round(im_w / 700))
            return (im.subsample(f) if f > 1 else im), f, im_w, im_h

        img, err = take_shot()
        if not img:
            messagebox.showerror("截图失败", err)
            return
        disp, factor, sw, sh = fit(img)
        cal = {}
        state = {"img": img, "factor": factor, "sw": sw, "sh": sh}

        disp_w, disp_h = sw // factor, sh // factor
        win_h = min(int(self.root.winfo_screenheight() * 0.88), disp_h + 180)
        view_h = max(300, win_h - 180)

        win = tk.Toplevel(self.root)
        win.title("坐标校准")
        win.geometry(f"{disp_w + 60}x{win_h}")
        win.img = img  # 防止被回收

        tk.Label(win, text="先选要校准的按钮，再在下面图片上点它的中心位置（可滚动）：",
                 font=("Microsoft YaHei UI", 9)).pack(pady=(8, 2))
        var = tk.StringVar(value="capsule")
        row = tk.Frame(win)
        row.pack()
        tk.Radiobutton(row, text="右上角「领取成功」胶囊", variable=var, value="capsule").pack(side="left")
        tk.Radiobutton(row, text="直播间右上角 ✕", variable=var, value="live_close").pack(side="left", padx=10)

        holder = tk.Frame(win)
        holder.pack(pady=4)
        canvas = tk.Canvas(holder, width=disp_w, height=min(disp_h, view_h),
                           highlightthickness=1, highlightbackground="#aaa")
        vsb = tk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.config(yscrollcommand=vsb.set, scrollregion=(0, 0, disp_w, disp_h))
        canvas.pack(side="left")
        vsb.pack(side="left", fill="y")
        canvas.create_image(0, 0, anchor="nw", image=disp)
        canvas.image = disp  # 必须保留引用，否则图像被回收、画布一片空白
        canvas.bind("<MouseWheel>",
                    lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        lbl_pos = tk.Label(win, text="还没点位置", fg="#555")
        lbl_pos.pack()
        try:
            with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                rec = ((json.load(f).get("devices") or {}).get(serial) or {})
        except Exception:
            rec = {}
        if rec:
            lbl_pos.config(text="本机已有校准记录（重新检测/点击会覆盖）", fg="#555")

        def on_click(ev):
            # 画布可滚动：必须用 canvasx/canvasy 把窗口坐标换算成画布坐标，
            # 否则滚动后点到的位置和红圈会错开
            cx, cy = canvas.canvasx(ev.x), canvas.canvasy(ev.y)
            f = state["factor"]
            ax, ay = cx * f, cy * f
            cal[var.get()] = (ax, ay)
            name = "胶囊" if var.get() == "capsule" else "直播间✕"
            lbl_pos.config(text=f"{name}：实际坐标 ({ax}, {ay})", fg="#0a7d0a")
            canvas.delete("mark")
            canvas.create_oval(cx - 7, cy - 7, cx + 7, cy + 7,
                               outline="red", width=2, tags="mark")

        canvas.bind("<Button-1>", on_click)

        def refresh():
            im, e = take_shot()
            if not im:
                lbl_pos.config(text="重新截图失败：" + (e or ""), fg="#a00000")
                return
            d2, f2, sw2, sh2 = fit(im)
            state.update(img=im, factor=f2, sw=sw2, sh=sh2)
            win.img = im
            dw2, dh2 = sw2 // f2, sh2 // f2
            canvas.config(width=dw2, height=min(dh2, view_h),
                          scrollregion=(0, 0, dw2, dh2))
            canvas.delete("all")
            canvas.create_image(0, 0, anchor="nw", image=d2)
            canvas.image = d2  # 同样要保留引用
            canvas.yview_moveto(0)
            cal.clear()
            lbl_pos.config(text="已重新截图，请重新点位置或自动检测", fg="#555")

        def test_tap():
            t = var.get()
            if t not in cal:
                messagebox.showinfo("提示", "先在图片上点一下位置")
                return
            x, y = cal[t]
            subprocess.run(
                [ADB, "-s", serial, "shell", "input", "tap", str(x), str(y)], timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            lbl_pos.config(text=f"已测试点击 ({x}, {y})，看手机上有没有点中", fg="#b06a00")

        def auto_detect():
            pt = auto_detect_capsule(png)
            if not pt:
                lbl_pos.config(
                    text="顶部没找到胶囊：当前画面可能不是广告页（被弹窗挡住）。"
                         "先点掉弹窗/等下一支广告，再点「重新截图」",
                    fg="#b06a00")
                return
            ax, ay = pt
            cal["capsule"] = (ax, ay)
            var.set("capsule")
            f = state["factor"]
            cx, cy = ax // f, ay // f
            canvas.delete("mark")
            canvas.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline="red", width=2, tags="mark")
            lbl_pos.config(text=f"自动检测：胶囊 ({ax}, {ay})，测试点击后可保存", fg="#0a7d0a")

        def save():
            if not cal:
                messagebox.showinfo("提示", "先在图上点位置，或点「🤖 自动检测胶囊」")
                return
            sw2, sh2 = state["sw"], state["sh"]
            # 合理性校验：胶囊和直播间✕都在屏幕顶部，点在中下部多半是点错了
            problems = []
            for k, (x, y) in cal.items():
                name = "胶囊" if k == "capsule" else "直播间✕"
                if y > sh2 * 0.20:
                    problems.append(f"{name} 位置在屏幕中部/下部")
                if k == "capsule" and x < sw2 * 0.45:
                    problems.append("胶囊应该靠屏幕右侧")
            if problems:
                messagebox.showwarning(
                    "坐标不对",
                    "\n".join(dict.fromkeys(problems)) +
                    "\n\n胶囊和直播间 ✕ 都在屏幕右上角，请重新点或点「🤖 自动检测胶囊」")
                return
            try:
                with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}
            devices = cfg.setdefault("devices", {})
            entry = devices.setdefault(serial, {})
            entry.setdefault("name", model or serial)
            entry["brand"] = brand
            entry["model"] = model
            entry["size"] = f"{sw2}x{sh2}"
            entry["last_seen"] = time.strftime("%Y-%m-%d %H:%M")
            for k, (x, y) in cal.items():
                entry[k] = [round(x * 1080 / sw2), round(y * 2400 / sh2)]
            # 同分辨率的机型也能复用
            devices.setdefault(f"{sw2}x{sh2}", {}).update(entry)
            with open(os.path.join(BASE, "config.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
            lbl_pos.config(text="已保存到本机记录，重新点「开始」生效", fg="#0a7d0a")
            self._log(f"坐标校准已保存（设备 {serial}，{sw2}x{sh2}），重新点开始生效", "ok")
            self._update_coord_label(serial)

        btns = tk.Frame(win)
        btns.pack(pady=6)
        tk.Button(btns, text="🔄 重新截图", command=refresh).pack(side="left", padx=4)
        tk.Button(btns, text="🤖 自动检测胶囊", command=auto_detect).pack(side="left", padx=4)
        tk.Button(btns, text="🧪 测试点击", command=test_tap).pack(side="left", padx=4)
        tk.Button(btns, text="💾 保存", command=save).pack(side="left", padx=4)
        tk.Button(btns, text="关闭", command=win.destroy).pack(side="left", padx=4)

        def on_close():
            try:
                os.remove(png)
            except OSError:
                pass
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", on_close)

    # ---------- 使用说明 ----------
    def show_help(self):
        win = tk.Toplevel(self.root)
        win.title("使用说明 / 重连步骤")
        win.geometry("640x640")
        txt = scrolledtext.ScrolledText(win, wrap="word",
                                        font=("Microsoft YaHei UI", 10))
        txt.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        txt.insert("end", HELP_TEXT)
        txt.config(state="disabled")
        tk.Button(win, text="关闭", width=10, command=win.destroy).pack(pady=8)

    # ---------- 定时 ----------
    def _toggle_sched(self):
        if self.var_sched_on.get():
            try:
                hh, mm = self.var_sched_time.get().strip().split(":")
                if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
                    raise ValueError
            except Exception:
                messagebox.showwarning("时间不对", "格式 HH:MM，比如 09:00")
                self.var_sched_on.set(False)
                return
            self.lbl_sched.config(
                text=f"已开启：每天 {int(hh):02d}:{int(mm):02d} 自动开始（界面要开着）", fg="#0a7d0a")
        else:
            self.lbl_sched.config(text="每天到点自动开始（界面要开着）", fg="#888")

    def _sched_tick(self):
        if self.var_sched_on.get():
            now = time.strftime("%H:%M")
            today = time.strftime("%Y-%m-%d")
            target = self.var_sched_time.get().strip()
            try:
                hh, mm = target.split(":")
                target = f"{int(hh):02d}:{int(mm):02d}"
            except Exception:
                target = ""
            if target and now == target and self._sched_last != today:
                self._sched_last = today
                if not (self.proc and self.proc.poll() is None):
                    self._log(f"定时到点（{target}），自动开始", "ok")
                    self.start()
        self.root.after(20000, self._sched_tick)

    # ---------- 统计 ----------
    def _load_today_stat(self):
        try:
            with open(os.path.join(BASE, "stats.json"), encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return 0, 0
        today = time.strftime("%Y-%m-%d")
        return data.get(today, {}).get("count", 0), len(data)

    # ---------- 连接测试 ----------
    def test_connection(self):
        self.btn_test.config(state="disabled")
        self._set_state("测试连接…", "#b06a00")

        def work():
            serial, err = self._ensure_serial()
            if not serial:
                self.q.put(("__TEST__", False, err or "没找到设备"))
                return
            shell_ok = False
            try:
                r = subprocess.run(
                    [ADB, "-s", serial, "shell", "echo", "ok"],
                    capture_output=True, text=True, timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                shell_ok = "ok" in r.stdout
            except Exception:
                pass
            fg = ""
            try:
                # 在手机端 grep，只传回一行，比拉整份 dumpsys 快得多
                w = subprocess.run(
                    [ADB, "-s", serial, "shell", "dumpsys window | grep mCurrentFocus"],
                    capture_output=True, text=True, timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout
                for line in w.splitlines():
                    if "mCurrentFocus" in line:
                        fg = line.strip()
                        break
            except Exception:
                pass
            self.q.put(("__TEST__", True, serial, shell_ok, fg))
        threading.Thread(target=work, daemon=True).start()

    def _on_test(self, item):
        self.btn_test.config(state="normal")
        if not item[1]:
            self._log("—— 连接测试 ——", "warn")
            self._log("❌ " + str(item[2]), "warn")
            self._set_state("连接失败", "#a00000")
            self.lbl_device.config(text="设备：❌ " + str(item[2]), fg="#a00000")
            return
        serial, shell_ok, fg = item[2], item[3], item[4]
        kind = "无线" if ":" in serial else "USB"
        self._log("—— 连接测试 ——", "ok")
        self._log(f"✅ 设备在线：{serial}（{kind}）", "ok")
        self._log("✅ shell 通信正常" if shell_ok else "⚠️ shell 没返回，adb 可能不稳",
                  "ok" if shell_ok else "warn")
        if "com.luna.music" in fg:
            self._log("✅ 手机前台是汽水音乐", "ok")
        elif fg:
            self._log(f"ℹ️ 手机前台不是汽水音乐：{fg}", "muted")
        else:
            self._log("ℹ️ 读不到前台应用", "muted")
        self.lbl_device.config(text=f"设备：✅ {serial}（{kind}）", fg="#0a7d0a")
        self._set_state("连接正常", "#0a7d0a")

    # ---------- 启停 ----------
    def start(self):
        if self.proc and self.proc.poll() is None:
            return
        try:
            max_ads = int(self.var_max.get().strip() or "999")
        except ValueError:
            messagebox.showwarning("次数不对", "次数上限要填数字，比如 999")
            return
        self.max_ads = max(1, max_ads)
        self.user_stopped = False
        self.reward_count = 0
        self.claim_count = 0
        n, days = self._load_today_stat()
        self.lbl_reward.config(text=f"今日已领：{n} 次（累计 {days} 天）")
        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self._set_state("检查设备…", "#b06a00")
        self._check_device()

        def precheck():
            serial, err = self._ensure_serial()
            if not serial:
                self.q.put("__NODEV__:" + (err or ""))
                return
            self.q.put("__GO__:" + serial)
        threading.Thread(target=precheck, daemon=True).start()

    def _start_child(self, serial):
        self.serial = serial
        self._update_coord_label(serial)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        if FROZEN:
            cmd = [SCRIPT, "--serial", serial, "--max-ads", str(self.max_ads)]
        else:
            cmd = [sys.executable, SCRIPT, "--serial", serial, "--max-ads", str(self.max_ads)]
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                cwd=BASE, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as e:
            self._set_state("启动失败", "#a00000")
            self._log(f"启动子进程失败：{e}", "warn")
            self._reset_buttons()
            return
        self._set_state("运行中", "#0a7d0a")
        self._log("—— 已启动 ——", "ok")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                self.q.put(line.rstrip("\r\n"))
        except Exception as e:
            self.q.put(f"[读取输出出错] {e}")
        proc.wait()
        self.q.put(("__EXIT__", proc.returncode))

    def stop(self):
        self.user_stopped = True
        p = self.proc
        self.proc = None
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        self._reset_buttons()
        self._set_state("已停止", "#a00000")
        self._log("—— 已停止 ——", "warn")

    def _reset_buttons(self):
        self.btn_start.config(state="normal")
        self.btn_stop.config(state="disabled")

    # ---------- 事件循环 ----------
    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple):
                    if item[0] == "__EXIT__":
                        self._on_exit(item[1])
                    elif item[0] == "__TEST__":
                        self._on_test(item)
                    elif item[0] == "__UPDATE__":
                        self._on_update(item[1], item[2])
                    continue
                if item.startswith("__GO__:"):
                    self._start_child(item.split(":", 1)[1])
                elif item.startswith("__NODEV__:"):
                    self._log("设备：" + item.split(":", 1)[1], "warn")
                    self._set_state("没有设备", "#a00000")
                    self._reset_buttons()
                else:
                    self._handle_line(item)
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _on_exit(self, code=None):
        if self.user_stopped:
            return  # 用户手动停的，状态已在 stop() 里设好
        self.proc = None
        if code == 0:
            # 正常结束：今日刷完/达到次数上限，不自动重开
            self._set_state("已刷完（正常结束）", "#0a7d0a")
            self._log("—— 今日刷完，已停止 ——", "ok")
            self._reset_buttons()
            return
        if code == 5:
            self._set_state("有另一个实例在跑", "#a00000")
            self._reset_buttons()
            return
        if self.auto_restart.get():
            self._set_state("子进程退出，5 秒后重开", "#b06a00")
            self._log(f"—— 子进程退出（code={code}），5 秒后自动重开 ——", "warn")
            self.root.after(5000, self._restart_if_needed)
        else:
            self._set_state(f"已退出（code={code}）", "#a00000")
            self._reset_buttons()

    def _restart_if_needed(self):
        if self.user_stopped or (self.proc and self.proc.poll() is None):
            return
        serial, _ = self._ensure_serial()
        if not serial:
            self._set_state("没有设备", "#a00000")
            self._reset_buttons()
            return
        self._start_child(serial)

    def _handle_line(self, line):
        tag = None
        if FAIL_RE.search(line):
            tag = "muted"
        if CLAIM_RE.search(line):
            tag = "ok"
            self.lbl_action.config(text="当前：领取奖励中")
        m = STAT_RE.search(line)
        if m:
            self.lbl_reward.config(text=f"今日已领：{m.group(1)} 次（累计 {m.group(2)} 天）")
            tag = "ok"
        m = ACTION_RE.search(line)
        if m:
            self.lbl_action.config(text="当前：" + m.group(1))
        elif LIVE_RE.search(line):
            self.lbl_action.config(text="当前：退出直播间")
            tag = "warn"
        elif CAPSULE_RE.search(line):
            self.lbl_action.config(text="当前：点击领取胶囊")
        elif "空闲中" in line:
            self.lbl_action.config(text="当前：等待广告/空闲")
        elif DONE_RE.search(line):
            tag = "ok"
            self.lbl_action.config(text="当前：今日已刷完")
        if LOCK_RE.search(line):
            tag = "warn"
            self._log(line, tag)
            self._log("有另一个实例在跑：先双击 stop_ads.bat 或关掉旧窗口再点开始。", "warn")
            self._set_state("已被其他实例占用", "#a00000")
            self._reset_buttons()
            return
        self._log(line, tag)

    # ---------- 关闭 ----------
    def on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno("退出", "脚本还在运行，停止并退出？"):
                return
        self.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
