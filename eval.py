# -*- coding: utf-8 -*-
"""对指定 URL 关键字的 CDP target 执行 JS 并打印结果
默认连 9223（豆包工作）；操作豆包时先设置环境变量 set CDP_PORT=9224，关键字用 doubao-chat/chat
"""
import json, os, sys, urllib.request
import websocket

def targets():
    with urllib.request.urlopen(f"http://127.0.0.1:{os.environ.get('CDP_PORT', '9223')}/json", timeout=5) as r:
        return json.load(r)

def main():
    keyword = sys.argv[1] if len(sys.argv) > 1 else "doubaowork-chat/chat"
    expr = sys.argv[2] if len(sys.argv) > 2 else "document.title + ' | ' + location.href"
    ts = [t for t in targets() if keyword in t.get("url", "") and t.get("webSocketDebuggerUrl")]
    if not ts:
        print("未找到 target:", keyword); return
    t = ts[0]
    print("target:", t["url"])
    ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=10)
    ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == 1:
            print(json.dumps(msg, ensure_ascii=False)[:8000])
            break
    ws.close()

if __name__ == "__main__":
    main()
