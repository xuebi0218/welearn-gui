# -*- coding: utf-8 -*-
"""对客户账号的单个 ITEM 做一次完整提交，观察 response 与列表状态变化。"""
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
print("uid/classid:", uid, classid)

lessons = wg.welearn_get_lessons(s, CID, uid, 0, classid) or []
target = None
for l in lessons:
    if l.get("iscomplete") != "已完成":
        target = l
        break
print("target:", json.dumps({k: target.get(k) for k in ("id", "name", "location", "learntime")},
                            ensure_ascii=False))

scoid = target["id"]

addr = wg.welearn_get_sco_addr(s, CID, scoid)
print("scoAddr:", addr)

req = wg.welearn_sco_requirements(s, CID, uid, classid, scoid)
print("startsco:", req)

res = wg.welearn_curriculum_submit(s, CID, uid, classid, scoid, crate="无",
                                   learntime=40, adaptive=False, lesson_cap=60)
print("submit:", json.dumps(res, ensure_ascii=False))

after = wg.welearn_get_lessons(s, CID, uid, 0, classid) or []
for l in after:
    if l.get("id") == scoid:
        print("after:", json.dumps({k: l.get(k) for k in
                                    ("iscomplete", "learntime", "completetime", "learncount")},
                                   ensure_ascii=False))
