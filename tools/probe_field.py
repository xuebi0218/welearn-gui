# -*- coding: utf-8 -*-
"""定位“完成状态不入库”的字段差异：分别用不同 location/exit 提交两个未完成 ITEM。"""
import json
import sys

import requests

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()
CID = "294"

s = requests.Session()
s.headers.update(wg._build_headers())
for part in COOKIE.split(";"):
    if "=" in part:
        k, v = part.split("=", 1)
        s.cookies.set(k.strip(), v.strip())
ok, _ = wg.welearn_validate_session(s, COOKIE)
assert ok
uid, classid = wg.welearn_get_course_info(s, CID)


def lessons():
    return wg.welearn_get_lessons(s, CID, uid, 0, classid) or []


def pick(n=2):
    return [l for l in lessons() if l.get("iscomplete") != "已完成"][:n]


def read_cmi(scoid):
    r = s.post(wg.AJAX_SCO_URL, data={"action": "getscoinfo_v7", "uid": uid, "cid": CID,
                                      "scoid": scoid}, headers=wg._build_headers(), timeout=20)
    cmi = json.loads(json.loads(wg._text(r))["comment"])["cmi"]
    return cmi.get("completion_status"), cmi.get("progress_measure")


def run(item, location, exit_val):
    scoid = item["id"]
    s.post(wg.AJAX_SCO_URL, data={"action": "startsco160928", "uid": uid, "cid": CID,
                                  "scoid": scoid, "tid": -1},
           headers=wg._build_headers(), timeout=20)
    cmi = {"completion_status": "completed", "interactions": [], "launch_data": "",
           "location": location, "exit": exit_val, "progress_measure": "1.00",
           "score": {"scaled": "88", "raw": "88", "min": "0", "max": "100"},
           "session_time": "60", "success_status": "unknown", "total_time": "60",
           "mode": "normal"}
    r1 = s.post(wg.AJAX_SCO_URL, data={"action": "setscoinfo", "cid": CID, "scoid": scoid,
                                       "uid": uid,
                                       "data": json.dumps({"cmi": cmi}, ensure_ascii=False),
                                       "isend": "False"},
                headers=wg._build_headers(), timeout=20)
    r2 = s.post(wg.AJAX_SCO_URL, data={"action": "savescoinfo160928", "cid": CID, "scoid": scoid,
                                       "uid": uid, "progress": "100", "crate": "88",
                                       "status": "unknown", "cstatus": "completed",
                                       "trycount": "0", "tid": -1},
                headers=wg._build_headers(), timeout=20)
    after = {l["id"]: (l["iscomplete"], l.get("completetime")) for l in lessons()}.get(scoid)
    print(f"  location={location!r:6} exit={exit_val!r:8} set={wg._text(r1)[:40]} "
          f"save={wg._text(r2)[:40]} cmi={read_cmi(scoid)} list={after}")


items = pick(2)
print("items:", [(i["name"], i["id"][:18]) for i in items])
print("\n== C: location '' exit ''")
run(items[0], "", "")
print("\n== E: location '1' exit 'normal'")
run(items[1], "1", "normal")
