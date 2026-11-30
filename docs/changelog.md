# 更新日志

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
