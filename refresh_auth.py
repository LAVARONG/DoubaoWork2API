# -*- coding: utf-8 -*-
"""
刷新登录态：从正在运行的豆包 / 豆包工作客户端（CDP）导出 Cookie 到 cookies.json

用法：
  python refresh_auth.py    # 自动沿用 config.json 里记录的客户端（没有 config 才检测/询问）
  python refresh_auth.py --out accounts/doubaowork   # 刷新备用凭据（该目录里的 config.json 记录了它的客户端）
  想换客户端请用 python setup_auth.py [doubao|doubaowork]（设备参数要一起换）

前提：客户端以调试端口启动（豆包工作默认 9223，豆包默认 9224），例如
  DoubaoWork.exe --remote-debugging-port=9223 --remote-allow-origins=*
若调试端口未开启，本脚本会尝试自动以该模式重启所选客户端（会关闭它的现有窗口）。

本模块同时提供客户端「检测 / 选择 / CDP 就绪 / 页面参数提取」逻辑，供 setup_auth.py 复用。
导出 Cookie 后会顺手把客户端当前的版本类参数（pc_version / runtime_version 等）同步进 config.json。
"""
import argparse
import collections
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import websocket

from clients import DEFAULT_CLIENT, PROFILES

BASE = pathlib.Path(__file__).parent
WANTED_KEYS = ["device_id", "web_id", "tea_uuid", "fp", "aid"]
# 随客户端升级 / 前端热更新而变化的版本类参数，取最近一次出现的值（不是众数）
VERSION_KEYS = ["pc_version", "runtime_version", "version_code", "chromium_version"]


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


def eval_on_target(ws_url, expr):
    ws = websocket.create_connection(ws_url, timeout=10)
    ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                        "params": {"expression": expr, "returnByValue": True}}))
    val = None
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == 1:
            val = ((msg.get("result") or {}).get("result") or {}).get("value")
            break
    ws.close()
    return val


def ranked_targets(port, scheme):
    """可调试的页面目标：聊天页优先，其次 doubao 网页"""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as r:
        targets = json.load(r)

    def rank(t):
        u = t.get("url", "")
        return 0 if scheme in u else (1 if "doubao.com" in u else 2)
    return [t for t in sorted(targets, key=rank) if t.get("webSocketDebuggerUrl")]


def read_sec_ch_ua(port, scheme):
    """客户端当前的 sec-ch-ua 品牌串（品牌名 / 版本 / 顺序随 Chromium 大版本变，不能自己推算）；取不到返回空串"""
    expr = ("navigator.userAgentData ? navigator.userAgentData.brands"
            ".map(b => '\"' + b.brand + '\";v=\"' + b.version + '\"').join(', ') : ''")
    for t in ranked_targets(port, scheme):
        try:
            val = eval_on_target(t["webSocketDebuggerUrl"], expr)
            if val:
                return val
        except Exception:
            continue
    return ""


def collect_urls_from_pages(port, scheme):
    """从各页面已加载的资源 URL 中收集候选"""
    urls = []
    for t in ranked_targets(port, scheme):
        try:
            raw = eval_on_target(t["webSocketDebuggerUrl"],
                                 "JSON.stringify(performance.getEntriesByType('resource').map(r=>r.name))")
            if raw:
                urls.extend(json.loads(raw))
        except Exception:
            continue
    return urls


def vote_params(urls, aid):
    """设备类参数取出现次数最多的非空值；版本类（VERSION_KEYS）取最近一次出现的值。
    只看本客户端 aid 且带 device_id 的请求，排除扩展等其它 aid；/passport 接口族自带一套参数语义
    （实测 version_code 是 pc 版本号而不是 20800），会污染版本类取值，整体跳过"""
    votes = {k: collections.Counter() for k in WANTED_KEYS}
    latest = {}
    for u in urls:
        pu = urllib.parse.urlparse(u)
        if pu.path.startswith("/passport"):
            continue
        q = dict(urllib.parse.parse_qsl(pu.query))
        if not q.get("device_id"):
            continue
        if q.get("aid") not in (None, "", aid):
            continue
        for k in WANTED_KEYS:
            if q.get(k):
                votes[k][q[k]] += 1
        for k in VERSION_KEYS:
            if q.get(k):
                latest[k] = q[k]
    return {**{k: c.most_common(1)[0][0] for k, c in votes.items() if c}, **latest}


def sync_versions(cfg_file, port, key):
    """把客户端当前的版本类参数同步进 config.json：官方客户端会自动升级，写死的旧版本是最明显的「非官方」特征。
    失败只提示，不影响 Cookie 刷新"""
    try:
        p = PROFILES[key]
        found = {k: v for k, v in vote_params(collect_urls_from_pages(port, p["scheme"]), p["aid"]).items() if k in VERSION_KEYS}
        ua = read_sec_ch_ua(port, p["scheme"])
        if ua:
            found["sec_ch_ua"] = ua
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        changed = {k: v for k, v in found.items() if cfg.get(k) != v}
        if changed:
            cfg.update(changed)
            cfg_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print("版本参数:", ", ".join(f"{k}={v}" for k, v in found.items()) or "未取到（请确认客户端停在聊天页）",
              f"（已更新 {list(changed)}）" if changed else "（与 config.json 一致）")
        if changed:
            print(f"提示：{cfg_file.relative_to(BASE).as_posix()} 要和 cookies.json 一起拷到服务器，再调用 POST /admin/reload")
    except Exception as e:
        print(f"版本参数同步失败（不影响 Cookie）: {e}")


def main():
    ap = argparse.ArgumentParser(description="刷新登录态：导出 Cookie 到 cookies.json，并同步版本类参数到 config.json")
    ap.add_argument("--out", default="", metavar="目录",
                    help="凭据目录（相对项目目录），如 accounts/doubaowork；不填则为项目根目录（主凭据）")
    out = BASE / ap.parse_args().out
    if not out.is_dir():
        sys.exit(f"目录不存在：{out}（新增备用凭据请用 python setup_auth.py <客户端> --out <目录>）")
    # 有 config.json 就沿用其记录的客户端（Cookie 必须和设备参数同源），没有才检测/询问
    cfg_file = out / "config.json"
    cfg_client = json.loads(cfg_file.read_text(encoding="utf-8")).get("client", DEFAULT_CLIENT) if cfg_file.exists() else None
    state = detect()
    key = pick_client(cfg_client, state)
    print(f"客户端：{PROFILES[key]['label']}")
    port, ws_url = ensure_cdp(key, state[key])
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
    (out / "cookies.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(sel)} 条 Cookie 到 {(out / 'cookies.json').relative_to(BASE).as_posix()}（来自{PROFILES[key]['label']}）")
    if cfg_file.exists():
        sync_versions(cfg_file, port, key)
    print("若服务正在运行，可调用 POST /admin/reload 热加载")


if __name__ == "__main__":
    main()
