# -*- coding: utf-8 -*-
"""通过 CDP 抓取豆包 / 豆包工作客户端的全部网络请求，落盘为 capture.jsonl
默认连 9223（豆包工作）；抓豆包时先设置环境变量：set CDP_PORT=9224
"""
import json, os, time, sys, urllib.request
import websocket  # websocket-client

CDP_HTTP = f"http://127.0.0.1:{os.environ.get('CDP_PORT', '9223')}"
OUT = "capture.jsonl"
DURATION = int(sys.argv[1]) if len(sys.argv) > 1 else 180

def get_browser_ws():
    with urllib.request.urlopen(CDP_HTTP + "/json/version", timeout=5) as r:
        return json.load(r)["webSocketDebuggerUrl"]

def main():
    ws = websocket.create_connection(get_browser_ws(), timeout=5)
    ws.settimeout(1)
    seq = [0]
    sessions = {}  # sessionId -> targetInfo

    def send(method, params=None, session_id=None):
        seq[0] += 1
        msg = {"id": seq[0], "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        ws.send(json.dumps(msg))
        return seq[0]

    send("Target.setAutoAttach", {"autoAttach": True, "flatten": True, "waitForDebuggerOnStart": False})
    send("Target.setDiscoverTargets", {"discover": True})

    out = open(OUT, "a", encoding="utf-8")
    def log(obj):
        out.write(json.dumps(obj, ensure_ascii=False) + "\n")
        out.flush()

    pending_body = {}  # (sessionId, requestId) -> True
    start = time.time()
    print(f"开始抓包 {DURATION}s -> {OUT}", flush=True)
    while time.time() - start < DURATION:
        try:
            raw = ws.recv()
        except Exception:
            continue
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        method = msg.get("method", "")
        sid = msg.get("sessionId")
        # 新 target 附着时开启 Network
        if method == "Target.attachedToTarget":
            nsid = msg["params"]["sessionId"]
            sessions[nsid] = msg["params"]["targetInfo"]
            send("Network.enable", {"maxTotalBufferSize": 100 * 1024 * 1024, "maxResourceBufferSize": 50 * 1024 * 1024}, session_id=nsid)
            send("Runtime.enable", {}, session_id=nsid)
            print("附着:", msg["params"]["targetInfo"].get("url"), flush=True)
            continue
        if method.startswith("Network."):
            params = msg.get("params", {})
            # 只记录关键事件
            if method in ("Network.requestWillBeSent", "Network.responseReceived", "Network.loadingFinished", "Network.loadingFailed", "Network.eventSourceMessageReceived", "Network.webSocketFrameReceived", "Network.webSocketFrameSent", "Network.webSocketCreated"):
                log({"t": time.time(), "session": sid, "target": sessions.get(sid, {}).get("url"), "method": method, "params": params})
                if method == "Network.requestWillBeSent":
                    req = params.get("request", {})
                    print(f">>> {req.get('method')} {req.get('url','')[:160]}", flush=True)
                if method == "Network.loadingFinished":
                    rid = params.get("requestId")
                    send("Network.getResponseBody", {"requestId": rid}, session_id=sid)
                    pending_body[(sid, rid)] = seq[0]
            continue
        # getResponseBody 应答
        if "id" in msg and msg.get("result") is not None and isinstance(msg.get("result"), dict) and "body" in msg["result"]:
            log({"t": time.time(), "session": sid, "method": "Network.getResponseBody.result", "params": msg["result"]})
    print("抓包结束", flush=True)

if __name__ == "__main__":
    main()
