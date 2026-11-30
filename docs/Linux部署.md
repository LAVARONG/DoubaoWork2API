# Linux 部署与测试

> 适用：在 Linux 上长期运行 2API（建议仅本机 / 内网使用）。
>
> **关键限制：登录凭据（`cookies.json` + `config.json`）只能在「已登录豆包工作 / 豆包客户端的 Windows」上生成，Linux 上无法获取。**
> 因此流程是：Windows 生成凭据 → 拷到 Linux → 在 Linux 装环境、启动、测试。

## 0. 前提

- Linux x86_64，Python **≥ 3.10**（代码使用了 `str | None` 注解，3.9 及以下导入即报错；老系统方案见第 3 节末尾）。
- 服务器能访问 `www.doubao.com`（国内网络直连即可，无需代理）。
- 一台已登录豆包工作（或豆包）客户端的 Windows（仅用于生成 / 刷新凭据）。

## 1. 在 Windows 上生成凭据

保持客户端已登录并打开任意对话页（设备参数要从聊天页的请求里提取），在项目目录运行：

```powershell
python setup_auth.py              # 自动检测客户端；两个都装了只问一行
python setup_auth.py doubaowork   # 或直接指定：doubaowork（豆包工作）/ doubao（豆包）
```

脚本经 CDP 导出 Cookie、提取设备参数，生成 `cookies.json` 与 `config.json`（所选客户端没开调试端口时会自动重启该客户端）。`config.json` 里的 `client` 字段记录了凭据来源，Linux 上的服务据此使用对应的请求参数。

> 这两个文件等同于登录凭据：只走加密通道（scp / sftp）传输，不要提交 Git、不要发给他人。仓库已在 `.gitignore` 中忽略它们。

## 2. 拷到 Linux

先把项目放到 Linux 上（`git clone` 或拷贝源码均可），再把凭据拷进项目目录：

```powershell
scp cookies.json config.json user@host:/path/to/doubao2api/
```

## 3. 安装

```bash
cd /path/to/doubao2api
bash install_linux.sh
```

脚本依次：选 Python ≥ 3.10 → 建 `.venv` → 装依赖 → 检查凭据（缺文件会提示回到第 1 步）→ 自检导入（打印模型数与 Cookie 数）。可重复执行；不会生成凭据、不会启动服务、不改系统配置。

- 指定 Python：`PYTHON=/path/to/python3.12 bash install_linux.sh`
- 国内网络加速：`PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple bash install_linux.sh`
- Debian / Ubuntu 报 `ensurepip is not available`：先 `apt install python3-venv`。

**老系统（系统 Python < 3.10，如 CentOS 7）**：用 [python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases) 提供一份独立 Python，不动系统 Python。下载最新发布里的 `cpython-3.12.*-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`（约 30 MB，需 glibc ≥ 2.17；该运行时在 CentOS 7 上实测可运行本项目），并按发布页的 `SHA256SUMS` 校验。GitHub 不通时可从镜像下载同名文件（如 `https://registry.npmmirror.com/-/binary/python-build-standalone/`）。然后：

```bash
tar -xzf cpython-3.12.*-install_only_stripped.tar.gz      # 解出 python/ 目录；.venv 依赖它，别删也别移动
PYTHON=$PWD/python/bin/python3 bash install_linux.sh
```

## 4. 启动（仅本机）

```bash
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

`python app.py` 固定监听 `0.0.0.0`，服务器上请用上面的写法限制为仅本机。

## 5. 冒烟测试

另开终端（设置了 key 时每条 curl 加 `-H "Authorization: Bearer <key>"`）：

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/v1/models
curl -s http://127.0.0.1:8000/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4.1-flash","messages":[{"role":"user","content":"1+1等于几？只回复数字"}]}'
curl -N -s http://127.0.0.1:8000/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model":"glm-5.3-flash","stream":true,"messages":[{"role":"user","content":"用一句话介绍深圳"}]}'
```

期望：`/health` 返回 `"status":"ok"`；`/v1/models` 列出 14 个模型；两次对话都返回正文（流式为多段 `data:`，以 `[DONE]` 结束）。
完整端到端用例可运行 `python test_api.py`（它不带鉴权头，测试时不要设置 `DOUBAO2API_KEY`）。

## 6. 鉴权（可选，机器上有其他用户 / 其他服务时建议开启）

设置环境变量 `DOUBAO2API_KEY` 后，除 `/health` 外的接口都要带 `Authorization: Bearer <key>`：

```bash
DOUBAO2API_KEY=换成一串随机字符 .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

常驻运行时把它写进 `.env`（`chmod 600 .env`，已被 `.gitignore` 忽略），由 systemd 的 `EnvironmentFile` 读取，见下一节。

## 7. systemd 常驻（可选）

`/etc/systemd/system/doubao2api.service`（`User` 取项目目录的属主，否则读不了权限为 600 的凭据）：

```ini
[Unit]
Description=DoubaoWork 2API
After=network-online.target
Wants=network-online.target

[Service]
User=<项目目录的属主>
WorkingDirectory=/path/to/doubao2api
EnvironmentFile=-/path/to/doubao2api/.env
ExecStart=/path/to/doubao2api/.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

`.env` 里写一行 `DOUBAO2API_KEY=...`。启用与查看日志：

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now doubao2api
journalctl -u doubao2api -f        # 只有请求行，不含凭据
```

## 8. 刷新登录态

Cookie 有效期约 2 个月，接口报 401 / 登录错误时：

1. Windows 上保持客户端已登录，运行 `python refresh_auth.py`（只刷新 `cookies.json`）。
2. `scp cookies.json user@host:/path/to/doubao2api/` 覆盖 Linux 上的文件。
3. 热加载（或重启服务）：`curl -X POST http://127.0.0.1:8000/admin/reload`（设置了 key 时加鉴权头）。

## 9. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 导入报 `TypeError: unsupported operand type(s) for \|` | Python < 3.10，换用 ≥ 3.10（见第 3 节） |
| 启动报 `cookies.json 缺少 sessionid` | 凭据缺失或无效，回到第 1 步重新生成 |
| 接口 401 / 登录错误 | Cookie 过期，按第 8 节刷新 |
| 担心服务器 IP 触发上游风控 | 服务器 IP 与你平时登录的 IP 不同，理论上可能被风控；国内机房实测可用，但样本有限、海外 IP 未测；使用风险自担（见 README 免责声明） |

## 安全提示

- 示例一律只监听 `127.0.0.1`。若必须对外 / 内网开放，务必设置 `DOUBAO2API_KEY` 并放在带 TLS 的反向代理后，否则任何能访问端口的人都能消耗你的账号额度。
- `cookies.json` / `config.json` 权限保持 600，不要放进镜像、网盘或聊天记录。
