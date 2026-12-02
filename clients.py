# -*- coding: utf-8 -*-
"""
桌面客户端差异表：豆包（Doubao）与豆包工作（DoubaoWork）

两者是同一套 Samantha（Chromium 147）外壳 + 同一份前端代码 + 同一后端 www.doubao.com，
都靠登录 Cookie 鉴权，提取登录态/设备参数的原理完全一致，只有下表这些字段不同。
（注意：与 doubao_client.py 里的 HTTP 客户端 DoubaoClient 无关，这里的“客户端”指桌面应用。）
"""

PROFILES = {
    "doubaowork": {
        "label": "豆包工作",
        "proc": "DoubaoWork",         # 进程名（不含 .exe）
        "dir": "DoubaoWork",          # %LOCALAPPDATA% 下的安装目录
        "env_exe": "DOUBAOWORK_EXE",  # 用此环境变量可覆盖 exe 路径
        "scheme": "doubaowork-chat",  # 聊天页 chrome://<scheme>/，仅用于通过 CDP 定位聊天页（请求的 Referer 是 https://www.doubao.com/）
        "port": 9223,                 # 默认 CDP 端口；两个客户端错开，才能同时开调试
        "aid": "1044603",             # 请求公共参数 aid（前端 setParams 里的常量）
        "ua": "SamanthaDoubaoWork",   # User-Agent 末尾的产品标识
    },
    "doubao": {
        "label": "豆包",
        "proc": "Doubao",
        "dir": "Doubao",
        "env_exe": "DOUBAO_EXE",
        "scheme": "doubao-chat",
        "port": 9224,
        "aid": "582478",
        "ua": "SamanthaDoubao",
    },
}

# 老的 config.json 没有 client 字段，一律按豆包工作处理（向后兼容）
DEFAULT_CLIENT = "doubaowork"
