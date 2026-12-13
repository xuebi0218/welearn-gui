# -*- coding: utf-8 -*-
r"""关键实验：timelitsec 分布 + 心跳 seconds 到底由谁决定。

跑法：python tools\recon_timelitsec.py
产出：docs\recon\timelit_<stamp>.json
"""
import io
import json
import os
import random
import re
import statistics
import sys
import time

import requests

sys.path.insert(0, "src")
import welearn_gui as wg  # noqa: E402

OUT = "docs/recon"
os.makedirs(OUT, exist_ok=True)
STAMP = time.strftime("%Y%m%d_%H%M%S")
R = {"stamp": STAMP, "timelitsec": [], "hb": []}

cookie = io.open(r"..\tutorial-video\03-构建\cookie_live.txt", encoding="utf-8").read().strip()
s = requests.Session()
s.headers.update(wg._build_headers("https://welearn.sflep.com/student/index.aspx"))
s.headers["Cookie"] = cookie

cid = "2415"
page = s.get(f"https://welearn.sflep.com/student/course_info.aspx?cid={cid}", timeout=25).text
uid = re.search(r'"uid":\s*(\d+)', page).group(1)
classid = re.search(r'"classid":"(.*?)"', page).group(1)

units = wg.welearn_get_units(s, cid, uid) or []
lessons = []
for i, u in enumerate(units):
    for c in (wg.welearn_get_lessons(s, cid, uid, i, classid) or []):
        if c.get("isvisible") != "false":
            lessons.append({"scoid": c["id"], "name": (c.get("name") or "")[:30],
                            "unit": i, "done": c.get("iscomplete"),
                            "learntime": c.get("learntime")})
print(f"共 {len(lessons)} 节")

# ---------- A. timelitsec 分布：抽 12 节只读探测 ----------
sample = lessons[:6] + lessons[len(lessons) // 2: len(lessons) // 2 + 6]
for L in sample:
    r = s.post(wg.AJAX_SCO_URL,
               data={"action": "startsco160928", "cid": cid, "scoid": L["scoid"],
                     "uid": uid, "classid": classid, "tid": -1, "nocache": time.time()},
               headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                         ajax=True), timeout=25)
    try:
        js = json.loads(wg._text(r))
    except Exception:
        js = {}
    L.update(timelitsec=js.get("timelitsec"), useSeconds=js.get("useSeconds"),
             scored=(js.get("configs") or {}).get("isscored"))
    R["timelitsec"].append(L)
    print(f"  {L['name']:<30} timelitsec={L['timelitsec']} useSeconds={L['useSeconds']} {L['done']}")

vals = [x["timelitsec"] for x in R["timelitsec"] if x["timelitsec"]]
if vals:
    print(f"\ntimelitsec 取值 {sorted(set(vals))}  中位数 {statistics.median(vals)}")

# ---------- B. seconds 归谁：同一节连传三种 session_time ----------
target = next((x for x in R["timelitsec"] if (x.get("useSeconds") or 0) < (x.get("timelitsec") or 1800)),
              None)
if not target:
    target = R["timelitsec"][0]
scoid = target["scoid"]
tl = target["timelitsec"]
print(f"\n实验对象：{target['name']} scoid={scoid} timelitsec={tl} use={target['useSeconds']}")

for claim in (5, 5, 300):
    r = s.post(wg.AJAX_SCO_URL,
               data={"action": "keepsco_with_getticket_with_updatecmitime",
                     "uid": uid, "cid": cid, "scoid": scoid,
                     "session_time": claim, "total_time": (target["useSeconds"] or 0) + claim,
                     "timelitsec": tl, "timelimitsec": tl,
                     "endcaltime": "false", "nocache": time.time()},
               headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                         ajax=True), timeout=20)
    txt = wg._text(r)
    R["hb"].append({"claim": claim, "resp": txt})
    print(f"  传 session_time={claim:<4} → {txt.strip()[:120]}")
    time.sleep(5)

# ---------- C. 复读一次 useSeconds，看服务端加了多少 ----------
r = s.post(wg.AJAX_SCO_URL,
           data={"action": "startsco160928", "cid": cid, "scoid": scoid,
                 "uid": uid, "classid": classid, "tid": -1, "nocache": time.time()},
           headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                     ajax=True), timeout=25)
js = json.loads(wg._text(r))
R["after"] = js
print(f"\n三次心跳后 useSeconds: {target['useSeconds']} → {js.get('useSeconds')}"
      f"  （实际墙钟约 15 秒，声明合计 310 秒）")

p = os.path.join(OUT, f"timelit_{STAMP}.json")
io.open(p, "w", encoding="utf-8").write(json.dumps(R, ensure_ascii=False, indent=1))
print("\n原始：", p)
