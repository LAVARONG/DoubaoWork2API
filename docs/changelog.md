# 更新日志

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
