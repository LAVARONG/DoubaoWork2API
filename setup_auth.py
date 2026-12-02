# -*- coding: utf-8 -*-
"""
一键获取登录态与设备参数，生成 cookies.json + config.json

用法：
  python setup_auth.py              # 自动检测：只装了一个直接用；两个都装了只问一行（回车=默认）
  python setup_auth.py doubao       # 直接提取「豆包」
  python setup_auth.py doubaowork   # 直接提取「豆包工作」
  python setup_auth.py --test       # 写完后再发一条测试消息验证（可与上面组合）
  python setup_auth.py doubaowork --out accounts/doubaowork   # 新增备用凭据：写到子目录，不动主凭据

原理（豆包与豆包工作完全一致，差异见 clients.py）：
  1. 通过 CDP 从所选客户端导出全部 doubao.com Cookie
  2. 从聊天页已加载的网络请求 URL 中提取 device_id / web_id / tea_uuid / fp 等参数
     （兜底：解析客户端 saman_frontend 日志；豆包 2.38.20 起也有）
客户端未开调试端口时会自动带 --remote-debugging-port 重启该客户端
（豆包工作默认 9223，豆包默认 9224，互不冲突）。
"""
import argparse
import json
import os
import pathlib
import re
import shutil
import sys
import time

import websocket

BASE = pathlib.Path(__file__).parent
sys.path.insert(0, str(BASE))
from clients import DEFAULT_CLIENT, PROFILES
# 复用客户端检测、CDP 就绪与页面参数提取逻辑
from refresh_auth import VERSION_KEYS, collect_urls_from_pages, detect, ensure_cdp, pick_client, read_sec_ch_ua, vote_params


def mask(v):
    v = str(v or "")
    return (v[:4] + "****" + v[-4:]) if len(v) > 10 else v


def get_cookies(browser_ws):
    ws = websocket.create_connection(browser_ws, timeout=10)
    ws.send(json.dumps({"id": 1, "method": "Storage.getCookies", "params": {}}))
    cookies = None
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == 1:
            cookies = msg["result"]["cookies"]
            break
    ws.close()
    return [c for c in cookies if "doubao.com" in c["domain"] or "bytedance" in c["domain"]]


def collect_urls_from_logs(dirname):
    """兜底：解析客户端前端日志中的 URL（日志里的版本参数可能跨多次升级，vote_params 取最近一次）"""
    log_dir = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / dirname / "User Data" / "sdk_storage" / "log"
    urls = []
    logs = sorted(log_dir.glob("saman_frontend_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    if logs:
        txt = logs[0].read_text(encoding="utf-8", errors="ignore")
        urls = re.findall(r"https://www\.doubao\.com/[^\s\"'\)\]]+", txt)
    return urls


def main():
    ap = argparse.ArgumentParser(description="一键获取登录态与设备参数，生成 cookies.json + config.json")
    ap.add_argument("client", nargs="?", choices=list(PROFILES),
                    help="要提取的客户端；不填则自动检测，两个都装了会问一行")
    ap.add_argument("--test", action="store_true", help="写完后再发一条测试消息验证")
    ap.add_argument("--out", default="", metavar="目录",
                    help="凭据输出目录（相对项目目录），如 accounts/doubaowork；不填则写到项目根目录（主凭据）")
    args = ap.parse_args()
    do_test = args.test
    folder = args.out.replace("\\", "/").strip("/")
    folder = folder + "/" if folder else ""  # DoubaoClient 用的相对目录写法（空 = 主凭据）
    out = BASE / folder
    out.mkdir(parents=True, exist_ok=True)

    state = detect()
    key = pick_client(args.client, state)
    p = PROFILES[key]
    print(f"客户端：{p['label']}")
    port, browser_ws = ensure_cdp(key, state[key])

    cookies = get_cookies(browser_ws)
    if not any(c["name"] == "sessionid" for c in cookies):
        print(f"未找到 sessionid：请先在{p['label']}客户端登录后重试")
        sys.exit(1)

    params = {}
    for attempt in range(12):
        params = vote_params(collect_urls_from_pages(port, p["scheme"]), p["aid"])
        if params.get("device_id") and params.get("web_id"):
            break
        print("等待客户端加载请求参数...（请确保已打开聊天页）")
        time.sleep(5)
    if not params.get("device_id"):
        print("页面未取到参数，改从客户端日志提取...")
        params = vote_params(collect_urls_from_logs(p["dir"]), p["aid"])
    if not params.get("device_id") or not params.get("web_id"):
        print("仍未获取到 device_id / web_id：请在客户端打开任意对话后重试")
        sys.exit(1)

    # 参数都拿到后才落盘，避免失败时留下「新客户端 Cookie + 旧客户端设备参数」的错配状态
    old = {}
    if (out / "config.json").exists():
        old = json.loads((out / "config.json").read_text(encoding="utf-8"))
    old_client = old.get("client", DEFAULT_CLIENT)
    if old and old_client != key:  # 换了客户端：先备份原凭据，避免误覆盖
        for name in ("cookies", "config"):
            if (out / f"{name}.json").exists():
                shutil.copy2(out / f"{name}.json", out / f"{name}_backup.json")
        print(f"原凭据属于{PROFILES[old_client]['label']}，已备份为 {folder}cookies_backup.json / {folder}config_backup.json")
    (out / "cookies.json").write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{folder}cookies.json 已生成（{len(cookies)} 条）")

    config = {
        "client": key,
        "device_id": params["device_id"],
        "web_id": params["web_id"],
        "tea_uuid": params.get("tea_uuid") or params["device_id"],
        "fp": params.get("fp") or f"verify_{params['device_id']}",
        "aid": params.get("aid") or p["aid"],
        "bot_id": old.get("bot_id", "7338286299411103781"),
        "pc_version": params.get("pc_version") or old.get("pc_version", "2.38.7"),
        "default_model": old.get("default_model", "deepseek-v4.1-flash"),
        "proxy": old.get("proxy", ""),
        "timeout": old.get("timeout", 300),
    }
    # 版本类参数随客户端热更新：取不到就沿用旧值（都没有时由 doubao_client 的默认值兜底）
    for k in VERSION_KEYS:
        if k not in config and (params.get(k) or old.get(k)):
            config[k] = params.get(k) or old[k]
    sec_ch_ua = read_sec_ch_ua(port, p["scheme"]) or old.get("sec_ch_ua")  # 请求头 sec-ch-ua 要和客户端当前 Chromium 一致
    if sec_ch_ua:
        config["sec_ch_ua"] = sec_ch_ua
    (out / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{folder}config.json 已生成：")
    for k, v in config.items():
        print(f"  {k} = {mask(v) if k in ('device_id','web_id','tea_uuid','fp') else v}")

    if do_test:
        print("\n发送测试消息验证...")
        import asyncio
        from doubao_client import DoubaoClient
        c = DoubaoClient(folder, folder.rstrip("/").split("/")[-1] or "main")
        content, _, conv = asyncio.run(c.chat("只回复：OK", c.resolve_model(config["default_model"])))
        print("测试回复:", content, "| 会话:", conv)
    elif folder:
        print(f"\n完成。把 {folder.rstrip('/')} 的名字加进 settings.json 的 fallbacks，再调用 POST /admin/reload")
    else:
        print("\n完成。可运行 python app.py 启动服务（或对已运行服务调用 POST /admin/reload）")


if __name__ == "__main__":
    main()
