# -*- coding: utf-8 -*-
"""针对客户课程的单个 ITEM：打印每个请求的原始响应，定位“时长入了、完成状态没入”的原因。"""
import json
import sys

import requests

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()
CID = "294"
SCOID = sys.argv[1] if len(sys.argv) > 1 else "ITEM-33b97262-d311-4e10-ab2f-89472e43ab43"

s = requests.Session()
s.headers.update(wg._build_headers())
for part in COOKIE.split(";"):
    if "=" in part:
        k, v = part.split("=", 1)
        s.cookies.set(k.strip(), v.strip())

ok, _ = wg.welearn_validate_session(s, COOKIE)
assert ok
uid, classid = wg.welearn_get_course_info(s, CID)
ref = f"https://welearn.sflep.com/Student/StudyCourse.aspx?cid={CID}&classid={classid}&sco={SCOID}"


def post(action, **extra):
    data = {"action": action, "uid": uid, "cid": CID, "scoid": SCOID}
    data.update(extra)
    r = s.post(wg.AJAX_SCO_URL, data=data, headers=wg._build_headers(ref), timeout=20)
    return r


print("--- getscoinfo_v7 (before) ---")
r = post("getscoinfo_v7")
print(r.status_code, wg._text(r)[:500])

html = wg._fetch_sco_template(s, wg.welearn_get_sco_addr(s, CID, SCOID)[0])
print("--- template ---", len(html or ""), "bytes")
q = wg.parse_sco_questions(html or "")
print("questions:", len(q), q[:3])

print("--- startsco160928 ---")
r = post("startsco160928", tid=-1)
print(r.status_code, wg._text(r)[:300])

print("--- getscoinfo_v7 (after start) ---")
r = post("getscoinfo_v7")
body = wg._text(r)
print(body[:800])
try:
    cmi = json.loads(json.loads(body)["comment"])["cmi"]
    print("cmi:", json.dumps(cmi, ensure_ascii=False)[:800])
except Exception as e:
    print("parse fail:", e)
