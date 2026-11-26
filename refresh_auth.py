# -*- coding: utf-8 -*-
"""
刷新登录态：从正在运行的豆包工作客户端（CDP 9223）导出 Cookie 到 cookies.json

前提：客户端以调试端口启动，例如
  DoubaoWork.exe --remote-debugging-port=9223 --remote-allow-origins=*
若 9223 未开启，本脚本会尝试自动以该模式重启客户端（会关闭现有窗口）。
"""
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

import websocket

BASE = pathlib.Path(__file__).parent
CDP = "http://127.0.0.1:9223"
# 客户端路径可用环境变量 DOUBAOWORK_EXE 覆盖，默认取 %LOCALAPPDATA% 下的安装位置
EXE = os.environ.get(
    "DOUBAOWORK_EXE",
    str(pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "DoubaoWork" / "Application" / "app" / "DoubaoWork.exe"),
)


def cdp_ready():
    try:
        with urllib.request.urlopen(CDP + "/json/version", timeout=3) as r:
            return json.load(r)["webSocketDebuggerUrl"]
    except Exception:
        return None


def ensure_cdp():
    ws = cdp_ready()
    if ws:
        return ws
    print("CDP 9223 未开启，正在重启豆包工作客户端...")
    subprocess.run(["powershell", "-Command", "Stop-Process -Name DoubaoWork -Force -ErrorAction SilentlyContinue"],
                   capture_output=True)
    time.sleep(2)
    subprocess.Popen([EXE, "--remote-debugging-port=9223", "--remote-allow-origins=*"])
    for _ in range(30):
        time.sleep(1)
        ws = cdp_ready()
        if ws:
            print("客户端已重启，请确认已登录豆包工作")
            return ws
    print("等待 CDP 超时，请手动启动客户端后重试")
    sys.exit(1)


def main():
    ws_url = ensure_cdp()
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
        print("未找到 sessionid，可能尚未登录，请先在客户端登录")
        sys.exit(1)
    (BASE / "cookies.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(sel)} 条 Cookie 到 cookies.json")
    print("若服务正在运行，可调用 POST /admin/reload 热加载")


if __name__ == "__main__":
    main()
