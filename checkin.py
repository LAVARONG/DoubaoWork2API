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
import pathlib
import sys
import uuid

import httpx

BASE = pathlib.Path(__file__).parent
GROUP = "pc_incentive_task_mvp_v3"
DETAIL_URL = "https://www.doubao.com/alice/ug/campaign/v3/detail/"
CHECKIN_URL = "https://www.doubao.com/alice/ug/campaign/landing/checkin"


def load_auth():
    cfg = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    raw = json.loads((BASE / "cookies.json").read_text(encoding="utf-8"))
    cookies = {c["name"]: c["value"] for c in raw if "doubao.com" in c.get("domain", "")}
    if not cookies.get("sessionid"):
        raise SystemExit("cookies.json 缺少 sessionid，请先运行 setup_auth.py")
    return cfg, cookies


def make_client(cfg, cookies):
    params = {
        "version_code": "20800", "language": "zh", "device_platform": "web",
        "doubao_device_platform": "desktop", "aid": cfg.get("aid", "1044603"),
        "os": "windows", "real_aid": cfg.get("aid", "1044603"), "pkg_type": "release_version",
        "device_id": cfg.get("device_id", ""), "pc_version": cfg.get("pc_version", "2.38.7"),
        "doubao_pc_version": cfg.get("pc_version", "2.38.7"), "web_id": cfg.get("web_id", ""),
        "tea_uuid": cfg.get("tea_uuid", ""), "region": "CN", "sys_region": "CN",
        "samantha_web": "1", "web_platform": "desktop", "use-olympus-account": "1",
        "web_tab_id": str(uuid.uuid4()), "runtime_version": "3.47.1", "runtime": "web",
        "fp": cfg.get("fp", ""), "channel": "win", "chromium_version": "147.0.7727.149",
        "client_platform": "pc_client", "tz_name": "Asia/Shanghai",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36 SamanthaDoubaoWork/2.38.7",
        "Content-Type": "application/json",
        "Referer": "https://www.doubao.com/pc/agent-explore?enter_method=fixed_entry",
        "Agw-Js-Conv": "str",
    }
    proxy = cfg.get("proxy") or None
    return httpx.Client(cookies=cookies, headers=headers, timeout=30, proxy=proxy), params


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
    cfg, cookies = load_auth()
    client, params = make_client(cfg, cookies)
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
