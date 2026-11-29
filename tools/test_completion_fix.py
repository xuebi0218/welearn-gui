# -*- coding: utf-8 -*-
"""验证 patch30：用真实提交链路跑一个未完成 ITEM，检查是否变成「已完成」。"""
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

before = wg.welearn_get_lessons(s, CID, uid, 0, classid) or []
target = next(l for l in before if l.get("iscomplete") != "已完成")
print("target:", target["name"], target["id"], "learntime", target["learntime"])

res = wg.welearn_curriculum_submit(s, CID, uid, classid, target["id"], crate=target.get("crate"),
                                   learntime=30, adaptive=False, lesson_cap=60)
print("submit:", json.dumps(res, ensure_ascii=False))

after = wg.welearn_get_lessons(s, CID, uid, 0, classid) or []
now = next(l for l in after if l["id"] == target["id"])
print("after:", now["iscomplete"], now["learntime"], now.get("completetime"))
