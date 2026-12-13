# -*- coding: utf-8 -*-
r"""针对性取证：把平台真正能看到的字段全部原样抓下来。

跑法（在 Welearn-Gui 根目录）：
    python tools\recon_antidetect.py

产出：
    docs\recon\raw_<stamp>.json      原始请求/响应全文
    docs\recon\summary_<stamp>.md    人读摘要

只做只读探测 + startsco（不提交完成、不改任何状态）。
"""
import io
import json
import os
import random
import re
import sys
import time

import requests

sys.path.insert(0, "src")
import welearn_gui as wg  # noqa: E402

OUT = "docs/recon"
os.makedirs(OUT, exist_ok=True)
STAMP = time.strftime("%Y%m%d_%H%M%S")
T0 = time.time()
raw = {"stamp": STAMP, "steps": []}


def rec(step, resp_text, note=""):
    raw["steps"].append({
        "step": step,
        "at": round(time.time() - T0, 2),
        "note": note,
        "resp_len": len(resp_text or ""),
        "resp": (resp_text or "")[:20000],
    })
    print(f"[{round(time.time()-T0,1):>6}s] {step:<44} {len(resp_text or ''):>7}B {note}")


# ---------- 1. 会话（显式 Cookie 头，session.cookies 对 ASP.NET 不生效） ----------
CAND = [r"..\tutorial-video\03-构建\cookie_live.txt",
        "tools/cookie.txt"]
cookie = ""
for p in CAND:
    if os.path.exists(p):
        cookie = io.open(p, encoding="utf-8").read().strip()
        if len(cookie) > 100:
            print("cookie 来自", p, len(cookie), "chars")
            break
if not cookie:
    print("没有可用 cookie，先跑 login_cookie.py")
    sys.exit(1)

H = wg._build_headers("https://welearn.sflep.com/student/index.aspx")
UA = H.get("User-Agent", "")
s = requests.Session()
s.headers.update(H)
s.headers["Cookie"] = cookie
rec("session_headers", json.dumps(
    {k: (v[:60] + "…" if len(v) > 60 else v) for k, v in s.headers.items()},
    ensure_ascii=False), "AA")

# ---------- 2. 课程 / 单元 / 课时 ----------
cid = "2415"
r = s.get(f"https://welearn.sflep.com/student/course_info.aspx?cid={cid}", timeout=25)
page = r.text
rec("course_info_page", page[:4000], f"{len(page)}B")
uid = (re.search(r'"uid":\s*(\d+)', page) or [None, ""])[1]
classid = (re.search(r'"classid":"(.*?)"', page) or [None, ""])[1]
print("uid", uid, "classid", classid)

units = wg.welearn_get_units(s, cid, uid) or []
rec("units", json.dumps(units, ensure_ascii=False))

picks = []
for i, u in enumerate(units):
    for c in (wg.welearn_get_lessons(s, cid, uid, i, classid) or []):
        if c.get("isvisible") == "false":
            continue
        if "未" not in (c.get("iscomplete") or ""):
            continue
        picks.append({"scoid": c["id"], "name": c.get("name", "")[:40],
                      "unitidx": i, "iscomplete": c.get("iscomplete"),
                      "learntime": c.get("learntime")})
    if len(picks) >= 2:
        break
rec("picks", json.dumps(picks[:2], ensure_ascii=False))

# ---------- 3. 两道闸门现状 ----------
for act in ("isPausing", "checkNoCaptcha"):
    rr = s.post(wg.AJAX_SCO_URL, data={"action": act, "uid": uid, "nocache": random.random()},
                headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                          ajax=True), timeout=20)
    rec(f"gate_{act}", wg._text(rr))

# ---------- 3.5 StudyCourse 页面里的 ticket ----------
rr = s.get(f"https://welearn.sflep.com/student/StudyCourse.aspx?cid={cid}&scoid=", timeout=25)
sc = rr.text
rec("study_course_page", sc[:3000], f"{len(sc)}B")
mt = re.search(r"var\\s+studyTicket\\s*=\\s*'([^']+)'", sc)
print("页面 ticket:", mt.group(1) if mt else None)
for k in ("studyTicket", "timelitsec", "useSeconds", "scoid"):
    for mm in re.finditer(k + r"[^,;]{0,40}", sc):
        rec("page_var_" + k, mm.group(0)[:80])
        break

# ---------- 4. startsco 完整响应（ticket / timelitsec / useSeconds） ----------
tickets = {}
for p in picks[:2]:
    rr = s.post(wg.AJAX_SCO_URL,
                data={"action": "startsco160928", "cid": cid, "scoid": p["scoid"],
                      "uid": uid, "classid": classid, "tid": -1, "nocache": time.time()},
                headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                          ajax=True), timeout=25)
    txt = wg._text(rr)
    rec(f"startsco_{p['scoid']}", txt)
    m = re.search(r"studyTicket\s*=\s*['\"]?([0-9a-fA-F-]{20,40})", txt)
    tickets[p["scoid"]] = m.group(1) if m else ""
    ts = re.search(r"timelitsec\s*=\s*(\d+)", txt)
    us = re.search(r"useSeconds\s*=\s*(\d+)", txt)
    p["timelitsec"] = int(ts.group(1)) if ts else None
    p["use_seconds_start"] = int(us.group(1)) if us else None
    p["ticket"] = tickets[p["scoid"]]

rec("tickets_compare", json.dumps(
    {"count": len(tickets),
     "same": len(set(v for v in tickets.values() if v)) == 1 and len(tickets) > 1,
     "tickets": tickets}, ensure_ascii=False),
    "两路 ticket 相同 → 单会话互斥")

# ---------- 5. 一次心跳，看服务端授予的秒数 ----------
time.sleep(8)
for p in picks[:2]:
    rr = s.post(wg.AJAX_SCO_URL,
                data={"action": "keepsco_with_getticket_with_updatecmitime",
                      "uid": uid, "cid": cid, "scoid": p["scoid"],
                      "session_time": 8,
                      "total_time": (p.get("use_seconds_start") or 0) + 8,
                      "timelitsec": p.get("timelitsec") or 1080,
                      "timelimitsec": p.get("timelitsec") or 1080,
                      "endcaltime": "false", "nocache": time.time()},
                headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                          ajax=True), timeout=20)
    rec(f"heartbeat_{p['scoid']}", wg._text(rr))

# ---------- 6. 学习统计（服务端记账窗口） ----------
for act in ("getstat", "courseunits"):
    try:
        rr = s.post(wg.AJAX_STUDYSTAT_URL,
                    data={"action": act, "cid": cid, "uid": uid, "classid": classid,
                          "nocache": random.random()},
                    headers=wg._build_headers(
                        f"https://welearn.sflep.com/student/StudyStat.aspx?cid={cid}", ajax=True),
                    timeout=25)
        rec(f"studystat_{act}", wg._text(rr))
    except Exception as e:
        rec(f"studystat_{act}", f"ERR {e}")

# ---------- 输出 ----------
p_raw = os.path.join(OUT, f"raw_{STAMP}.json")
io.open(p_raw, "w", encoding="utf-8").write(json.dumps(raw, ensure_ascii=False, indent=1))
print("\n原始：", p_raw)

lines = [f"# 平台可见面取证 {STAMP}", "",
         f"- UA：`{UA[:90]}`",
         f"- uid={uid} classid={classid} cid={cid}",
         f"- 会话：全程同一 Session、同一 Cookie、同一 IP", "",
         "| 步骤 | 耗时 | 响应字节 | 备注 |", "|---|---|---|---|"]
for st in raw["steps"]:
    lines.append(f"| {st['step']} | {st['at']}s | {st['resp_len']} | {st['note']} |")
lines += ["", "## picks", "```json", json.dumps(picks[:2], ensure_ascii=False, indent=1), "```"]
p_md = os.path.join(OUT, f"summary_{STAMP}.md")
io.open(p_md, "w", encoding="utf-8").write("\n".join(lines))
print("摘要：", p_md)
