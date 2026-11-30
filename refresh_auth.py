# -*- coding: utf-8 -*-
"""
刷新登录态：从正在运行的豆包 / 豆包工作客户端（CDP）导出 Cookie 到 cookies.json

用法：
  python refresh_auth.py    # 无参数：自动沿用 config.json 里记录的客户端（没有 config 才检测/询问）
  想换客户端请用 python setup_auth.py [doubao|doubaowork]（设备参数要一起换）

前提：客户端以调试端口启动（豆包工作默认 9223，豆包默认 9224），例如
  DoubaoWork.exe --remote-debugging-port=9223 --remote-allow-origins=*
若调试端口未开启，本脚本会尝试自动以该模式重启所选客户端（会关闭它的现有窗口）。

本模块同时提供客户端「检测 / 选择 / CDP 就绪」逻辑，供 setup_auth.py 复用。
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

import websocket

from clients import DEFAULT_CLIENT, PROFILES

BASE = pathlib.Path(__file__).parent


def detect():
    """一次进程查询得到各客户端状态：exe 路径 / 是否已安装 / 是否运行中 / 当前 CDP 端口（未开为 None）"""
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
          "Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'Doubao.exe','DoubaoWork.exe' } | "
          "ForEach-Object { $_.Name + '|' + $_.ExecutablePath + '|' + $_.CommandLine }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                         encoding="utf-8", errors="ignore").stdout
    procs = [line.split("|", 2) for line in out.splitlines() if line.count("|") >= 2]
    state = {}
    for key, p in PROFILES.items():
        mine = [x for x in procs if x[0].lower() == p["proc"].lower() + ".exe"]
        default_exe = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / p["dir"] / "Application" / "app" / (p["proc"] + ".exe")
        # 路径优先级：环境变量显式指定 > 运行中进程的实际路径 > 默认安装位置
        exe = os.environ.get(p["env_exe"]) or next((x[1] for x in mine if x[1]), "") or str(default_exe)
        port = None
        for x in mine:
            m = re.search(r"--remote-debugging-port=(\d+)", x[2])
            if m:
                port = int(m.group(1))
                break
        state[key] = {"exe": exe, "running": bool(mine), "port": port,
                      "installed": bool(mine) or pathlib.Path(exe).exists()}
    return state


def pick_client(want, state):
    """选定客户端：已指定（want 不为空）就用它；否则自动检测——只装了一个直接用，两个都装了只问一行"""
    if want:
        if not state[want]["installed"]:
            p = PROFILES[want]
            sys.exit(f"未检测到{p['label']}（{state[want]['exe']}），非默认安装位置请设置环境变量 {p['env_exe']}")
        return want
    ok = [k for k in PROFILES if state[k]["installed"]]
    if not ok:
        sys.exit("未检测到豆包 / 豆包工作客户端，请先安装并登录")
    if len(ok) == 1:
        return ok[0]
    running = [k for k in ok if state[k]["running"]]
    default = running[0] if len(running) == 1 else DEFAULT_CLIENT  # 只有一个在运行就默认选它
    keys = list(PROFILES)
    if not sys.stdin.isatty():  # 非交互环境（计划任务等）直接取默认
        return default
    opts = "  ".join(f"{i} {PROFILES[k]['label']}{'(运行中)' if state[k]['running'] else ''}" for i, k in enumerate(keys, 1))
    try:
        ans = input(f"提取哪个客户端？{opts}  [回车={keys.index(default) + 1}]：").strip()
    except EOFError:  # 输入流被关闭时按默认处理
        ans = ""
    return keys[int(ans) - 1] if ans.isdigit() and 1 <= int(ans) <= len(keys) else default


def cdp_ready(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            return json.load(r)["webSocketDebuggerUrl"]
    except Exception:
        return None


def ensure_cdp(key, st):
    """确保所选客户端已开 CDP，返回 (端口, 浏览器 ws 地址)；未开启则只关闭该客户端并带调试参数重启"""
    p = PROFILES[key]
    if st["port"]:  # 端口取自该客户端自己的启动参数，不会误连到别的程序
        ws = cdp_ready(st["port"])
        if ws:
            return st["port"], ws
    port = st["port"] or p["port"]
    print(f"{p['label']}的 CDP {port} 未开启，正在重启该客户端...")
    subprocess.run(["powershell", "-Command", f"Stop-Process -Name {p['proc']} -Force -ErrorAction SilentlyContinue"],
                   capture_output=True)
    time.sleep(2)
    subprocess.Popen([st["exe"], f"--remote-debugging-port={port}", "--remote-allow-origins=*"])
    for _ in range(30):
        time.sleep(1)
        ws = cdp_ready(port)
        if ws:
            print(f"客户端已重启，请确认已登录{p['label']}")
            return port, ws
    print("等待 CDP 超时，请手动启动客户端后重试")
    sys.exit(1)


def main():
    # 有 config.json 就沿用其记录的客户端（Cookie 必须和设备参数同源），没有才检测/询问
    cfg_file = BASE / "config.json"
    cfg_client = json.loads(cfg_file.read_text(encoding="utf-8")).get("client", DEFAULT_CLIENT) if cfg_file.exists() else None
    state = detect()
    key = pick_client(cfg_client, state)
    print(f"客户端：{PROFILES[key]['label']}")
    _, ws_url = ensure_cdp(key, state[key])
    ws = websocket.create_connection(ws_url, timeout=10)
    ws.send(json.dumps({"id": 1, "method": "Storage.getCookies", "params": {}}))
    cookies = None
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == 1:
            cookies = msg["result"]["cookies"]
            break
    ws.close()
    sel = [c for c in cookies if "doubao.com" in c["domain"] or "bytedance" in c["domain"]]
    if not any(c["name"] == "sessionid" for c in sel):
        print(f"未找到 sessionid，可能尚未登录，请先在{PROFILES[key]['label']}客户端登录")
        sys.exit(1)
    (BASE / "cookies.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(sel)} 条 Cookie 到 cookies.json（来自{PROFILES[key]['label']}）")
    print("若服务正在运行，可调用 POST /admin/reload 热加载")


if __name__ == "__main__":
    main()
