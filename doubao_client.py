# -*- coding: utf-8 -*-
"""
豆包 / 豆包工作（DoubaoWork）逆向客户端

上游接口：POST https://www.doubao.com/chat/completion （SSE）
鉴权：仅靠登录 Cookie（sessionid 等）。a_bogus / msToken 是官方 SDK 的签名与令牌，无法伪造、上游目前也不强制，一律不带
（真实客户端的 msToken 不来自响应头 x-ms-token，所以不能回传响应头里的值冒充）。
模型：通过 model_item_key 切换（见 models.json）。
登录态来自哪个桌面客户端由 config.json 的 client 字段决定（见 clients.py），影响 aid / UA。
多凭据：FailoverClient 在主凭据被风控限流（429）时自动切备用凭据，并经 Gotify 通知（见 docs/2612/02双凭据兜底与Gotify通知.md）。
请求保真度：传输层用 curl_cffi 复刻 Chrome 的 TLS / HTTP2 指纹，请求头的集合与线上顺序、查询参数顺序、请求体字段都对齐真实
桌面客户端（实测依据与复测方法见 docs/2612/02请求保真度研究.md），避免被服务端一眼认出是脚本。
"""
import asyncio
import json
import pathlib
import random
import secrets
import time
import uuid
from urllib.parse import urlencode

import httpx
from curl_cffi.const import CurlOpt
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import RequestException

from clients import DEFAULT_CLIENT, PROFILES

BASE = pathlib.Path(__file__).parent
API_URL = "https://www.doubao.com/chat/completion"
# TLS / HTTP2 指纹档位：真实客户端（Chromium 147）实测 JA4 = t13d1516h2_8daaf6152771_d8a2da3f94cd、Akamai HTTP2 指纹
# 1:65536;2:0;4:6291456;6:262144|15663105|0|m,a,s,p，与 curl_cffi 的 chrome146 逐位一致；客户端大版本升级后可在 config.json 用 impersonate 覆盖
IMPERSONATE = "chrome146"
DEFAULT_CHROMIUM = "147.0.7727.149"
# 请求头里手工带 accept-encoding（保证线上顺序）；同一个值也传给 curl_cffi 的 accept_encoding 参数，让 libcurl 按它解压响应
ACCEPT_ENCODING = "gzip, deflate, br, zstd"
# 真实请求 client_meta.local_permissions 固定带这三条定位权限（status 2）
LOCATION_PERMISSIONS = ("ACCESS_COARSE_LOCATION", "ACCESS_FINE_LOCATION", "ACCESS_BACKGROUND_LOCATION")

# 推理强度映射：OpenAI 的 reasoning_effort -> 豆包的 level（3低 4中 5高 6极高 7最高 8自动）
REASONING_MAP = {"low": 3, "medium": 4, "high": 5, "xhigh": 6, "max": 7, "auto": 8, "none": 3}


def _load_json(name, default):
    p = BASE / name
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def _path_match(cookie_path, request_path="/chat/completion"):
    """RFC 6265 路径匹配：Cookie 的 path 必须是请求路径的前缀（按目录边界）"""
    return cookie_path == request_path or (
        request_path.startswith(cookie_path) and (cookie_path.endswith("/") or request_path[len(cookie_path)] == "/"))


class DoubaoError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


async def prepend(first, rest):
    """把已预取的首个事件拼回异步迭代器"""
    yield first
    async for ev in rest:
        yield ev


def load_settings():
    """服务侧设置 settings.json：备用凭据、限流冷却、通知渠道（见 settings.example.json）。
    手写文件，setup_auth / refresh_auth 不会改它；没有这个文件就只用主凭据、不通知"""
    return _load_json("settings.json", {})


async def notify(settings, title, message, priority=5):
    """Gotify 推送（通道约定同运维体系：POST 完整 /message 地址 + X-Gotify-Key 头）。
    settings.json 的 notify.gotify.url / token 未配置则不发送；失败只打日志，不影响请求。
    shortcut: 只实现 Gotify，要加邮件等渠道时在 notify 下加同级配置、在这里加分支"""
    gotify = (settings.get("notify") or {}).get("gotify") or {}
    url, token = gotify.get("url"), gotify.get("token")
    if not (url and token):
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(url, headers={"X-Gotify-Key": token},
                             json={"title": title, "message": message, "priority": priority})
            r.raise_for_status()
        print(f"[通知] 已推送: {title}", flush=True)
    except Exception as e:
        print(f"[通知失败] {title}: {e}", flush=True)


_bg_tasks = set()  # 持有后台通知任务的引用，防止被提前回收


class DoubaoClient:
    def __init__(self, folder="", name="main"):
        # folder：凭据所在子目录（相对项目目录，如 "accounts/doubaowork/"），空 = 主凭据（项目根目录）
        self.name, self.folder = name, folder
        self.cooldown_until = 0.0  # 被风控限流后的冷却截止时间（time.monotonic）
        self._new_page_session()
        self.config = _load_json(folder + "config.json", {})
        self.models = _load_json("models.json", [])
        self._model_by_id = {}
        for m in self.models:
            self._model_by_id[m["id"]] = m
            self._model_by_id[m["model_item_key"]] = m
            self._model_by_id[m["name"]] = m
        self._load_cookies()

    def _load_cookies(self):
        """从 cookies.json 加载 Cookie；只留浏览器会发给 www.doubao.com/chat/completion 的（域匹配、路径匹配、未过期），
        其它子域（如 feishu.doubao.com）的、/drive-iframe 等子路径的、已过期的，真实请求里都不会出现
        （实测这样筛出来的集合与真实 chat 请求的 Cookie 一致；同名多条时子路径的不能盖掉根路径的值）"""
        raw = _load_json(self.folder + "cookies.json", [])
        now = time.time()
        self.cookies = {c["name"]: c["value"] for c in raw
                        if c.get("domain", "").lstrip(".") in ("doubao.com", "www.doubao.com")
                        and _path_match(c.get("path", "/"))
                        and not 0 < c.get("expires", -1) < now}
        if not self.cookies.get("sessionid"):
            raise DoubaoError(f"{self.folder}cookies.json 缺少 sessionid，请先运行 refresh_auth.py 刷新登录态")

    def _new_page_session(self):
        """模拟客户端「打开一次页面」得到的会话级随机量：同一页面生命周期内固定，不能每次请求换新"""
        self.web_tab_id = str(uuid.uuid4())  # 真实 250 条请求里仅 4 个取值
        self._span = secrets.randbits(53)  # x-flow-trace 的 span 计数器，页面内每次请求 +1（真实样本 …cb → …cc → …cd）
        self._uuid_node = secrets.randbits(48) | (1 << 40)  # uuid v1 的随机节点（带多播位，同 JS uuid 库）；uuid.uuid1() 默认会带出本机 MAC

    def _uuid1(self):
        return str(uuid.uuid1(node=self._uuid_node))

    def reload(self):
        self.config = _load_json(self.folder + "config.json", {})
        self._load_cookies()
        self.cooldown_until = 0.0  # 人工 reload 视为已处理（如已过验证码），清掉限流冷却
        self._new_page_session()  # reload 相当于客户端重开了页面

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

    def _query_params(self, chat=False):
        """查询参数。非 chat 接口按官方 SDK 公共参数的固有顺序；chat/completion 实测是字母序、多一个 tz_name，
        末尾还有 msToken / a_bogus（SDK 签名，伪造不了，不带）。
        版本类参数随客户端热更新，以 config.json 为准（setup_auth / refresh_auth 会从客户端同步）；
        缺省值是 2026-12-02 实测的真实客户端当前值"""
        cfg = self.config
        aid = cfg.get("aid") or self._profile()["aid"]
        pc_version = cfg.get("pc_version", "2.38.7")
        params = {
            "version_code": cfg.get("version_code", "20800"),
            "language": "zh",
            "device_platform": "web",
            "doubao_device_platform": "desktop",
            "aid": aid,
            "os": "windows",
            "real_aid": aid,
            "pkg_type": "release_version",
            "device_id": cfg.get("device_id", ""),
            "pc_version": pc_version,
            "doubao_pc_version": pc_version,
            "web_id": cfg.get("web_id", ""),
            "tea_uuid": cfg.get("tea_uuid", cfg.get("device_id", "")),
            "region": "CN",
            "sys_region": "CN",
            "samantha_web": "1",
            "web_platform": "desktop",
            "use-olympus-account": "1",
            "runtime": "web",
            "runtime_version": cfg.get("runtime_version", "3.48.1"),
            "client_platform": "pc_client",
            "chromium_version": cfg.get("chromium_version", DEFAULT_CHROMIUM),
            "channel": "win",
            "fp": cfg.get("fp", ""),
            "web_tab_id": self.web_tab_id,
        }
        if chat:
            params["tz_name"] = "Asia/Shanghai"
            params = dict(sorted(params.items()))
        return params

    def _chromium_major(self):
        return str(self.config.get("chromium_version", DEFAULT_CHROMIUM)).split(".")[0]

    def _headers(self, content_length=None):
        """浏览器 fetch 发出的完整请求头，字典顺序 = 真实客户端的线上顺序，curl_cffi 按此顺序原样发送。
        该顺序实测由 Chromium 的头表哈希序决定，与 JS 里设置头的先后无关；cookie 落在 accept-language 与 priority 之间。
        不带 origin（真实 chat 请求就没有）。content_length 给定时作为首个头发出（真实顺序里它紧跟伪头；
        libcurl 自己加的话会排到最后），数值必须等于请求体字节数"""
        cfg = self.config
        major = self._chromium_major()
        self._span += 1
        h = {}
        if content_length is not None:
            h["content-length"] = str(content_length)
        h.update({
            "x-flow-trace": f"04-{secrets.randbits(53):016x}{secrets.randbits(53):016x}-{self._span:016x}-01",
            "sec-ch-ua-platform": '"Windows"',
            "sec-ch-ua": cfg.get("sec_ch_ua") or f'"Chromium";v="{major}", "Not.A/Brand";v="8"',
            "sec-ch-ua-mobile": "?0",
            "agw-js-conv": "str, str",
            "last-event-id": "undefined",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          f"Chrome/{major}.0.0.0 Safari/537.36 {self._profile()['ua']}/{cfg.get('pc_version', '2.38.7')}",
            "content-type": "application/json",
            "accept": "*/*",
            "sec-fetch-site": "cross-site",
            "sec-fetch-mode": "cors",
            "sec-fetch-dest": "empty",
            "referer": "https://www.doubao.com/",
            "accept-encoding": ACCEPT_ENCODING,
            "accept-language": "zh-CN,zh;q=0.9",
            "cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
            "priority": "u=1, i",
        })
        return h

    def _session(self):
        """curl_cffi 会话：Chrome 的 TLS / HTTP2 指纹；头完全由 _headers() 给定（不要 impersonate 自带的导航型默认头）。
        超时：真实语义是「连续无数据 timeout 秒」（SSE 可以流很久），用 LOW_SPEED 实现，总时长另设 1 小时硬上限。
        libcurl 的速度是最近约 5 秒的滑动平均，所以实际是 timeout + 至多约 6 秒才中止（实测 timeout=2 时 8 秒）"""
        timeout = float(self.config.get("timeout", 300))
        return AsyncSession(
            impersonate=self.config.get("impersonate", IMPERSONATE), default_headers=False,
            proxy=self.config.get("proxy") or None, timeout=(30, 3600),
            curl_options={CurlOpt.LOW_SPEED_LIMIT: 1, CurlOpt.LOW_SPEED_TIME: int(timeout)})

    def build_body(self, text, model, reasoning_level=5, conversation_id=""):
        """构造 /chat/completion 请求体：字段与顺序对齐真实客户端「工作模式」请求（2026-12-02 豆包客户端实抓，118 字段）。
        刻意不带 general_task_param / task_input_json（本机沙箱、工作区路径、设备名、4.5 万字符的任务输入等环境数据，
        属于用户本机；消融验证过它们不影响问答）。
        shortcut: 续聊时 last_section_id / last_message_index 仍留空（真实客户端会带上一轮的值），服务端容忍；
        要对齐时需解析 SSE 里的 section / index 并按会话记下来"""
        model_key, level = model["model_item_key"], str(reasoning_level)
        now_ms = int(time.time() * 1000)
        return {
            "client_meta": {
                "local_conversation_id": f"local_{random.randrange(10 ** 15, 3 * 10 ** 15)}",  # 真实为 16 位数字
                "conversation_id": conversation_id or "",
                "bot_id": self.config.get("bot_id", "7338286299411103781"),
                "last_section_id": "",
                "last_message_index": None,
                "local_permissions": [{"permission_name": n, "status": 2} for n in LOCATION_PERMISSIONS],
            },
            "messages": [{
                "local_message_id": self._uuid1(),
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
                "send_message_scene": "",
                "create_time_ms": now_ms,
                "collect_id": "",
                "is_audio": False,
                "answer_with_suggest": False,
                "agent_mode": 1,
                "tts_switch": False,
                "need_deep_think": 10001,
                "click_clear_context": False,
                "from_suggest": False,
                "is_regen": False,
                "is_replace": False,
                "is_from_click_option": False,
                "is_from_click_softlink": False,
                "disable_sse_cache": False,
                "select_text_action": "",
                "is_select_text": False,
                "resend_for_regen": False,
                "scene_type": 0,
                "unique_key": self._uuid1(),
                "start_seq": 0,
                "need_create_conversation": not bool(conversation_id),
                "conversation_init_option": {"project_id": "", "need_ack_conversation": True},
                "conversation_init_ext": {
                    "agent_task_param": "{\"runtime_type\":2,\"sandbox_auth_type\":1}",
                    "model_item_key": model_key,
                    "reasoning_effort": level,
                    "mode_id": "3",
                },
                "regen_query_id": [],
                "edit_query_id": [],
                "regen_instruction": "",
                "no_replace_for_regen": False,
                "message_from": 0,
                "shared_app_name": "",
                "shared_app_id": "",
                "sse_recv_event_options": {"support_chunk_delta": True},
                "support_lazy_fetch_stream": True,
                "is_ai_playground": False,
                "is_old_user": True,
                "queue_client_state": {"queue_enabled": True, "queue_is_empty": True, "queue_submit_mode": 2},
                "recovery_option": {"is_recovery": False, "req_create_time_sec": now_ms // 1000, "append_sse_event_scene": 0},
                "message_storage_type": 0,
                "related_deleted_message_ids": {},
                "connector_info_list": [],
                "model_config": {
                    "model_item_key": model_key,
                    "model_extra_params": model.get("model_extra_params") or {},
                    "reasoning_effort": reasoning_level,
                },
                "aggregate_params": {
                    "mention_skill_list": "[]",
                    "mention_plugin_list": "[]",
                    "mention_ext": "[{}]",
                    "conversation_mode": "2",
                    "mode_id": "3",
                    "model_item_key": model_key,
                    "agent_mode": "1",
                    "reasoning_effort": level,
                    "provider_id": "",
                },
                "conversation_mode": 2,
            },
            "user_context": [],
            "ext": {
                "use_deep_think": "10001",
                "agent_mode": "1",
                "conversation_init_option": "{\"project_id\":\"\",\"need_ack_conversation\":true}",
                "sub_conv_firstmet_type": "1",
                "collection_id": "",
                "is_finish": "1",
                "commerce_credit_config_enable": "0",
            },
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
        # 与 JS 的 JSON.stringify 一致：紧凑分隔、中文不转义；字节数要精确（content-length 手工作为首个头发出）
        payload_bytes = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        url = f"{API_URL}?{urlencode(self._query_params(chat=True))}"
        try:
            async with self._session() as session:
                resp = await session.post(url, headers=self._headers(len(payload_bytes)), content=payload_bytes,
                                          accept_encoding=ACCEPT_ENCODING, stream=True)
                try:
                    if resp.status_code != 200:
                        raw = (await resp.acontent()).decode("utf-8", "ignore")[:800]
                        yield {"type": "error", "message": f"上游 HTTP {resp.status_code}: {raw}", "status": resp.status_code}
                        return
                    event_name = ""
                    async for raw_line in resp.aiter_lines():  # 按字节切行（只认 \n / \r），避免 JSON 里的 U+2028 被误切
                        line = raw_line.decode("utf-8", "replace")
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
                        # 上游错误事件：风控限流（710022004 rate limited，要求人机验证）等，不能当正常结束吞掉
                        if event_name == "STREAM_ERROR":
                            code, msg = data.get("error_code"), data.get("error_msg")
                            limited = code == 710022004 or "rate limit" in str(msg).lower()
                            err = f"上游错误 {code}: {msg}" + ("（风控限流，通常需在豆包客户端手动通过图形验证码）" if limited else "")
                            print(f"[上游错误] {err}", flush=True)  # 服务日志留痕，便于追查限流何时开始
                            yield {"type": "error", "message": err, "status": 429 if limited else None}
                            return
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
                finally:
                    await resp.aclose()
        except RequestException as e:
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


class FailoverClient(DoubaoClient):
    """主凭据 + 备用凭据：某套被风控限流（429）后自动切下一套，限流的凭据冷却一段时间不再尝试，并经 Gotify 通知。
    凭据：主凭据在项目根目录，备用凭据在 accounts/<名字>/（都是脚本生成的 config.json + cookies.json）。
    设置：备用名单 fallbacks、冷却秒数 cooldown（默认 60）、通知渠道与同类通知最小间隔 notify.interval（默认 1800）
    写在手写的 settings.json，与脚本生成的凭据文件分开"""

    def __init__(self):
        super().__init__()
        # 会话属于具体账号，续聊（带 conversation_id）只能用创建它的凭据；记的是凭据名，reload 换对象后仍能找到
        # shortcut: 只存内存、不限大小，重启后续聊落回主凭据；会话量大时再加淘汰
        self._owner = {}
        self._notified = {}  # 通知键 -> 上次发送时间（节流）
        self.settings = load_settings()
        self._load_fallbacks()

    def _load_fallbacks(self):
        self.fallbacks = []
        for n in self.settings.get("fallbacks") or []:
            try:
                self.fallbacks.append(DoubaoClient(f"accounts/{n}/", n))
            except Exception as e:  # 备用凭据有问题不能拖垮服务启动
                print(f"[凭据] 备用凭据 {n} 加载失败，已跳过: {e}", flush=True)

    def reload(self):
        super().reload()
        self.settings = load_settings()
        self._load_fallbacks()

    def _limited(self, cred):
        """记一次限流：进入冷却，期间不再打上游（避免在被风控时继续猛打）"""
        cooldown = float(self.settings.get("cooldown", 60))
        cred.cooldown_until = time.monotonic() + cooldown
        print(f"[凭据] {cred.name} 被风控限流，冷却 {cooldown:.0f} 秒", flush=True)

    def _alert(self, key, title, message, priority):
        """通知；同一个 key 在 notify.interval 内只发一次，避免调用方重试时刷屏"""
        now = time.monotonic()
        if now - self._notified.get(key, -1e9) < float((self.settings.get("notify") or {}).get("interval", 1800)):
            return
        self._notified[key] = now
        task = asyncio.get_running_loop().create_task(notify(self.settings, title, message, priority))
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)

    async def stream_chat(self, text, model, reasoning_level=5, conversation_id=""):
        # 续聊只能用创建该会话的凭据；新会话按 主 → 备用 顺序，冷却中的跳过
        by_name = {c.name: c for c in (self, *self.fallbacks)}
        creds = [by_name.get(self._owner.get(conversation_id), self)] if conversation_id else [self, *self.fallbacks]
        hit, last = [], None  # 本次被限流的凭据 / 最后一次限流错误事件
        for c in creds:
            if time.monotonic() < c.cooldown_until:
                continue
            events = DoubaoClient.stream_chat(c, text, model, reasoning_level, conversation_id)
            first = await anext(events)
            if first["type"] == "error" and first.get("status") == 429:
                await events.aclose()
                self._limited(c)
                hit.append(c)
                last = first
                continue
            if hit:  # 换号成功
                names = "、".join(x.name for x in hit)
                print(f"[凭据] {names} 被限流，本次改用 {c.name}", flush=True)
                self._alert("limited:" + names, "doubao2api：凭据被风控限流，已自动切换",
                            f"{names} 被限流，已改用 {c.name}。请尽快在对应账号的豆包客户端手动通过图形验证码。", 5)
            async for ev in prepend(first, events):
                if ev["type"] == "conversation":
                    self._owner[ev["conversation_id"]] = c.name
                elif ev["type"] == "error" and ev.get("status") == 429:  # 正文开始后才被限流：本次无法换号，但要记冷却
                    self._limited(c)
                yield ev
            return
        if hit:
            names = "、".join(x.name for x in hit)
            self._alert("all", "doubao2api：所有登录凭据都被风控限流",
                        f"凭据 {names} 均被限流，接口已对调用方返回 429。{last['message']}", 8)
        yield last or {"type": "error", "status": 429,
                       "message": "登录凭据都在风控冷却中，请稍后重试（在豆包客户端通过图形验证码后可 POST /admin/reload 立即解除冷却）"}
