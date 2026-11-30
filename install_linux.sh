#!/bin/bash
# DoubaoWork 2API 的 Linux 安装脚本（可重复执行）
#   会做：选 Python >= 3.10 -> 建虚拟环境 .venv -> 装依赖 -> 检查登录凭据 -> 自检导入
#   不会做：生成凭据（cookies.json / config.json 只能在已登录「豆包工作 / 豆包」的 Windows 上生成）、
#           启动服务、修改系统配置
# 用法：
#   bash install_linux.sh
#   PYTHON=/path/to/python3.12 bash install_linux.sh                                 # 指定 Python
#   PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple bash install_linux.sh     # 国内镜像
set -eu

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# 1. 选 Python >= 3.10（代码用了 `str | None` 注解，3.9 及以下导入即报错）
PY=""
for c in "${PYTHON:-python3}" python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    PY="$(command -v "$c")"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "未找到 Python >= 3.10。请先安装，或用 PYTHON=/path/to/python3 指定（老系统方案见 docs/Linux部署.md）" >&2
  exit 1
fi
echo "使用 $("$PY" -V 2>&1)（${PY}）"

# 2. 虚拟环境 + 依赖
if [ ! -x .venv/bin/pip ]; then
  "$PY" -m venv .venv || { echo "创建虚拟环境失败（Debian/Ubuntu 需先 apt install python3-venv）" >&2; exit 1; }
fi
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
echo "依赖已安装"

# 3. 登录凭据：只能在已登录「豆包工作 / 豆包」的 Windows 上生成，这里只检查
if [ ! -f cookies.json ] || [ ! -f config.json ]; then
  cat >&2 <<'EOF'
缺少 cookies.json / config.json（运行环境已装好，凭据需要这样获得）：
  1) 在「已登录豆包工作 / 豆包客户端的 Windows」上运行：python setup_auth.py（两个都装了会让你选）
  2) 把生成的 cookies.json、config.json 拷到本目录（例如 scp cookies.json config.json user@host:<本目录>/）
  3) 重新运行：bash install_linux.sh
EOF
  exit 1
fi
chmod 600 cookies.json config.json

# 4. 自检：导入应用（会读取凭据；缺 sessionid 会报错）
if ! .venv/bin/python -c 'import app; print("自检通过：模型数", len(app.client.models), "| doubao.com Cookie 数", len(app.client.cookies))'; then
  echo "自检失败：cookies.json 缺少 sessionid 或已失效，请在 Windows 上重新生成后覆盖" >&2
  exit 1
fi

cat <<EOF

安装完成。启动（仅本机访问，推荐）：
  cd ${DIR} && .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
另开终端测试：curl -s http://127.0.0.1:8000/health
鉴权、systemd 常驻、测试用例见 docs/Linux部署.md
EOF
