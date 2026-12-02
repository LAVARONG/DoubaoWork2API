# -*- coding: utf-8 -*-
"""
离线测试：本地假上游 + 假 Gotify，验证 限流 → 429 / 自动换号 / 冷却 / 续聊归属 / reload / 通知，
并检查请求确实走了 curl_cffi 构造的浏览器请求（头、查询参数）。不需要登录凭据，不访问外网。

用法：python test_failover.py
"""
import asyncio
import json
import os
import pathlib
import shutil
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import doubao_client as d

SRC = pathlib.Path(__file__).parent
MODE = {"main": "ok", "b": "ok"}  # 各凭据的假上游行为：ok / limited / http500 / stall（凭据靠 Cookie 里 sessionid 的值区分）
chat_hits, gotify_hits = [], []   # 假上游收到的聊天请求 / 假 Gotify 收到的通知
release = threading.Event()       # stall 模式下卡住连接，测试结束时放行


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/message":
            gotify_hits.append((json.loads(body)["title"], json.loads(body)["priority"], self.headers.get("X-Gotify-Key")))
            self.send_response(200)
            self.end_headers()
            return
        cred = self.headers.get("Cookie", "").split("sessionid=")[-1].split(";")[0]
        chat_hits.append({"cred": cred, "path": self.path, "headers": [k.lower() for k in self.headers.keys()]})
        mode = MODE[cred]
        if mode == "http500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"boom")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if mode == "limited":
            self.wfile.write(sse("STREAM_ERROR", {"error_code": 710022004, "error_msg": "rate limited"}))
        elif mode == "stall":  # 发一段正文后卡住，不再有数据
            self.wfile.write(sse("CHUNK_DELTA", {"text": "hello main"}))
            self.wfile.flush()
            release.wait(30)
        else:
            for ev, data in (("SSE_ACK", {"ack_client_meta": {"conversation_id": f"conv-{cred}"}}),
                             ("CHUNK_DELTA", {"text": f"hello {cred}"}), ("SSE_REPLY_END", {"end_type": 3})):
                self.wfile.write(sse(ev, data))


def make_workdir(port):
    """在临时目录里搭一套：主凭据 main、备用凭据 b、settings.json（指向假 Gotify）"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="doubao2api_test_"))
    shutil.copy(SRC / "models.json", tmp / "models.json")
    cfg = json.loads((SRC / "config.example.json").read_text(encoding="utf-8"))
    for folder, name in (("", "main"), ("accounts/b/", "b")):
        (tmp / folder).mkdir(parents=True, exist_ok=True)
        (tmp / folder / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (tmp / folder / "cookies.json").write_text(json.dumps(
            [{"name": "sessionid", "value": name, "domain": ".doubao.com", "path": "/"}]), encoding="utf-8")
    (tmp / "settings.json").write_text(json.dumps({
        "fallbacks": ["b"], "cooldown": 60,
        "notify": {"interval": 1800, "gotify": {"url": f"http://127.0.0.1:{port}/message", "token": "T"}}}), encoding="utf-8")
    return tmp


async def run(client, conv=""):
    model = client.resolve_model("deepseek-v4.1-flash")
    evs = [e async for e in client.stream_chat("hi", model, 5, conv)]
    await asyncio.gather(*d._bg_tasks, return_exceptions=True)  # 通知是后台任务，等它们发完再检查
    text = "".join(e["text"] for e in evs if e["type"] == "delta")
    err = next((e for e in evs if e["type"] == "error"), None)
    return text, err


async def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    d.BASE = make_workdir(port)
    d.API_URL = f"http://127.0.0.1:{port}/chat/completion"
    c = d.FailoverClient()
    n = 0

    def check(cond, msg):
        nonlocal n
        assert cond, "失败：" + msg
        n += 1
        print("  ✓", msg)

    print("1. 正常：主凭据直接回答")
    text, err = await run(c)
    check(text == "hello main" and err is None, "主凭据正常回答，没有错误")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(chat_hits[0]["path"]).query)
    check("msToken" not in q and "a_bogus" not in q and q.get("tz_name") == ["Asia/Shanghai"], "查询参数：不带 msToken / a_bogus，带 tz_name")
    names = chat_hits[0]["headers"]
    # 这里是明文 HTTP/1.1，libcurl 不发 h2 才有的 priority；线上（https / h2）的头顺序与指纹见 docs/2612/02请求保真度研究.md 的复测方法
    check(all(h in names for h in ("sec-ch-ua", "sec-fetch-site", "x-flow-trace", "accept-language", "user-agent")), "请求头带浏览器头集合")
    check(not gotify_hits, "正常时不通知")

    print("2. 主凭据被限流：自动换备用凭据 + 通知")
    MODE["main"] = "limited"
    text, err = await run(c)
    check(text == "hello b" and err is None, "改用备用凭据回答")
    check(c.cooldown_until > time.monotonic(), "主凭据进入冷却")
    check(len(gotify_hits) == 1 and gotify_hits[0][1:] == (5, "T"), "发了一条优先级 5 的换号通知（带 X-Gotify-Key）")

    print("3. 冷却中：不再访问被限流的凭据")
    before = sum(h["cred"] == "main" for h in chat_hits)
    text, err = await run(c)
    check(text == "hello b" and sum(h["cred"] == "main" for h in chat_hits) == before, "冷却中的主凭据没有被访问")
    check(len(gotify_hits) == 1, "冷却期间不重复通知")

    print("4. 续聊：只能用创建会话的凭据，不换号")
    MODE["main"] = "ok"
    c2 = d.FailoverClient()
    text, _ = await run(c2)  # main 创建会话 conv-main
    check(text == "hello main" and c2._owner.get("conv-main") == "main", "会话归属记在创建它的凭据上")
    c2._limited(c2)  # 手动让 main 进入冷却
    hits_before = len(chat_hits)
    text, err = await run(c2, "conv-main")
    check(err and err["status"] == 429 and len(chat_hits) == hits_before, "归属凭据冷却中：直接 429，不访问上游，不换号")

    print("5. reload 清冷却")
    c2.reload()
    check(c2.cooldown_until == 0.0, "reload 后冷却清零")
    text, err = await run(c2)
    check(text == "hello main", "reload 后主凭据恢复使用")

    print("6. 所有凭据都被限流：429 + 高优先级通知")
    MODE["main"] = MODE["b"] = "limited"
    c3 = d.FailoverClient()
    gotify_hits.clear()
    text, err = await run(c3)
    check(err and err["status"] == 429 and text == "", "返回 429 且没有正文")
    got = [g[:2] for g in gotify_hits]
    check([g[1] for g in got] == [8], f"只发了一条优先级 8 的「全部凭据被限流」通知（实际 {got}）")

    print("7. 非限流错误（HTTP 500）：原样报错，不换号")
    MODE["main"], MODE["b"] = "http500", "ok"
    c4 = d.FailoverClient()
    b_before = sum(h["cred"] == "b" for h in chat_hits)
    text, err = await run(c4)
    check(err and err["status"] == 500 and sum(h["cred"] == "b" for h in chat_hits) == b_before, "上游 500 直接返回错误，没有切到备用凭据")

    print("8. HTTP 层（app.py）：正常 200 / 上游错误 502 / 限流 429，流式与非流式")
    from fastapi.testclient import TestClient
    os.environ.pop("DOUBAO2API_KEY", None)
    import app as web  # 模块级的 client 在导入时按当前 d.BASE（临时目录）构造
    http = TestClient(web.app)
    req = {"model": "deepseek-v4.1-flash", "messages": [{"role": "user", "content": "hi"}]}

    def post(stream):
        if not stream:
            return http.post("/v1/chat/completions", json=req).status_code, ""
        with http.stream("POST", "/v1/chat/completions", json={**req, "stream": True}) as s:
            return s.status_code, "".join(s.iter_text())

    MODE["main"], MODE["b"] = "ok", "ok"
    r = http.post("/v1/chat/completions", json=req)
    check(r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "hello main", "非流式正常 → 200 + 正文")
    code, body = post(True)
    check(code == 200 and "hello main" in body and "[DONE]" in body, "流式正常 → 200，以 [DONE] 结束")
    MODE["main"] = "http500"
    check(post(False)[0] == 502 and post(True)[0] == 502, "上游 500 → 502（流式 / 非流式）")
    MODE["main"] = MODE["b"] = "limited"
    check(post(False)[0] == 429 and post(True)[0] == 429, "全部限流 → 429（流式 / 非流式）")

    print("9. 没有 settings.json：只用主凭据、不通知")
    (d.BASE / "settings.json").unlink()
    MODE["main"] = "ok"
    c5 = d.FailoverClient()
    check(c5.fallbacks == [] and c5.settings == {}, "无 settings.json 时没有备用凭据")
    text, _ = await run(c5)
    check(text == "hello main", "仍可正常使用")

    print("10. 上游连不上：给出错误事件，不抛异常")
    d.API_URL = "http://127.0.0.1:1/chat/completion"  # 端口 1：连接被拒绝
    text, err = await run(d.FailoverClient())
    check(err and "请求上游失败" in err["message"], "连接失败 → 错误事件")

    print("11. 上游中途卡死：连续无数据超过 timeout 秒就报错，不无限挂起")
    d.API_URL = f"http://127.0.0.1:{port}/chat/completion"
    MODE["main"] = "stall"
    c6 = d.FailoverClient()
    c6.config["timeout"] = 2
    t0 = time.monotonic()
    text, err = await run(c6)
    took = time.monotonic() - t0
    # libcurl 的速度是最近约 5 秒的滑动平均，实际是 timeout + 至多约 6 秒才中止
    check(text == "hello main" and err and "请求上游失败" in err["message"] and took < 15, f"已收到的正文保留，{took:.1f} 秒后超时报错（没有无限挂起）")
    release.set()

    server.shutdown()
    shutil.rmtree(d.BASE, ignore_errors=True)
    print(f"\n全部通过：{n} 项")


if __name__ == "__main__":
    asyncio.run(main())
