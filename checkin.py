# -*- coding: utf-8 -*-
"""
豆包每日签到（+200 额度，周一以服务端返回为准）自动领取

用法：
  python checkin.py                   # 只查今天签到状态（不领取）
  python checkin.py --claim           # 未签到则自动领取（脚本自己给请求签名后直接发，不开浏览器）；已签到自动跳过
  python checkin.py --claim --browser # 领取改用真实 Chrome 在官方活动页里点「立即签到」（2026-12-06 实测能签上）；
                                      # 需要本机装有 Google Chrome 和 playwright；只点一次，不重试
  python checkin.py --claim --notify  # 同上；最终仍失败（含登录态失效等异常）时经 Gotify 通知
  --notify-ok                         # 由脚本领取成功时也推送一条（观察自动签到是否生效用）
  --folder 目录                       # 签另一个账号：凭据所在子目录（如 accounts/doubaowork/），默认主账号
  --no-token                          # 签名领取时不带 msToken（对照实验用）
  --headless                          # 配合 --browser：无头运行（未验证能签上，默认有头，会弹出窗口约 20 秒）
  --remind                            # 只读检查，今天还没签到就按失败退出（配合 --notify 推送提醒，没装 Chrome 的机器上做兜底用）

接口（2026-12-06 抓官方活动页点「立即签到」的真实请求核实）：
  查状态：POST /alice/ug/campaign/v3/detail/  {"campaign_group_code":"pc_incentive_task_mvp_v3"}
          -> data.tasks[campaign_code=daily_signin].daily_checkin
  领签到：POST /alice/ug/campaign/landing/checkin  {"scene":"pc_incentive_task_mvp_v3"}
          -> data.checked_in / continuous_days / reward_status / idempotent（已签到再调是幂等的，不会重复发）
  页面发出的请求会被字节安全 SDK（bdms.js）自动加上两个查询参数 msToken 和 a_bogus。

排错记录（2026-12-04 ~ 12-06）：
  不带签名直接发请求，领取接口一直返回 710010702「系统错误」（约 0.25 秒，像是入口拒绝），官方点击却能成功。
  12-06 用真实 Chrome 打开官方活动页点一次，同一登录态当场签上；页面请求里多出来的正是 msToken / a_bogus，
  版本号、device_id 等差别都不是原因 → 根因是缺少 SDK 签名。a_bogus 的算法与抖音网页版是同一套，
  已在 abogus.py 里用纯 Python 实现，并与页面真实签名逐字段核对一致，所以 --claim 可以不开浏览器。
  服务端是否认脚本算的签名，只能在「还没签到的账号」上验证（已签到的账号对任何请求——包括没签名、签错的——
  都直接回幂等成功，不校验签名）。12-09 已在两个未签账号上各验证一次，都是
  checked_in=true、idempotent=false；用的是默认路径（msToken 取读接口响应头的匿名令牌）。--browser 保留作兜底。
  失败的尝试似乎还会让账号被短暂锁定（官方点击也失败几十分钟到一两个小时，未完全证实），所以领取只试一次、不重试。
详见 docs/2612/04签到失败排查与重试通知.md、06真实浏览器签到.md、07脚本签名a_bogus.md、09脚本签名在线验证.md。

配合计划任务可实现每日自动领取，见 README「每日签到」一节。
登录态失效时先运行 setup_auth.py 或 refresh_auth.py。
"""
import asyncio
import json
import random
import re
import socket
import sys
import time
import uuid
from urllib.parse import quote

from curl_cffi import requests as curl_requests

from abogus import AID as WEB_AID
from abogus import ABogus
from doubao_client import IMPERSONATE, DoubaoClient, DoubaoError, _load_json, load_settings, notify

GROUP = "pc_incentive_task_mvp_v3"
ACTIVITY_URL = "https://www.doubao.com/pc/agent-explore?enter_method=fixed_entry"  # 官方活动页（里面有「立即签到」）
BASE = "https://www.doubao.com/alice/ug/campaign/"
DETAIL_URL = BASE + "v3/detail/"
CHECKIN_URL = BASE + "landing/checkin"
MCS_WEBID_URL = "https://mcs.doubao.com/webid"  # 页面注册 web_id 的接口（配置里没有 web_id 时才用）
TEA_APP_ID = 582478  # 埋点（TEA）的 app_id，注册 web_id 用
OK_CODES = ("0", "200")
# 网页版自己的版本号（活动页请求里的 doubao_pc_version / runtime_version），服务端不校验，网页更新后可用 config.json 的 web_version 覆盖
WEB_VERSION = "5.76.40"


class CheckinError(Exception):
    """签到流程失败（登录态 / 查询 / 领取），消息直接用于日志和通知"""


def load_auth(folder=""):
    """复用聊天侧的客户端身份（UA / 版本 / 设备参数 / Cookie 过滤），避免两处各写死一份而过期，或与 aid 自相矛盾。
    folder：凭据所在子目录（相对项目目录），空 = 主账号"""
    try:
        return DoubaoClient(folder)
    except DoubaoError as e:
        raise CheckinError(str(e))


def make_client(dc):
    """同聊天侧：curl_cffi 复刻 Chrome 的 TLS / HTTP2 指纹 + 浏览器头集合（Cookie 已在头里）。
    头集合对齐官方客户端发给签到相关接口的真实请求（2026-12-04 抓包）：没有 chat 专属的
    x-flow-trace / last-event-id / agw-js-conv，多一个 sec-fetch-storage-access；来源页就是 https://www.doubao.com/"""
    headers = {}
    for k, v in dc._headers().items():
        if k in ("x-flow-trace", "last-event-id", "agw-js-conv"):
            continue
        headers[k] = v
        if k == "sec-fetch-site":
            headers["sec-fetch-storage-access"] = "active"
    session = curl_requests.Session(impersonate=dc.config.get("impersonate", IMPERSONATE), default_headers=False,
                                    headers=headers, timeout=30, proxy=dc.config.get("proxy") or None)
    return session, dc._query_params()


def get_status(client, params):
    """查询每日签到状态，返回 (签到字典, 累计获得额度)"""
    r = client.post(DETAIL_URL, params=params, json={"campaign_group_code": GROUP})
    r.raise_for_status()
    j = r.json()
    if str(j.get("code")) not in OK_CODES:
        raise CheckinError(f"查询失败: code={j.get('code')} msg={j.get('msg') or j.get('message')}")
    data = j.get("data") or {}
    total = (data.get("progress") or {}).get("total_amount")
    for t in data.get("tasks") or []:
        if t.get("campaign_code") == "daily_signin":
            return t.get("daily_checkin") or {}, total
    raise CheckinError("活动详情中未找到每日签到任务（活动可能已结束）")


def print_status(st, total):
    amt = (st.get("reward") or {}).get("reward_amount")
    print(f"今日已签到: {'是' if st.get('checked_in_today') else '否'}"
          f" | 连续签到: {st.get('continuous_days')} 天"
          f" | 累计签到: {st.get('total_days')} 天"
          f" | 上次签到: {st.get('last_checkin_date')}"
          f" | 每日奖励: {amt} 额度"
          f" | 活动累计获得: {total} 额度", flush=True)


def web_session(dc, ua):
    """活动页（网页版）风格的会话：Cookie / TLS 指纹沿用聊天侧的客户端身份，头改成页面 fetch 同源请求的样子
    （agw-js-conv: str、origin / referer 是活动页、sec-fetch-site: same-origin，去掉 chat 专属头）"""
    headers = {k: v for k, v in dc._headers().items() if k not in ("x-flow-trace", "last-event-id", "content-length")}
    headers.update({"agw-js-conv": "str", "user-agent": ua, "referer": ACTIVITY_URL,
                    "origin": "https://www.doubao.com", "sec-fetch-site": "same-origin"})
    return curl_requests.Session(impersonate=dc.config.get("impersonate", IMPERSONATE), default_headers=False,
                                 headers=headers, timeout=30, proxy=dc.config.get("proxy") or None)


def web_id_of(session, dc, ua):
    """活动页请求里的 web_id / tea_uuid（同值）：优先用配置里客户端自己的（设备身份稳定），没有就像页面一样向 mcs 注册一个"""
    web_id = str(dc.config.get("web_id") or "")
    if web_id:
        return web_id
    body = {"app_id": TEA_APP_ID, "url": ACTIVITY_URL, "user_agent": ua, "referer": "", "user_unique_id": ""}
    r = session.post(MCS_WEBID_URL, data=json.dumps(body, separators=(",", ":")))
    web_id = str(r.json().get("web_id") or "")
    if not web_id:
        raise CheckinError(f"注册 web_id 失败: {r.text[:100]}")
    return web_id


def signed_claim(dc, use_token=True):
    """脚本自己给领取请求算 a_bogus 签名后直接发，不开浏览器。请求复刻真实 Chrome 在官方活动页点「立即签到」发出的那个
    （2026-12-06 抓包）：查询参数的名称与顺序、web_id / tea_uuid 同值、请求体 {"scene": …}、agw-js-conv: str。
    msToken 取读接口响应头 x-ms-token 给的（页面的 SDK 也是沿用服务端刷新的令牌），use_token=False 则不带。
    签名算法见 abogus.py（与页面真实签名逐字段核对一致）；服务端是否认脚本算的签名只能在「未签到的账号」上验证。
    只发一次、不重试（失败的尝试可能让账号被短暂锁定）；成功返回领取响应的 data，失败抛 CheckinError"""
    ua = dc._headers()["user-agent"] + " SamanExplorer"  # 活动页在客户端里的 UA，签名里也要用同一个

    def enc(v):  # 同 JS 的 encodeURIComponent，签名和实际发送的查询串必须一字不差
        return quote(v, safe="-_.!~*'()")

    with web_session(dc, ua) as s:
        web_id = web_id_of(s, dc, ua)
        ver = str(dc.config.get("web_version", WEB_VERSION))
        params = [
            ("version_code", str(dc.config.get("version_code", "20800"))), ("language", "zh"), ("device_platform", "web"),
            ("doubao_device_platform", "web"), ("aid", str(WEB_AID)), ("os", ""), ("real_aid", str(WEB_AID)),
            ("pkg_type", "release_version"), ("device_id", ""), ("pc_version", str(dc.config.get("pc_version", "2.38.7"))),
            ("doubao_pc_version", ver), ("web_id", web_id), ("tea_uuid", web_id), ("region", ""), ("sys_region", ""),
            ("samantha_web", "1"), ("web_platform", "desktop"), ("use-olympus-account", "1"),
            ("web_tab_id", str(uuid.uuid4())), ("runtime_version", ver), ("runtime", "web"),
        ]
        query = "&".join(f"{k}={enc(v)}" for k, v in params)
        ms_token = ""
        if use_token:  # 页面打开时会先查活动详情；响应头带服务端刷新的 msToken
            r = s.post(DETAIL_URL + "?" + query, data=json.dumps({"campaign_group_code": GROUP}, separators=(",", ":")))
            ms_token = r.headers.get("x-ms-token", "")
            time.sleep(random.uniform(2.0, 4.0))  # 真人从页面打开到点击总要几秒
        if ms_token:
            query += f"&msToken={enc(ms_token)}"
        body = json.dumps({"scene": GROUP}, separators=(",", ":"))
        a_bogus = ABogus(ua).get_value(query, body=body)
        try:
            t0 = time.monotonic()
            r = s.post(f"{CHECKIN_URL}?{query}&a_bogus={enc(a_bogus)}", data=body)
            cost = int((time.monotonic() - t0) * 1000)
            j = r.json()
        except Exception as e:  # 网络中断 / 响应不是 JSON 也算一次失败
            raise CheckinError(f"领取请求异常: {e}")
    data = j.get("data") or {}
    if str(j.get("code")) in OK_CODES and data.get("checked_in"):
        return data
    # 耗时用来区分失败层级：约 0.25 秒是网关直接拒绝（验签没过），0.7 秒以上才是走到了业务层
    raise CheckinError(f"领取失败（脚本签名）: {json.dumps(j, ensure_ascii=False)[:200]} HTTP {r.status_code} {cost}ms "
                       f"logid={r.headers.get('x-tt-logid', '')} msToken={f'{len(ms_token)}位' if ms_token else '无'}")


def browser_claim(dc, headless=False, url=ACTIVITY_URL):
    """用真实 Chrome 在官方活动页里点一次「立即签到」。请求由页面自带的安全 SDK 签名（msToken / a_bogus），
    这是脚本直接发请求做不到的（12-06 实测：同一登录态，直接发请求一直失败，浏览器里点一次当场签上）。
    只点一次、不重试（失败的尝试可能让账号被短暂锁定）；成功返回领取响应的 data，失败抛 CheckinError。
    需要本机装有 Google Chrome 和 playwright（用本机 Chrome，不用另外下载浏览器）。url 仅供离线测试替换"""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise CheckinError("缺少 playwright：请先 pip install playwright（用本机已装的 Chrome，不用再下载浏览器）")
    now = time.time()
    cookies = [{"name": c["name"], "value": c["value"], "domain": c["domain"], "path": c.get("path") or "/",
                "httpOnly": bool(c.get("httpOnly")), "secure": bool(c.get("secure")),
                "expires": float(c["expires"]) if c.get("expires", -1) > 0 else -1}
               for c in _load_json(dc.folder + "cookies.json", []) if not 0 < c.get("expires", -1) < now]
    ua = dc._headers()["user-agent"]  # 带着真实客户端的版本号；其中 Chrome 大版本下面按本机浏览器对齐
    result = {}

    def on_response(resp):
        if "/alice/ug/campaign/landing/checkin" in resp.url:
            try:
                result["json"] = resp.json()
            except Exception as e:
                result["json"] = {"code": "响应不是 JSON", "msg": str(e)}
            result["logid"] = resp.headers.get("x-tt-logid", "")

    try:
        with sync_playwright() as pw:
            # 去掉「自动化受控」标记（navigator.webdriver），其余保持真实 Chrome 的默认行为
            browser = pw.chromium.launch(channel="chrome", headless=headless,
                                         args=["--disable-blink-features=AutomationControlled"],
                                         ignore_default_args=["--enable-automation"])
            try:
                # UA 里的 Chrome 大版本必须和真实浏览器（以及它发的 sec-ch-ua）一致，否则指纹自相矛盾
                ua = re.sub(r"Chrome/\d+\.0\.0\.0", f"Chrome/{browser.version.split('.')[0]}.0.0.0", ua)
                if "SamanExplorer" not in ua:
                    ua += " SamanExplorer"
                ctx = browser.new_context(user_agent=ua, viewport={"width": 1280, "height": 900}, locale="zh-CN")
                ctx.add_cookies(cookies)
                page = ctx.new_page()
                page.on("response", on_response)
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                btn = page.get_by_text("立即签到").first
                try:
                    btn.wait_for(state="visible", timeout=30000)
                except PlaywrightTimeout:
                    raise CheckinError("活动页上 30 秒内没有出现「立即签到」按钮（今天已签 / 登录态失效 / 页面改版）")
                page.wait_for_timeout(random.randint(5000, 8000))  # 等安全 SDK 就绪；真人也会先看一会儿再点
                btn.click()
                print("已在活动页点击「立即签到」，等待响应…", flush=True)
                for _ in range(40):  # 最多等 20 秒
                    if result:
                        break
                    page.wait_for_timeout(500)
            finally:
                browser.close()
    except PlaywrightError as e:
        raise CheckinError(f"浏览器操作失败: {str(e).splitlines()[0]}（需要本机装有 Google Chrome，且页面能正常打开）")
    j = result.get("json")
    if j is None:
        raise CheckinError("点击后 20 秒内没有收到领取响应（页面没发出请求？）")
    data = j.get("data") or {}
    if str(j.get("code")) in OK_CODES and data.get("checked_in"):
        return data
    raise CheckinError(f"领取失败（浏览器点击）: {json.dumps(j, ensure_ascii=False)[:200]} logid={result.get('logid', '')}")


def run(do_claim, folder="", browser=False, headless=False, remind=False, use_token=True):
    """返回本次由脚本领取成功的 data；只读 / 已签到 / 无需领取返回 None"""
    dc = load_auth(folder)
    client, params = make_client(dc)
    with client:
        st, total = get_status(client, params)
        print_status(st, total)
        if not do_claim:
            print("（只读模式：加 --claim 可自动领取）")
            if remind and not st.get("checked_in_today"):
                raise CheckinError("今天还没签到")
            return None
        if st.get("checked_in_today"):
            print("今天已领取过，跳过（重复调用服务端也是幂等的）")
            return None
        try:
            data = browser_claim(dc, headless) if browser else signed_claim(dc, use_token)
        except CheckinError:
            # 领取接口报错不代表没成功：再核对一次状态，真的签上了就按成功处理
            st, total = get_status(client, params)
            if st.get("checked_in_today"):
                print("领取接口报错，但状态显示今天已签到，按成功处理")
                print_status(st, total)
                return None
            raise
        print(f"签到成功！连续 {data.get('continuous_days')} 天"
              f"（reward_status={data.get('reward_status')}, idempotent={data.get('idempotent')}）")
        st, total = get_status(client, params)
        print_status(st, total)
        return data


def main():
    args = sys.argv[1:]
    # 领取只试一次、不重试：失败的尝试可能让账号的签到被服务端短暂锁定，重试只会把锁续上
    folder = args[args.index("--folder") + 1] if "--folder" in args else ""
    browser, remind = "--browser" in args, "--remind" in args
    where = f"{socket.gethostname()} {time.strftime('%F %T')}" + (f" [{folder}]" if folder else "")
    try:
        data = run("--claim" in args, folder, browser, "--headless" in args, remind, "--no-token" not in args)
    except Exception as e:  # CheckinError、网络 / HTTP 异常（含 Cookie 失效返回 401）统一处理，保证能通知
        msg = e if isinstance(e, CheckinError) else f"{type(e).__name__}: {e}"
        print(f"签到失败: {msg}", flush=True)
        if "--notify" in args:
            if remind:
                title, hint = "豆包今天还没签到", "电脑上的自动签到可能没跑成功（电脑没开 / 浏览器出错），请手动点一下豆包客户端的签到卡片"
            elif browser:
                title, hint = "豆包签到失败", "浏览器自动签到失败，请在豆包客户端手动点一下签到卡片；如果也提示失败，过 1～2 小时再点"
            else:
                title, hint = "豆包签到失败", "请在豆包客户端手动点一下签到卡片；如果提示失败，过 1～2 小时再点（脚本的失败尝试会让账号被短暂锁定）"
            asyncio.run(notify(load_settings(), title, f"{where}\n{hint}\n{msg}", 7))
        return 1
    if data and "--notify-ok" in args:
        asyncio.run(notify(load_settings(), "豆包签到成功",
                           f"{where}\n{'浏览器点击' if browser else '脚本签名直发'}领取成功，连续 {data.get('continuous_days')} 天", 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
