# -*- coding: utf-8 -*-
"""列出指定课程每个单元每个课时的原始字段（完成状态/时长/可见性）。"""
import json
import sys

import requests

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()
CID = sys.argv[1] if len(sys.argv) > 1 else "294"

s = requests.Session()
s.headers.update(wg._build_headers())
for part in COOKIE.split(";"):
    if "=" in part:
        k, v = part.split("=", 1)
        s.cookies.set(k.strip(), v.strip())

ok, courses = wg.welearn_validate_session(s, COOKIE)
if not ok:
    print("login fail", courses)
    sys.exit(1)

info = wg.welearn_get_course_info(s, CID)
print("course info:", info)
uid, classid = info if isinstance(info, tuple) else (info.get("uid"), info.get("classid"))

units = wg.welearn_get_units(s, CID, uid)
print("units:", len(units or []))
for u in (units or []):
    uidx = u.get("unitidx")
    lessons = wg.welearn_get_lessons(s, CID, uid, uidx, classid)
    print("\n== unit", uidx, u.get("unitname"), "lessons", len(lessons or []))
    if lessons:
        print("   lesson keys:", sorted(lessons[0].keys()))
    for l in (lessons or []):
        print("  ", json.dumps({
            "scoid": l.get("scoid"),
            "name": l.get("sconame"),
            "iscomplete": l.get("iscomplete"),
            "learntime": l.get("learntime"),
            "isvisible": l.get("isvisible"),
        }, ensure_ascii=False))
