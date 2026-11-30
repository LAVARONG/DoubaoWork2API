# -*- coding: utf-8 -*-
"""2API 端到端测试：模型列表 / 非流式 / 流式 / 换模型 / 多轮"""
import json
import sys
import httpx

# 用法：python test_api.py [端口]；app.py 端口被占用会自动顺延，按它打印的实际端口测试
BASE = f"http://127.0.0.1:{sys.argv[1] if len(sys.argv) > 1 else 8000}"

with httpx.Client(base_url=BASE, timeout=180) as c:
    r = c.get("/v1/models")
    print("模型数:", len(r.json()["data"]), [m["id"] for m in r.json()["data"]])

    # 非流式
    r = c.post("/v1/chat/completions", json={
        "model": "deepseek-v4.1-flash",
        "messages": [{"role": "user", "content": "1+1等于几？只回复数字"}],
    })
    j = r.json()
    print("\n[非流式]", r.status_code, j["choices"][0]["message"]["content"], "| conv:", j.get("conversation_id"))

    # 流式
    print("\n[流式] ", end="")
    with c.stream("POST", "/v1/chat/completions", json={
        "model": "glm-5.3-flash", "stream": True,
        "messages": [{"role": "user", "content": "用一句话介绍深圳"}],
    }) as resp:
        for line in resp.iter_lines():
            if line.startswith("data:") and "[DONE]" not in line:
                d = json.loads(line[5:])
                txt = d["choices"][0]["delta"].get("content") or ""
                print(txt, end="", flush=True)
    print()

    # 多轮：带 conversation_id
    r = c.post("/v1/chat/completions", json={
        "model": "glm-5.3-flash",
        "messages": [{"role": "user", "content": "记住暗号：蓝色鲸鱼。只回复：好"}],
    })
    conv = r.json().get("conversation_id")
    print("\n[多轮-1]", r.json()["choices"][0]["message"]["content"], "| conv:", conv)
    r = c.post("/v1/chat/completions", json={
        "model": "glm-5.3-flash", "conversation_id": conv,
        "messages": [{"role": "user", "content": "暗号是什么？只回复暗号"}],
    })
    print("[多轮-2]", r.json()["choices"][0]["message"]["content"])

    # 无状态多消息拼接
    r = c.post("/v1/chat/completions", json={
        "model": "deepseek-v4.1-flash",
        "messages": [
            {"role": "system", "content": "你只输出英文单词"},
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "再见用英文怎么说？只回复单词"},
        ],
    })
    print("\n[多消息拼接]", r.json()["choices"][0]["message"]["content"])
print("\n全部测试完成")
