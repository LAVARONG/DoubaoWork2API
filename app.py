# -*- coding: utf-8 -*-
"""
豆包工作 2API：OpenAI 兼容接口

启动：python app.py          （默认从 8000 起监听 0.0.0.0，被占用则自动顺延到 8001、8002…）
      python app.py 8080     （指定端口，被占用则直接报错；也可用环境变量 PORT）
可选鉴权：设置环境变量 DOUBAO2API_KEY 后，请求需带 Authorization: Bearer <key>

接口：
  GET  /v1/models
  POST /v1/chat/completions   （支持 stream / 非 stream）
  GET  /health

多轮说明：
  - 默认无状态：多条 messages 会被拼成一段上下文发给上游（每次新建会话）
  - 若请求头带 X-Conversation-Id 或请求体带 conversation_id，则复用上游会话，
    只发送最后一条 user 消息，由上游维护上下文
"""
import json
import os
import socket
import time
import uuid

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from doubao_client import DoubaoError, FailoverClient, REASONING_MAP, prepend

app = FastAPI(title="DoubaoWork 2API", version="1.0.0")
client = FailoverClient()
API_KEY = os.environ.get("DOUBAO2API_KEY", "")


def check_auth(authorization: str | None):
    if API_KEY and authorization != f"Bearer {API_KEY}":
        raise HTTPException(status_code=401, detail="Unauthorized")


def flatten_messages(messages):
    """把 OpenAI 的 messages 拼成一段发给上游的文本（单条 user 直发）"""
    parts = []
    for m in messages:
        content = m.get("content") or ""
        if isinstance(content, list):  # 多模态数组只取文本
            content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
        role = m.get("role", "user")
        parts.append((role, str(content)))
    if len(parts) == 1 and parts[0][0] == "user":
        return parts[0][1]
    lines = []
    for role, text in parts:
        if role == "system":
            lines.append(f"[系统指令]\n{text}")
        elif role == "assistant":
            lines.append(f"[助手]\n{text}")
        else:
            lines.append(f"[用户]\n{text}")
    lines.append("\n请结合以上对话上下文，回复最后一条用户消息。")
    return "\n\n".join(lines)


def last_user_text(messages):
    for m in reversed(messages):
        if m.get("role") == "user":
            content = m.get("content") or ""
            if isinstance(content, list):
                content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
            return str(content)
    return ""


@app.get("/health")
async def health():
    return {"status": "ok", "default_model": client.config.get("default_model"), "models": len(client.models)}


@app.get("/v1/models")
async def list_models(authorization: str | None = Header(default=None)):
    check_auth(authorization)
    data = [{"id": m["id"], "object": "model", "created": 0, "owned_by": "doubaowork",
             "name": m["name"], "model_item_key": m["model_item_key"]} for m in client.models]
    return {"object": "list", "data": data}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request, authorization: str | None = Header(default=None),
                           x_conversation_id: str | None = Header(default=None)):
    check_auth(authorization)
    try:
        req = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    messages = req.get("messages") or []
    if not messages:
        raise HTTPException(status_code=400, detail="messages is required")

    model = client.resolve_model(req.get("model"))
    # 推理强度：reasoning_effort（字符串）或 reasoning_level（数字 3-8）
    level = req.get("reasoning_level")
    if not isinstance(level, int):
        level = REASONING_MAP.get(str(req.get("reasoning_effort", "high")).lower(), 5)
    level = max(3, min(8, level))

    conv_id = x_conversation_id or req.get("conversation_id") or ""
    text = last_user_text(messages) if conv_id else flatten_messages(messages)
    if not text.strip():
        raise HTTPException(status_code=400, detail="empty user message")

    stream = bool(req.get("stream"))
    chat_id = "chatcmpl-" + uuid.uuid4().hex[:24]
    created = int(time.time())

    if not stream:
        try:
            content, reasoning, out_conv = await client.chat(text, model, level, conv_id)
        except DoubaoError as e:
            # 上游限流 → 429（调用方可退避重试），其余上游错误 → 502
            raise HTTPException(status_code=429 if e.status == 429 else 502, detail=str(e))
        msg = {"role": "assistant", "content": content}
        if reasoning:
            msg["reasoning_content"] = reasoning
        return {
            "id": chat_id, "object": "chat.completion", "created": created,
            "model": model["id"],
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": len(text), "completion_tokens": len(content), "total_tokens": len(text) + len(content)},
            "conversation_id": out_conv,
        }

    # 先取首个事件：出正文前上游就报错（如风控限流）时直接返回 HTTP 状态码，别让调用方拿到 200 + 错误文本
    events = client.stream_chat(text, model, level, conv_id)
    first_ev = await anext(events)
    if first_ev["type"] == "error":
        raise HTTPException(status_code=429 if first_ev.get("status") == 429 else 502, detail=first_ev["message"])

    async def gen():
        first = True
        try:
            async for ev in prepend(first_ev, events):
                if ev["type"] in ("delta", "reasoning"):
                    delta = {"content": ev["text"]} if ev["type"] == "delta" else {"reasoning_content": ev["text"]}
                    if first:
                        delta["role"] = "assistant"
                        first = False
                    chunk = {"id": chat_id, "object": "chat.completion.chunk", "created": created,
                             "model": model["id"],
                             "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                elif ev["type"] == "error":
                    chunk = {"id": chat_id, "object": "chat.completion.chunk", "created": created,
                             "model": model["id"],
                             "choices": [{"index": 0, "delta": {"content": f"\n[上游错误] {ev['message']}"}, "finish_reason": "stop"}]}
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                    yield "data: [DONE]\n\n"
                    return
        except Exception as e:
            yield f"data: {json.dumps({'error': {'message': str(e)}}, ensure_ascii=False)}\n\n"
        end = {"id": chat_id, "object": "chat.completion.chunk", "created": created, "model": model["id"],
               "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        yield f"data: {json.dumps(end, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/admin/reload")
async def reload_auth(authorization: str | None = Header(default=None)):
    """重新加载 cookies.json / config.json（刷新登录态后调用）"""
    check_auth(authorization)
    try:
        client.reload()
    except DoubaoError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "reloaded"}


def pick_port(host, start, tries):
    """从 start 起找一个能绑定的端口，找不到返回 None。
    探测方式与 uvicorn 一致：POSIX 加 SO_REUSEADDR（避免服务重启时 TIME_WAIT 误判）；
    Windows 不加，否则会把「已被别的进程监听」的端口也当成空闲，导致两个服务抢同一端口。"""
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
            except OSError:
                continue
            return port
    return None


if __name__ == "__main__":
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser(description="豆包 / 豆包工作 2API")
    ap.add_argument("port", nargs="?", type=int,
                    help="监听端口（也可用环境变量 PORT）；不指定则从 8000 起自动顺延到空闲端口，指定的被占用则报错")
    args = ap.parse_args()
    given = args.port or int(os.environ.get("PORT") or 0)  # 显式指定的端口不顺延，避免悄悄换端口
    start = given or 8000
    port = pick_port("0.0.0.0", start, 1 if given else 20)
    if port is None:
        raise SystemExit(f"端口 {start} 已被占用，换一个：python app.py <端口>" if given
                         else f"{start}-{start + 19} 都被占用，请手动指定：python app.py <端口>")
    if port != start:
        print(f"端口 {start} 已被占用，自动改用 {port}", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=port)
