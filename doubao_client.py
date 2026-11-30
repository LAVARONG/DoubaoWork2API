# -*- coding: utf-8 -*-
"""
豆包 / 豆包工作（DoubaoWork）逆向客户端

上游接口：POST https://www.doubao.com/chat/completion （SSE）
鉴权：仅靠登录 Cookie（sessionid 等），a_bogus / msToken 经实测可省略。
模型：通过 model_item_key 切换（见 models.json）。
登录态来自哪个桌面客户端由 config.json 的 client 字段决定（见 clients.py），影响 aid / UA / Referer。
"""
import json
import pathlib
import time
import uuid

import httpx

from clients import DEFAULT_CLIENT, PROFILES

BASE = pathlib.Path(__file__).parent
API_URL = "https://www.doubao.com/chat/completion"

# 推理强度映射：OpenAI 的 reasoning_effort -> 豆包的 level（3低 4中 5高 6极高 7最高 8自动）
REASONING_MAP = {"low": 3, "medium": 4, "high": 5, "xhigh": 6, "max": 7, "auto": 8, "none": 3}


def _load_json(name, default):
    p = BASE / name
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


class DoubaoError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class DoubaoClient:
    def __init__(self):
        self.config = _load_json("config.json", {})
        self.models = _load_json("models.json", [])
        self._model_by_id = {}
        for m in self.models:
            self._model_by_id[m["id"]] = m
            self._model_by_id[m["model_item_key"]] = m
            self._model_by_id[m["name"]] = m
        self._load_cookies()

    def _load_cookies(self):
        """从 cookies.json 加载 doubao.com 的 Cookie"""
        raw = _load_json("cookies.json", [])
        self.cookies = {c["name"]: c["value"] for c in raw if "doubao.com" in c.get("domain", "")}
        if not self.cookies.get("sessionid"):
            raise DoubaoError("cookies.json 缺少 sessionid，请先运行 refresh_auth.py 刷新登录态")

    def reload(self):
        self.config = _load_json("config.json", {})
        self._load_cookies()

    def resolve_model(self, model_id):
        """把 OpenAI 侧的模型名解析为上游模型配置"""
        if not model_id:
            model_id = self.config.get("default_model", "deepseek-v4.1-flash")
        m = self._model_by_id.get(model_id)
        if m:
            return m
        # 未知模型名：当作原始 model_item_key 透传
        return {"id": model_id, "name": model_id, "model_item_key": model_id,
                "model_extra_params": {"memory_profile": "300k_230", "total_window_size": "300000"}}

    def _profile(self):
        """当前登录态所属桌面客户端的差异参数（老配置无 client 字段时按豆包工作）"""
        return PROFILES.get(self.config.get("client"), PROFILES[DEFAULT_CLIENT])

    def _query_params(self):
        cfg = self.config
        aid = cfg.get("aid") or self._profile()["aid"]
        return {
            "aid": aid,
            "channel": "win",
            "chromium_version": "147.0.7727.149",
            "client_platform": "pc_client",
            "device_id": cfg.get("device_id", ""),
            "device_platform": "web",
            "doubao_device_platform": "desktop",
            "doubao_pc_version": cfg.get("pc_version", "2.38.7"),
            "fp": cfg.get("fp", ""),
            "language": "zh",
            "os": "windows",
            "pc_version": cfg.get("pc_version", "2.38.7"),
            "pkg_type": "release_version",
            "real_aid": aid,
            "region": "CN",
            "runtime": "web",
            "runtime_version": "3.47.1",
            "samantha_web": "1",
            "sys_region": "CN",
            "tea_uuid": cfg.get("tea_uuid", cfg.get("device_id", "")),
            "tz_name": "Asia/Shanghai",
            "use-olympus-account": "1",
            "version_code": "20800",
            "web_id": cfg.get("web_id", ""),
            "web_platform": "desktop",
            "web_tab_id": str(uuid.uuid4()),
        }

    def _headers(self):
        p = self._profile()
        return {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          f"(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36 {p['ua']}/{self.config.get('pc_version', '2.38.7')}",
            "Content-Type": "application/json",
            "Referer": f"chrome://{p['scheme']}/",
            "Agw-Js-Conv": "str, str",
            "last-event-id": "undefined",
        }

    def build_body(self, text, model, reasoning_level=5, conversation_id=""):
        """构造精简版 /chat/completion 请求体（已经过消融验证）"""
        local_msg_id = str(uuid.uuid1())
        model_key = model["model_item_key"]
        return {
            "client_meta": {
                "local_conversation_id": "local_" + str(uuid.uuid4().int % 10 ** 16),
                "conversation_id": conversation_id or "",
                "bot_id": self.config.get("bot_id", "7338286299411103781"),
                "last_section_id": "",
                "last_message_index": None,
                "local_permissions": [],
            },
            "messages": [{
                "local_message_id": local_msg_id,
                "content_block": [{
                    "block_type": 10000,
                    "content": {
                        "text_block": {"text": text, "icon_url": "", "icon_url_dark": "", "summary": ""},
                        "pc_event_block": "",
                    },
                    "block_id": str(uuid.uuid4()),
                    "parent_id": "",
                    "meta_info": [],
                    "extra_info": {},
                    "append_fields": [],
                }],
                "message_status": 0,
            }],
            "option": {
                "need_create_conversation": not bool(conversation_id),
                "agent_mode": 1,
                "need_deep_think": 10001,
                "unique_key": str(uuid.uuid4()),
                "create_time_ms": int(time.time() * 1000),
                "conversation_init_ext": {
                    "agent_task_param": "{\"runtime_type\":2,\"sandbox_auth_type\":1}",
                    "model_item_key": model_key,
                    "reasoning_effort": str(reasoning_level),
                    "mode_id": "3",
                },
                "sse_recv_event_options": {"support_chunk_delta": True},
                "support_lazy_fetch_stream": True,
            },
            "model_config": {
                "model_item_key": model_key,
                "model_extra_params": model.get("model_extra_params") or {},
                "reasoning_effort": reasoning_level,
            },
            "user_context": [],
            "ext": {"agent_mode": "1"},
        }

    async def stream_chat(self, text, model, reasoning_level=5, conversation_id=""):
        """
        流式调用上游，逐段产出事件字典：
        {"type": "conversation", "conversation_id": ...}
        {"type": "delta", "text": ...}              正文增量
        {"type": "reasoning", "text": ...}          思考增量（若有）
        {"type": "error", "message": ...}
        {"type": "done"}
        """
        body = self.build_body(text, model, reasoning_level, conversation_id)
        proxy = self.config.get("proxy") or None
        timeout = float(self.config.get("timeout", 300))
        try:
            async with httpx.AsyncClient(cookies=self.cookies, headers=self._headers(),
                                         timeout=timeout, proxy=proxy) as client:
                async with client.stream("POST", API_URL, params=self._query_params(), json=body) as resp:
                    if resp.status_code != 200:
                        raw = (await resp.aread()).decode("utf-8", "ignore")[:800]
                        yield {"type": "error", "message": f"上游 HTTP {resp.status_code}: {raw}", "status": resp.status_code}
                        return
                    event_name = ""
                    async for line in resp.aiter_lines():
                        if line.startswith("event:"):
                            event_name = line[6:].strip()
                            continue
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload or payload == "{}":
                            continue
                        try:
                            data = json.loads(payload)
                        except Exception:
                            continue
                        # 新会话 ID
                        ack = data.get("ack_client_meta") or {}
                        if ack.get("conversation_id"):
                            yield {"type": "conversation", "conversation_id": ack["conversation_id"]}
                        # 纯文本增量通道
                        if event_name == "CHUNK_DELTA" and data.get("text"):
                            yield {"type": "delta", "text": data["text"]}
                            continue
                        # 块补丁通道：text_block 片段按到达顺序拼接
                        for op in data.get("patch_op") or []:
                            for blk in (op.get("patch_value") or {}).get("content_block") or []:
                                content = blk.get("content") or {}
                                tb = content.get("text_block") or {}
                                txt = tb.get("text")
                                if not txt:
                                    continue
                                if blk.get("block_type") == 10000:
                                    yield {"type": "delta", "text": txt}
                                else:
                                    yield {"type": "reasoning", "text": txt}
                        if event_name == "SSE_REPLY_END" and (data.get("end_type") == 3):
                            break
                        # 上游错误事件兜底
                        if "error" in data and data.get("error"):
                            yield {"type": "error", "message": str(data["error"])[:500]}
        except httpx.HTTPError as e:
            yield {"type": "error", "message": f"请求上游失败: {e}"}
        yield {"type": "done"}

    async def chat(self, text, model, reasoning_level=5, conversation_id=""):
        """非流式：聚合完整回复，返回 (正文, 思考, 会话ID)"""
        content, reasoning, conv_id = "", "", conversation_id or ""
        async for ev in self.stream_chat(text, model, reasoning_level, conversation_id):
            if ev["type"] == "delta":
                content += ev["text"]
            elif ev["type"] == "reasoning":
                reasoning += ev["text"]
            elif ev["type"] == "conversation":
                conv_id = ev["conversation_id"]
            elif ev["type"] == "error":
                raise DoubaoError(ev["message"], ev.get("status"))
        return content, reasoning, conv_id
