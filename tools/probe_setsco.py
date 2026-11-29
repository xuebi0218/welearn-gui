# -*- coding: utf-8 -*-
"""对比几种 setscoinfo 载荷写法，看哪种能让服务端把 completion_status 置为 completed。"""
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


def read_cmi():
    r = s.post(wg.AJAX_SCO_URL, data={"action": "getscoinfo_v7", "uid": uid, "cid": CID,
                                      "scoid": SCOID}, headers=wg._build_headers(), timeout=20)
    try:
        cmi = json.loads(json.loads(wg._text(r))["comment"])["cmi"]
        return {k: cmi.get(k) for k in ("completion_status", "progress_measure", "score",
                                        "session_time", "total_time")}
    except Exception as e:
        return {"err": str(e)}


def start():
    s.post(wg.AJAX_SCO_URL, data={"action": "startsco160928", "uid": uid, "cid": CID,
                                  "scoid": SCOID, "tid": -1},
           headers=wg._build_headers(), timeout=20)


def setsco(cmi):
    r = s.post(wg.AJAX_SCO_URL, data={"action": "setscoinfo", "cid": CID, "scoid": SCOID,
                                      "uid": uid, "data": json.dumps({"cmi": cmi}, ensure_ascii=False),
                                      "isend": "False"},
               headers=wg._build_headers(), timeout=20)
    return wg._text(r)[:200]


def save(progress, crate, cstatus):
    r = s.post(wg.AJAX_SCO_URL, data={"action": "savescoinfo160928", "cid": CID, "scoid": SCOID,
                                      "uid": uid, "progress": progress, "crate": crate,
                                      "status": "unknown", "cstatus": cstatus, "trycount": "0",
                                      "tid": -1},
               headers=wg._build_headers(), timeout=20)
    return wg._text(r)[:200]


print("before:", read_cmi())
start()

variants = [
    ("C: location '' exit '' (当前实现)", {"completion_status": "completed", "progress_measure": "1.00",
                                          "location": "", "exit": "", "session_time": 60,
                                          "total_time": 60, "mode": "normal",
                                          "score": {"scaled": "88", "raw": "88", "min": "0", "max": "100"}}),
    ("D: location '' exit 'normal'", {"completion_status": "completed", "progress_measure": "1.00",
                                      "location": "", "exit": "normal", "session_time": 60,
                                      "total_time": 60, "mode": "normal",
                                      "score": {"scaled": "88", "raw": "88", "min": "0", "max": "100"}}),
    ("E: location '1' exit ''", {"completion_status": "completed", "progress_measure": "1.00",
                                 "location": "1", "exit": "", "session_time": 60,
                                 "total_time": 60, "mode": "normal",
                                 "score": {"scaled": "88", "raw": "88", "min": "0", "max": "100"}}),
]
for label, cmi in variants:
    start()
    print("\n==", label)
    print("  setscoinfo:", setsco(cmi))
    print("  save:", save("100", "88", "completed"))
    print("  after:", read_cmi())
