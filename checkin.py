# -*- coding: utf-8 -*-
"""
豆包工作每日签到（+200 额度，周一以服务端返回为准）自动领取

用法：
  python checkin.py           # 只查今天签到状态（不领取）
  python checkin.py --claim   # 未签到则自动领取；已签到自动跳过（服务端幂等）

接口（逆向自 agent-explore 活动页）：
  查状态：POST /alice/ug/campaign/v3/detail/  {"campaign_group_code":"pc_incentive_task_mvp_v3"}
          -> data.tasks[campaign_code=daily_signin].daily_checkin
  领签到：POST /alice/ug/campaign/landing/checkin {"scene":"pc_incentive_task_mvp_v3"}
          -> data.checked_in / continuous_days / reward_status / idempotent

配合 Windows 计划任务可实现每日自动领取，见 README「每日签到」一节。
登录态失效时先运行 setup_auth.py 或 refresh_auth.py。
"""
import json
import sys

from curl_cffi import requests as curl_requests

from doubao_client import IMPERSONATE, DoubaoClient, DoubaoError

GROUP = "pc_incentive_task_mvp_v3"
DETAIL_URL = "https://www.doubao.com/alice/ug/campaign/v3/detail/"
CHECKIN_URL = "https://www.doubao.com/alice/ug/campaign/landing/checkin"


def load_auth():
    """复用聊天侧的客户端身份（UA / 版本 / 设备参数 / Cookie 过滤），避免两处各写死一份而过期，或与 aid 自相矛盾"""
    try:
        return DoubaoClient()
    except DoubaoError as e:
        raise SystemExit(str(e))


def make_client(dc):
    """同聊天侧：curl_cffi 复刻 Chrome 的 TLS / HTTP2 指纹 + 浏览器头集合（Cookie 已在头里）；
    签到走另一个接口，去掉 chat 专属头，来源页换成活动页"""
    headers = dc._headers()
    for k in ("x-flow-trace", "last-event-id"):
        headers.pop(k)
    headers["referer"] = "https://www.doubao.com/pc/agent-explore?enter_method=fixed_entry"
    headers["agw-js-conv"] = "str"
    session = curl_requests.Session(impersonate=dc.config.get("impersonate", IMPERSONATE), default_headers=False,
                                    headers=headers, timeout=30, proxy=dc.config.get("proxy") or None)
    return session, dc._query_params()


def get_status(client, params):
    """查询每日签到状态，返回 (签到字典, 累计获得额度)"""
    r = client.post(DETAIL_URL, params=params, json={"campaign_group_code": GROUP})
    r.raise_for_status()
    j = r.json()
    if str(j.get("code")) not in ("0", "200"):
        raise SystemExit(f"查询失败: code={j.get('code')} msg={j.get('msg') or j.get('message')}")
    data = j.get("data") or {}
    total = (data.get("progress") or {}).get("total_amount")
    for t in data.get("tasks") or []:
        if t.get("campaign_code") == "daily_signin":
            return t.get("daily_checkin") or {}, total
    raise SystemExit("活动详情中未找到每日签到任务（活动可能已结束）")


def print_status(st, total):
    amt = (st.get("reward") or {}).get("reward_amount")
    print(f"今日已签到: {'是' if st.get('checked_in_today') else '否'}"
          f" | 连续签到: {st.get('continuous_days')} 天"
          f" | 累计签到: {st.get('total_days')} 天"
          f" | 上次签到: {st.get('last_checkin_date')}"
          f" | 每日奖励: {amt} 额度"
          f" | 活动累计获得: {total} 额度")


def main():
    claim = "--claim" in sys.argv
    client, params = make_client(load_auth())
    with client:
        st, total = get_status(client, params)
        print_status(st, total)
        if not claim:
            print("（只读模式：加 --claim 可自动领取）")
            return
        if st.get("checked_in_today"):
            print("今天已领取过，跳过（重复调用服务端也是幂等的）")
            return
        r = client.post(CHECKIN_URL, params=params, json={"scene": GROUP})
        r.raise_for_status()
        j = r.json()
        data = j.get("data") or {}
        if str(j.get("code")) not in ("0", "200") or not data.get("checked_in"):
            print(f"领取失败: {json.dumps(j, ensure_ascii=False)[:500]}")
            sys.exit(1)
        print(f"签到成功！连续 {data.get('continuous_days')} 天"
              f"（reward_status={data.get('reward_status')}, idempotent={data.get('idempotent')}）")
        st, total = get_status(client, params)
        print_status(st, total)


if __name__ == "__main__":
    main()
