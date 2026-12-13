# -*- coding: utf-8 -*-
"""看护程序：保证 qishui_adb.py 一直活着，断了自动拉起，卡住自动重启。

判断规则：
- 子进程退出        -> 立刻重启
- 3 分钟没有新输出  -> 判定卡死，杀掉重启
"""
import os
import subprocess
import sys
import time
from datetime import datetime

def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _find_adb():
    for c in (os.environ.get("ADB"),
              os.path.join(_app_dir(), "adb.exe"),
              r"C:\Users\luo\Downloads\scrcpy-v5.0.1\scrcpy-win64-v5.0.1\adb.exe"):
        if c and os.path.exists(c):
            return c
    return "adb"


BASE = _app_dir()
SCRIPT = os.path.join(BASE, "qishui_adb.py")
RUNLOG = os.path.join(BASE, "run_live.txt")
SUPLOG = os.path.join(BASE, "supervisor.log")
ADB = _find_adb()
STALL_SEC = 180


def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(SUPLOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_adb(*args, timeout=15):
    return subprocess.run([ADB] + list(args), capture_output=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                          ).stdout.decode("utf-8", "replace")


def online_serial():
    try:
        for line in run_adb("devices").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                return parts[0]
    except Exception:
        pass
    return None


def pick_serial():
    serial = online_serial()
    if serial:
        return serial

    # 无线调试端口每次开关/重启都会变（常见是 40000+），不能写死 5555，
    # 靠 mDNS 找手机当前广播的 _adb-tls-connect 端口，再 connect。
    try:
        for line in run_adb("mdns", "services").splitlines():
            if "_adb-tls-connect._tcp" in line and ":" in line:
                addr = line.split()[-1]
                msg = run_adb("connect", addr, timeout=10).strip()
                log(f"无线调试自动连接 {addr}：{msg}")
                serial = online_serial()
                if serial:
                    return serial
    except Exception as e:
        log(f"mDNS 发现失败：{e}")
    return None


def main():
    proc = None
    while True:
        if proc is None or proc.poll() is not None:
            serial = pick_serial()
            if not serial:
                log("没有可用设备（没插线/没开 USB 调试），60 秒后再试")
                time.sleep(60)
                continue
            f = open(RUNLOG, "a", encoding="utf-8")
            proc = subprocess.Popen(
                [sys.executable, SCRIPT, "--serial", serial, "--max-ads", "999"],
                stdout=f, stderr=subprocess.STDOUT, cwd=BASE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            log(f"启动子进程 PID={proc.pid} serial={serial}")
            time.sleep(15)

        # 设备掉线：子进程还在空转输出失败日志，超时机制救不了，必须单独查
        if pick_serial() is None:
            log("检测不到手机（adb devices 为空），杀掉子进程等待重连")
            try:
                proc.kill()
            except Exception:
                pass
            proc = None
            time.sleep(30)
            continue

        # 输出文件 3 分钟没更新 -> 卡死
        try:
            age = time.time() - os.path.getmtime(RUNLOG)
        except OSError:
            age = 0
        if age > STALL_SEC:
            log(f"{int(age)} 秒无输出，判定卡死，重启子进程")
            try:
                proc.kill()
            except Exception:
                pass
            proc = None
            time.sleep(3)
            continue

        time.sleep(20)


if __name__ == "__main__":
    main()
