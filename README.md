# 豆包工作（DoubaoWork）2API

> ## ⚠️ 警告与免责声明（使用前必读）
>
> - **仅供个人学习、技术研究与接口兼容性学习使用。** 请勿用于任何商业用途、批量调用、转售、代充、绕过付费/额度限制，或其他违反上游服务条款及法律法规的行为。
> - **非官方项目。** 本项目与字节跳动、豆包（Doubao）及其关联公司没有任何关联、授权或合作关系；文中产品名、模型名仅用于说明兼容对象，商标权利归其权利人所有。
> - **风险自担。** 上游接口为逆向所得，随时可能变更、限流或失效；使用本项目可能触发上游风控，导致账号被限制、封禁或额度异常消耗。由此产生的一切后果由使用者自行承担，项目作者不承担任何责任。
> - **凭据安全。** `cookies.json` 等同于你的登录凭据，`config.json` 含本机设备标识，二者均已在 `.gitignore` 中忽略。切勿分享、上传或提交到任何仓库；若怀疑泄露，请立即退出登录使会话失效。
> - **合规义务。** 使用者应自行确保其使用方式符合所在地区法律法规及豆包/豆包工作的用户协议。因违法违规使用产生的一切责任与本项目无关。
> - **无任何担保。** 本项目按「原样」提供，不对可用性、稳定性、安全性作任何明示或默示担保。
> - 如权利方认为本项目内容不当，请通过 Issue 联系，将及时处理。

把豆包工作客户端背后的模型（DeepSeek / GLM / Qwen / Kimi / 豆包等）逆向成 **OpenAI 兼容接口**，可直接接入 ChatBox、沉浸式翻译、各类 Agent 框架。登录态既可取自「豆包工作」，也可取自「豆包」客户端（见下文「豆包与豆包工作」）。

## 脱敏包使用说明

分享包已移除真实登录 Cookie 与设备标识。首次使用只需**一键获取**：

1. 登录豆包工作（或豆包）客户端
2. 运行 `python setup_auth.py`（可加 `--test` 自带一条测试消息验证）——它会**自动检测**已安装/运行的客户端（两个都装了只问一行，回车取默认；也可直接写 `python setup_auth.py doubao` / `doubaowork`），导出 Cookie 并从客户端请求中提取 `device_id` / `web_id` / `tea_uuid` / `fp` 等参数，生成 `cookies.json` + `config.json`
3. `config.example.json` / `cookies.example.json` 仅为结构示例，正常无需手填

## 豆包与豆包工作

两者是**同一套 Samantha（Chromium 147）外壳 + 同一份前端代码 + 同一后端 `www.doubao.com`**，都只靠登录 Cookie 鉴权，提取原理完全一致（CDP 导出 Cookie + 读取聊天页请求参数）。差异仅在 `clients.py` 这张表里：

| 项 | 豆包工作 | 豆包 |
| --- | --- | --- |
| 进程 / 安装目录 | `DoubaoWork.exe` / `%LOCALAPPDATA%\DoubaoWork` | `Doubao.exe` / `%LOCALAPPDATA%\Doubao` |
| 聊天页（CDP 定位用） | `chrome://doubaowork-chat/` | `chrome://doubao-chat/` |
| 公共参数 `aid` | `1044603` | `582478` |
| UA 产品标识 | `SamanthaDoubaoWork/<版本>` | `SamanthaDoubao/<版本>` |
| 默认 CDP 端口 | `9223` | `9224`（与豆包工作错开，可同时开调试） |
| 前端日志兜底 | 有 `saman_frontend_*.log` | 无（只能靠 CDP 读页面请求） |

```powershell
python setup_auth.py              # 自动检测；两个都装了只问一行：提取哪个客户端？1 豆包工作  2 豆包
python setup_auth.py doubao       # 直接提取「豆包」
python setup_auth.py doubaowork   # 直接提取「豆包工作」
```

- `config.json` 里的 `client` 字段记录凭据来自哪个客户端，`doubao_client.py` 据此使用对应的 `aid` / UA；老配置没有该字段时按豆包工作处理
- 切换客户端时，原 `cookies.json` / `config.json` 会自动备份为 `cookies_backup.json` / `config_backup.json`
- 非默认安装位置：设置环境变量 `DOUBAOWORK_EXE` / `DOUBAO_EXE` 指向 exe
- 豆包已实测可用（提取、对话、签到状态均正常）；`models.json` 是按豆包工作逆向的 14 个模型，豆包账号下是否都可用未逐个验证，详见 [docs/2611/30豆包与豆包工作差异及双客户端提取.md](docs/2611/30豆包与豆包工作差异及双客户端提取.md)

## 快速开始

```powershell
cd <本项目目录>
pip install -r requirements.txt
python app.py            # 监听 0.0.0.0:8000，被占用自动顺延到 8001、8002…（以启动时打印的端口为准）
python app.py 8080       # 指定端口（被占用则直接报错，也可用环境变量 PORT）
```

调用示例：

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4.1-flash","messages":[{"role":"user","content":"你好"}]}'
```

- 模型列表：`GET /v1/models`（14 个模型，ID 见 `models.json`，如 `glm-5.3-flash`、`qwen4-max`、`kimi-k3`）
- 支持 `stream: true` 流式输出
- 推理强度：`reasoning_effort`（low/medium/high）或 `reasoning_level`（3-8，默认 5=高）
- 可选鉴权：设置环境变量 `DOUBAO2API_KEY`，请求带 `Authorization: Bearer <key>`

## Linux 部署

凭据（`cookies.json` + `config.json`）**只能在已登录豆包工作客户端的 Windows 上用 `setup_auth.py` 生成**，再拷到 Linux；Linux 上运行 `bash install_linux.sh` 即可装好环境并自检。完整步骤（仅本机监听启动、冒烟测试、systemd 常驻、刷新登录态、老系统 Python 方案）见 [docs/Linux部署.md](docs/Linux部署.md)。

## 多轮对话

- 默认无状态：多条 messages 自动拼成上下文，每次走上游新会话
- 复用上游会话：请求头 `X-Conversation-Id: <id>` 或请求体 `"conversation_id": "<id>"`（首次响应会返回该字段），此时只发最后一条 user 消息

## 限流兜底与通知

豆包风控可能对某套登录态返回 `710022004 rate limited`（要求图形验证码）。此时接口返回 **HTTP 429**（不再是 200 + 空内容）。在手写的 `settings.json`（模板 `settings.example.json`）里配置备用凭据（`fallbacks`）后会自动切换，并可经 Gotify 通知；备用凭据用 `python setup_auth.py <客户端> --out accounts/<名字>` 生成，不会动主凭据。解除限流：在登录同一账号的豆包客户端里发一条消息，弹出图形验证码后手动通过，再 `POST /admin/reload` 清除冷却。`config.json` / `cookies.json` 由脚本生成、`settings.json` 手写，脚本不会改后者。配置、备用凭据目录与通知说明见 [docs/2612/02双凭据兜底与Gotify通知.md](docs/2612/02双凭据兜底与Gotify通知.md)。

## 每日签到（+200 额度）

活动页「每日签到」已逆向（`setup_auth.py` 生成登录态后可用）：

```powershell
python checkin.py                   # 只查今日状态：是否已签 / 连签天数 / 累计额度
python checkin.py --claim           # 没签就领取：脚本自己给请求签名（a_bogus）后直接发，不开浏览器；已签自动跳过（2026-12-09 已在线验证能签上，见下方「签名」）
python checkin.py --claim --browser # 没签就用真实 Chrome 在官方活动页里点一次（2026-12-06 实测能签上，已验证的兜底）；已签自动跳过，不启动浏览器
python checkin.py --remind --notify # 只读：今天还没签到就经 Gotify 推送提醒（没装 Chrome 的机器上做兜底用）
python checkin.py --claim --notify  # 同上；最终失败（含登录态失效）时经 Gotify 通知（settings.json 的 notify.gotify）
python checkin.py --claim --notify-ok  # 由脚本领取成功时也推送一条（观察自动签到是否生效用）
python checkin.py --claim --folder accounts/<名字>/  # 签另一个账号（备用凭据目录），默认签主账号
```

领取只试一次、不重试（失败的尝试可能让账号被短暂锁定，重试只会把锁续上）；领取接口报错后会再核对一次状态，真签上了按成功处理；失败时打印服务端返回和 `x-tt-logid`。`--no-token` 让签名领取不带 `msToken`（对照实验用）。

接口：查状态 `POST /alice/ug/campaign/v3/detail/`；领取 `POST /alice/ug/campaign/landing/checkin`，请求体 `{"scene": "pc_incentive_task_mvp_v3"}`（官方活动页「立即签到」按钮发的）。奖励金额以服务端返回为准（活动文案称周一翻倍）。

**签名（2026-12-06 查明）**：官方页面的领取请求会被字节安全 SDK 自动加上 `msToken` 和 `a_bogus` 两个查询参数。不带签名直接发请求，领取接口一直返回 `710010702 系统错误`，而在真实 Chrome 里打开官方活动页点一次「立即签到」（同一份登录态）当场签上——根因是缺签名，不是服务端故障，也不是版本号 / 请求体 / 头的问题。`a_bogus` 的算法与抖音网页版是同一套，已在 `abogus.py` 里用纯 Python 实现，并与页面真实签名逐字段核对一致，所以 `--claim` 不开浏览器自己签名，服务器上也能跑。**服务端认脚本算的签名（2026-12-09 已在线验证）**：已签到的账号对任何请求都直接回幂等成功、不校验签名，只能在未签到的账号上验证；在两个未签到的账号上各验证了一次，用的是默认的匿名 `msToken`，详见 [docs/2612/09脚本签名在线验证.md](docs/2612/09脚本签名在线验证.md)；`--browser`（需要本机装有 Google Chrome 和 playwright：`pip install playwright`，用本机 Chrome；有头运行会弹出窗口约 20–30 秒）是已验证的兜底，只能放在装了 Chrome 的电脑上。另外，失败的领取尝试似乎会让账号被短暂锁定（约几十分钟到一两小时，期间连官方点击也失败，未完全证实），所以不要重试或高频运行。过程见 [docs/2612/04签到失败排查与重试通知.md](docs/2612/04签到失败排查与重试通知.md)、[docs/2612/06真实浏览器签到.md](docs/2612/06真实浏览器签到.md)、[docs/2612/07脚本签名a_bogus.md](docs/2612/07脚本签名a_bogus.md)。

自动签到示例（Windows 计划任务，每天 09:05 一次，用已验证的浏览器方式；已签到的只查状态就跳过，不会弹浏览器）：

```powershell
schtasks /Create /TN "DoubaoWorkCheckin" /SC DAILY /ST 09:05 /F /TR "\"<python路径>\" \"<本项目目录>\checkin.py\" --claim --browser"
```

Linux 服务器的 crontab 示例（00:10 脚本签名直发一次；21:05 还没签到就推送提醒，只读，不发领取请求）：

```bash
10 0 * * * cd <项目目录> && <python路径> checkin.py --claim --notify-ok >> checkin.log 2>&1
5 21 * * * cd <项目目录> && <python路径> checkin.py --remind --notify >> checkin.log 2>&1
```

## 登录态刷新

Cookie 有效期约 2 个月。失效时（接口报 401/登录错误）：

1. 保持对应客户端（豆包工作或豆包）登录状态
2. 运行 `python refresh_auth.py`（无参数，自动沿用 `config.json` 里记录的客户端；会自动确保该客户端以 CDP 启动并导出 Cookie，同时把客户端当前的 `pc_version` / `runtime_version` 等版本参数同步进 `config.json`）。想换客户端用 `python setup_auth.py [doubao|doubaowork]`，因为设备参数也要一起换。备用凭据（`accounts/<名字>/`）用 `python refresh_auth.py --out accounts/<名字>` 刷新
3. 调用 `POST /admin/reload` 热加载，或重启服务

## 逆向要点

- 入口接口：`POST https://www.doubao.com/chat/completion`（SSE）
- 鉴权仅依赖 Cookie（`sessionid` 等）；`a_bogus`、`msToken` 经消融实验验证可省略
- 通用查询参数（aid、device_id、web_id 以及随客户端升级的 `pc_version` / `runtime_version` / `sec_ch_ua` 等）在 `config.json`，`refresh_auth.py` 会从客户端同步
- 请求保真度：传输层用 `curl_cffi` 复刻真实客户端的 TLS / HTTP2 指纹（`config.json` 的 `impersonate`，缺省 `chrome146`），请求头集合与线上顺序、查询参数顺序、请求体字段、Cookie 范围均已对齐真实客户端；`a_bogus` / `msToken` 不带。实测数据与仍补不全的部分（出口 IP、签名、后台流量）见 [docs/2612/02请求保真度研究.md](docs/2612/02请求保真度研究.md)
- 模型通过请求体 `model_item_key` 切换；响应中 `CHUNK_DELTA` 与 `STREAM_CHUNK` 的 `text_block` 片段按时间顺序拼接即为完整正文
- Agent 模式的本地工具调用（sandbox/本地文件）不在本服务范围内，本服务只做纯对话补全

工具脚本：`capture.py`（CDP 全量抓包）、`eval.py`（对客户端页面执行 JS）、`test_api.py`（端到端测试，端口不是 8000 时 `python test_api.py <端口>`）、`test_failover.py`（离线测试：本地假上游验证限流 → 429 / 自动换号 / 冷却 / 通知，不需要凭据）。
详细记录见 `docs/2611/26豆包工作2API逆向.md`。

> 注意：`cookies.json` 含登录凭据，切勿外传或提交 Git（已在 .gitignore 中忽略）。
