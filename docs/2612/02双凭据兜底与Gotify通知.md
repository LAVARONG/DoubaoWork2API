# 多凭据兜底 + Gotify 故障通知（2026-12-02）

## 背景

2026-12-02 2API 对调用方返回 `HTTP 200` 但内容为空：豆包风控对当前登录态返回 `STREAM_ERROR`（`710022004 rate limited`，要求图形验证码）。
排查结论：风控绑定在「某一套设备 / 会话」上（同一份凭据换出口 IP 也同样被限，而另一套「豆包工作」凭据当时正常），请求量很低，不是调用量问题。
所以做三件事：限流按 429 返回（已完成，见 changelog）、**多凭据自动兜底**、**限流时 Gotify 通知**。

> 当天最初还加过「回传响应头 `x-ms-token` 作为 `msToken`」，后来抓包确认真实客户端并不这样做，已撤回，详见 [02请求保真度研究.md](02请求保真度研究.md)。

## 文件分工

| 文件 | 谁写 | 内容 | 进 Git |
|---|---|---|---|
| `config.json` + `cookies.json`（项目根目录 = 主凭据；`accounts/<名字>/` = 备用凭据） | **脚本生成**（`setup_auth.py` / `refresh_auth.py`） | 一个账号一套：登录 Cookie、设备参数、客户端版本 | 否 |
| `settings.json` | **手写** | 备用凭据名单、限流冷却、通知渠道 | 否（含 token），模板见 `settings.example.json` |

脚本只改凭据文件、**从不碰 `settings.json`**，所以刷新登录态时可以把 `config.json` + `cookies.json` 整份拷到服务器，不会丢兜底与通知设置。

```
项目目录/
├─ config.json / cookies.json          # 主凭据（脚本生成）
├─ settings.json                       # 兜底与通知设置（手写）
└─ accounts/
   └─ doubaowork/                      # 备用凭据，目录名要和 fallbacks 里的一致
      ├─ config.json
      └─ cookies.json
```

`accounts/`、`settings.json` 都已在 `.gitignore` 中忽略。主凭据名固定为 `main`，备用凭据不要取这个名字。

## settings.json

```json
{
  "fallbacks": ["doubaowork"],
  "cooldown": 60,
  "notify": {
    "interval": 1800,
    "gotify": { "url": "https://<你的 Gotify 地址>/message", "token": "<应用 token>" }
  }
}
```

| 键 | 默认 | 说明 |
|---|---|---|
| `fallbacks` | `[]` | 备用凭据名单（即 `accounts/` 下的目录名），按顺序兜底 |
| `cooldown` | `60` | 凭据被限流后的冷却秒数 |
| `notify.interval` | `1800` | 同类通知的最小间隔秒数（避免调用方重试时刷屏） |
| `notify.gotify.url` | 空 | Gotify 完整消息地址（含 `/message`），与运维体系 `GOTIFY_URL` 同一通道 |
| `notify.gotify.token` | 空 | Gotify 应用 token（以 `X-Gotify-Key` 头发送）；`url` / `token` 任一为空则不通知 |

没有这个文件时：只用主凭据、不通知。文件含 token，服务器上权限保持 `600` / `640`。通知渠道以后要加邮件等，在 `notify` 下加同级配置即可。

## 行为

| 场景 | 行为 |
|---|---|
| 主凭据被限流（429） | 自动改用备用凭据完成本次请求；主凭据进入冷却（默认 60 秒），冷却内不再访问上游，避免在被风控时继续猛打 |
| 冷却结束 | 下一次请求先用主凭据探一次，仍被限流则再冷却 |
| 所有凭据都被限流 / 在冷却中 | 返回 HTTP 429（流式在出正文前同样返回 429），不访问上游（冷却中） |
| 续聊（带 `conversation_id`） | 会话属于具体账号，只用创建它的凭据，不换号；该凭据冷却中则直接 429。归属只存内存，重启后落回主凭据 |
| 手动 `POST /admin/reload` | 重新加载凭据和 `settings.json`，并**清除所有冷却**——在豆包客户端过完图形验证码后用它立即恢复 |
| 备用凭据加载失败 | 只打日志并跳过，不影响服务启动 |
| 上游返回非限流错误（如 HTTP 500） | 原样报错（502），不换号 |

通知分两级：单个凭据被限流但已换号成功（优先级 5）；所有凭据都被限流、接口已对调用方返回 429（优先级 8）。

## 新增 / 刷新备用凭据

在已登录对应客户端的 Windows 上，**写到子目录，不会动主凭据**：

```powershell
python setup_auth.py doubaowork --out accounts/doubaowork   # 新增（客户端：doubao / doubaowork）
python refresh_auth.py --out accounts/doubaowork            # 刷新：Cookie 约 2 个月过期，到期前同样方式
```

然后：

1. 把 `accounts/<名字>/` 里的 `config.json` + `cookies.json` 拷到服务器的同名目录（权限 `640`，属主同项目目录，保证服务用户可读）。
2. 新增时，把名字加进服务器 `settings.json` 的 `fallbacks`。
3. `POST /admin/reload` 热加载。

## 验证通知通道

在服务器项目目录执行（会发一条低优先级测试消息；失败原因会打印出来）：

```bash
.venv/bin/python -c "import asyncio, doubao_client as d; asyncio.run(d.notify(d.load_settings(), 'doubao2api 通知测试', '通道自检，无需处理', 3))"
```

日志里的关键行（`journalctl -u doubao2api`）：`[上游错误]`（上游返回限流）、`[凭据] main 被风控限流，冷却 N 秒`、`[凭据] main 被限流，本次改用 xxx`、`[通知] 已推送` / `[通知失败]`。

## 离线测试

`python test_failover.py`：本地起一个假上游和假 Gotify，不需要登录凭据、不访问外网，覆盖：正常、限流换号、冷却、续聊归属、reload 清冷却、全部限流 429、上游 500 → 502、无 `settings.json`、连接失败、中途卡死超时，以及请求确实带浏览器头集合、不带 `msToken` / `a_bogus`。改动传输层或兜底逻辑后先跑它。

## 已知限制

- 备用凭据的账号 / 客户端不同，可用模型可能不同：切换后请求的模型若备用账号没有，会返回上游错误（502）。
- 冷却是进程内状态，重启即清零。
- 目前只实现 Gotify；邮件通知需要时在 `doubao_client.notify` 里加分支。
- 「连续无数据超时」由 libcurl 低速检测实现，实际是 `timeout` + 至多约 6 秒才中止（速度按最近约 5 秒滑动平均）。
- 限流的根因（风控触发规则）看不到，这套机制是「降低影响 + 及时知道」，不能保证不再出现图形验证码。
