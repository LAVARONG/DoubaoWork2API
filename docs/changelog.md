# 更新日志

## 2026-12-02（兜底配置整理 / 离线测试 / 修复上游非 200 响应时崩溃）

- **配置拆分**：兜底与通知设置从 `config.json` 拆到手写的 `settings.json`（模板 `settings.example.json`，已加入 `.gitignore`）：`fallbacks`、`cooldown`、`notify.interval`、`notify.gotify.url / token`。原来是 5 个平铺在 `config.json` 里的键（`fallbacks` / `cooldown` / `notify_interval` / `gotify_url` / `gotify_token`），这些键从未发布过，所以没有兼容层。`config.json` 回归为脚本生成的纯凭据文件：`setup_auth.py` 不再需要「保留服务侧键」，刷新登录态可以整份拷 `config.json` + `cookies.json` 到服务器，不会丢兜底与通知设置
- **`--out 目录`**：`setup_auth.py` / `refresh_auth.py` 新增，新增 / 刷新备用凭据直接写到 `accounts/<名字>/`，不用再「先备份主凭据」（`python setup_auth.py doubaowork --out accounts/doubaowork`）
- **修复**：上游返回非 200（如 403 / 500）时，换用 curl_cffi 后读响应体调用了不存在的 `aread()`，会抛 `AttributeError`，调用方拿到 500 + 堆栈而不是正常的上游错误；改用 `acontent()`（离线测试发现）
- 新增 `test_failover.py`（离线，本地假上游 + 假 Gotify，不需要凭据，24 项）：正常、限流换号、冷却、续聊归属、reload 清冷却、全部限流 429、通知优先级、上游 500 → 502、无 `settings.json`、连接失败、中途卡死超时、HTTP 层状态码（流式 / 非流式）
- `runtime_version` 缺省值 3.48.0 → 3.48.1（此前与「缺省为实测当前值」的说明不符，只影响 `config.json` 里缺这个键时）
- 记录：「连续无数据超时」由 libcurl 低速检测实现，速度按最近约 5 秒滑动平均，实际是 `timeout` + 至多约 6 秒才中止（`timeout=2` 实测 8 秒），对默认 300 秒可忽略
- 脱敏：文档与 changelog 不记录服务器标识、地址、部署路径与部署 / 运维操作记录
- 说明文档重写：`docs/2612/02双凭据兜底与Gotify通知.md`

## 2026-12-02（请求保真度：传输层 / 请求头 / 参数 / 请求体对齐真实客户端）

- 研究方法、实测数据与已知差距见 `docs/2612/02请求保真度研究.md`：读客户端日志 + CDP 抓真实 `chat/completion`（头、参数、请求体，落盘即脱敏）+ 在客户端自己的网络栈里访问 TLS 回显服务取指纹与线上头顺序
- **传输层**：`httpx` 换成 `curl_cffi`（`impersonate="chrome146"`，可用 `config.json` 的 `impersonate` 覆盖），TLS JA4 与 HTTP2 指纹和真实客户端逐位一致（原来是 HTTP/1.1，JA4 `t13d1812h1`）。**新增依赖 `curl_cffi`**（Python ≥ 3.10；老系统如 CentOS 7 / glibc 2.17 也有 manylinux2014 的预编译 wheel，不需要编译器）；超时语义不变（连续无数据 `timeout` 秒），另设 1 小时总时长上限
- **请求头**：补齐真实的 18 个头并按线上顺序发送（`sec-ch-ua*`、`sec-fetch-*`、`x-flow-trace`、`accept-language`、`priority` 等；无 `Origin`）；`Referer` 由 `chrome://…` 改为 `https://www.doubao.com/`；`sec_ch_ua` 品牌串由 `setup_auth.py` / `refresh_auth.py` 从客户端同步
- **查询参数**：chat 接口按字母序并带 `tz_name`（实测）。研究初期曾把顺序改成 SDK 序，那是错的，已更正；其它接口（`checkin.py`）用 SDK 序、无 `tz_name`
- **请求体**：补齐真实客户端的全部通用字段并保持顺序（`model_config` / `aggregate_params` 移入 `option`；`client_meta.local_permissions`、`recovery_option` 等）；UUID 版本对齐（v1 用随机节点，不带出本机 MAC）；刻意不带含本机环境数据的 `general_task_param`
- **`msToken`：撤回上一条里的「回传响应头 `x-ms-token`」**——实测真实客户端从不采用该响应头（一次抓包 19 个新值，0 个被后续请求使用），chat 的 msToken 是 SDK 内存里的令牌、伪造不了，恢复为不带（11/26 起稳定运行的状态）；`a_bogus` 同样不带
- **Cookie**：补路径匹配（`/drive-iframe` 等子路径的同名 Cookie 不再覆盖根路径的值），筛出的集合与真实请求一致（仅缺几分钟就轮换的 `LARK_SUITE_DPOP`）
- `web_tab_id` 每个请求都新生成 → 改为每个凭据进程内固定（真实 250 条请求仅 4 个取值），`/admin/reload` 时轮换；`x-flow-trace` 每次请求生成
- 版本类参数不再写死：`runtime_version`（原写死 3.47.1，真实已是 3.48.1）、`version_code`、`chromium_version` 改读 `config.json`（缺省为实测当前值）；`setup_auth.py` 写入、`refresh_auth.py` 刷新 Cookie 时顺手同步（取日志/页面里最近一次出现的值，跳过 `/passport` 接口——它的 `version_code` 是 pc 版本号）。页面参数提取函数移入 `refresh_auth.py`（`setup_auth.py` 复用）
- `checkin.py` 并入聊天侧同一传输层与客户端身份：此前它自带写死的 UA（`SamanthaDoubaoWork/2.38.7`）和 `runtime_version`，用豆包凭据签到时会出现「aid 是豆包、UA 却是豆包工作」的矛盾身份
- 本机验证（对照真实抓包）：查询参数顺序、线上头顺序、JA4 / HTTP2 指纹与真实一致，请求体字段为真实请求的子集且顺序一致；新会话 + 续聊实机各 1 条，HTTP 200、SSE 完整。本机 `config.json` 已同步（`pc_version` 2.38.20，`runtime_version` 3.48.1）
- 升级需先 `pip install curl_cffi`、再同步代码，见 `docs/Linux部署.md` 第 3、8 节
- 仍补不全：出口 IP（机房 vs 家宽）、`a_bogus` / `msToken`、后台周边流量、续聊的 `last_section_id` / `last_message_index`、连接复用。没有证据表明这些差异就是当日触发验证码的原因

## 2026-12-02（双凭据兜底 / msToken 回传 / Gotify 故障通知）

> 本条里的配置键位置和 msToken 回传已在同日稍后调整，现状见上面两条（兜底与通知设置在 `settings.json`；msToken 回传已撤回）。

- 背景：同日上游风控限流（`710022004`，图形验证码）会让整个服务不可用；风控挂在单套设备 / 会话上，另一套凭据当时正常，所以加备用凭据自动兜底
- `doubao_client.py`：新增 `FailoverClient`——主凭据被限流（429）自动切备用凭据，被限流的凭据冷却 `cooldown` 秒（默认 60）不再访问上游；续聊会话固定在创建它的凭据；`POST /admin/reload` 清冷却；备用凭据加载失败只跳过不拖垮启动
- 备用凭据放 `accounts/<名字>/{config.json,cookies.json}`，名字列在主 `config.json` 的 `fallbacks`；`.gitignore` 已忽略 `accounts/`
- 新增 Gotify 通知（`gotify_url` / `gotify_token`，通道约定同运维体系：POST 完整 `/message` 地址 + `X-Gotify-Key` 头）：单个凭据限流已换号（优先级 5）、所有凭据都被限流（优先级 8）；同类通知 `notify_interval` 秒（默认 1800）内只发一次；Gotify 故障不影响请求
- 带上 `msToken`（**已撤回，见上条**）：记住上游响应头 `x-ms-token`，下次请求作为 `msToken` 查询参数带上；后经抓包确认真实客户端并不这样做
- `app.py` 改用 `FailoverClient`，`prepend` 挪到 `doubao_client.py`；`setup_auth.py` 重新生成凭据时保留 `fallbacks` / `cooldown` / `notify_interval` / `gotify_*`，并遮盖打印的 `gotify_token`；`config.example.json` 补新配置项
- 本机用 `httpx.MockTransport` 回放上游与 Gotify 验证 11 项：坏备用凭据被跳过、msToken 回传、限流切换、冷却跳过、续聊归属、通知优先级与节流、全部限流 429、冷却中不访问上游、reload 清冷却、流式切换、Gotify 500 不影响请求，以及 HTTP 层 429（流式 / 非流式）
- 详细说明与配置见 `docs/2612/02双凭据兜底与Gotify通知.md`

## 2026-12-02（上游风控限流按 429 返回，不再 200 + 空内容）

- 现象：2API 对调用方返回 `HTTP 200`，但 `choices[0].message.content` 为空。原因：豆包风控对当前登录态返回 `STREAM_ERROR`（`710022004 rate limited`，附 `type: verify`，要求图形验证码），旧代码只认 `data.error`，把它当正常结束吞掉
- `doubao_client.py`：识别 `STREAM_ERROR` 事件并产出 error 事件；限流（710022004 / rate limited）标记 `status=429`，并在服务日志打印 `[上游错误] ...`，便于追查限流从何时开始
- `app.py`：非流式遇上游限流返回 HTTP 429（其余上游错误 502）；流式在出正文前遇到上游错误同样直接返回 429 / 502（新增首事件预取 `prepend`），不再返回 200 + 错误文本；正文已开始后的中途错误仍以错误 chunk 结束
- 解除限流：在登录同一账号的豆包客户端里发一条消息，弹出图形验证码后手动通过（实测通过后恢复正常）
- 排查结论：换一个出口 IP 用同一份凭据都被限流，说明是账号 / 设备级风控，与出口 IP 无关；同期旧「豆包工作」备份凭据在两处均正常；请求量很低（峰值仅个位数次/分钟），不是调用量问题
- 本机用 `httpx.MockTransport` 回放上游 SSE 原文验证：限流 → 429、其它上游错误 → 502、正常对话不受影响（流式 / 非流式均通过）

## 2026-11-30（启动端口自动顺延 / 支持指定端口）

- `app.py`：`python app.py` 默认从 8000 起监听，被占用自动顺延（最多试 20 个）并打印实际端口；`python app.py 8080` 或环境变量 `PORT` 显式指定时不顺延，被占用直接报错退出，避免悄悄换端口。修复「已有实例占着 8000 时再启动报 `[Errno 10048]` 直接退出」
- 端口预检查与 uvicorn 一致：POSIX 加 `SO_REUSEADDR`（服务重启遇 TIME_WAIT 不误判），Windows 不加（否则会把别人正在监听的端口当成空闲）；uvicorn 绑定失败是直接 `sys.exit`，无法进程内重试，所以必须先探测
- `test_api.py`：支持 `python test_api.py <端口>`
- 已在本机验证：8000 被占用时顺延到 8001 / 8002；显式指定被占用端口报错且退出码为 1；显式指定空闲端口与 `PORT` 环境变量均正常

## 2026-11-30（支持豆包 / 豆包工作双客户端提取）

- 对比结论：豆包（2.38.14）与豆包工作是同一套 Samantha（Chromium 147）外壳 + 同一份前端 + 同一后端，仅靠登录 Cookie 鉴权，提取原理完全一致；前端 `setParams({aid})` 只差常量（豆包 582478 / 豆包工作 1044603），另有进程名、安装目录、聊天页 `chrome://doubao-chat` 与 UA 标识不同，豆包还没有 `saman_frontend` 日志兜底
- 新增 `clients.py`：两个客户端的差异表（进程 / 目录 / 聊天页 / 默认 CDP 端口 / aid / UA）
- `setup_auth.py`：自动检测客户端，只装了一个直接用，两个都装了只问一行（回车取默认，非交互环境直接取默认）；也可写位置参数直接指定：`python setup_auth.py doubao|doubaowork`；CDP 端口、聊天页匹配、aid 过滤均随所选客户端；参数全部取到后才落盘（避免 Cookie 与设备参数错配）；换客户端时自动备份原凭据；`config.json` 新增 `client` 字段
- `refresh_auth.py`：无参数，自动沿用 `config.json` 记录的客户端（Cookie 与设备参数同源）；抽出检测 / 选择 / CDP 就绪公共逻辑，按客户端自身启动参数识别调试端口，豆包工作 9223 / 豆包 9224 互不冲突
- `doubao_client.py`：`aid` / UA / Referer 跟随 `client` 字段，老配置（无该字段）行为不变
- `capture.py` / `eval.py`：支持环境变量 `CDP_PORT`；README、Linux 部署文档与脚本措辞同步
- 豆包已实测通过（本机）：`python setup_auth.py doubao` 自动重启豆包并经 CDP 9224 提取成功；`--test` 用 `deepseek-v4.1-flash` 对话正常；`checkin.py` 用豆包凭据查询签到状态正常。其余模型是否都可用未逐个验证，详见 `docs/2611/30豆包与豆包工作差异及双客户端提取.md`

## 2026-11-26（Linux 部署支持）

- 新增 `install_linux.sh`：自动选 Python ≥ 3.10、建 `.venv`、装依赖、检查登录凭据并自检导入；可重复执行，不生成凭据、不启动服务、不改系统配置
- 新增 `docs/Linux部署.md`：说明凭据（`cookies.json` + `config.json`）只能在已登录豆包工作的 Windows 上用 `setup_auth.py` 生成再拷到 Linux；含仅本机监听启动、curl 冒烟测试、可选鉴权、systemd 示例、刷新登录态、老系统（Python < 3.10）方案
- 新增 `.gitattributes`：`*.sh` 固定 LF，避免 Windows 检出成 CRLF 后在 Linux 报错

## 2026-11-26（每日签到）

- 逆向活动页每日签到：查状态 `POST /alice/ug/campaign/v3/detail/`（`tasks[daily_signin].daily_checkin`：checked_in_today/continuous_days/reward 200），领取 `POST /alice/ug/campaign/landing/checkin`（`scene=pc_incentive_task_mvp_v3`，返回 idempotent 幂等）
- 新增 `checkin.py`：默认只读查状态，`--claim` 未签到才领取、已签到跳过；实测今日已手动领取状态识别正确（连签 1 天、活动累计 250），README 补 Windows 计划任务每日自动领取示例

## 2026-11-26（开源发布）

- 项目提交至 GitHub；README 顶部新增警告与免责声明（仅供个人学习研究、非官方、风险自担、凭据安全）
- 补齐仓库版 `config.example.json` / `cookies.example.json`，`.gitignore` 强化：忽略真实 `config.json`、日志与打包产物，确保凭据零入库

## 2026-11-26

- 逆向豆包工作（DoubaoWork 2.38.7）对话协议：通过 CDP 抓包定位 `POST /chat/completion` SSE 接口，还原请求体结构、模型切换字段（model_item_key）与 SSE 增量拼接规则
- 消融验证：a_bogus / msToken 可省略、精简请求体可用、无代理直连可用，鉴权仅依赖登录 Cookie
- 新增 OpenAI 兼容 2API 服务（FastAPI）：`/v1/models`、`/v1/chat/completions`（流式/非流式）、14 个模型、多轮会话复用（conversation_id）、推理强度映射、可选 Bearer 鉴权
- 新增 `refresh_auth.py`（CDP 导出 Cookie 并热加载）、`capture.py` / `eval.py` 抓包工具、`test_api.py` 端到端测试（全部通过）
- 详细记录见 `docs/2611/26豆包工作2API逆向.md`
- 项目脱敏并打包分享版 zip：移除真实 Cookie 与设备标识，改为 `config.example.json` / `cookies.example.json` 模板，源码个人路径改为环境变量/占位符，打包脚本 `_pack.py` 自动校验敏感值零残留
- 新增一键获取脚本 `setup_auth.py`：经 CDP 自动导出 Cookie，并从聊天页请求参数（兜底解析客户端日志）提取 device_id / web_id / tea_uuid / fp 生成 config.json，`--test` 可自验证，已实测通过并纳入脱敏包
