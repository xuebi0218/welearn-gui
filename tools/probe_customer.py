# -*- coding: utf-8 -*-
"""客户账号体检：拉课程/单元/课时原始字段，重点看完成状态与时长字段真实取值。"""
import json
import sys

import requests

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()
s = requests.Session()
s.headers.update(wg._build_headers())
for part in COOKIE.split(";"):
    if "=" in part:
        k, v = part.split("=", 1)
        s.cookies.set(k.strip(), v.strip())

ok, data = wg.welearn_validate_session(s, COOKIE)
print("login:", ok)
if not ok:
    print("err:", str(data)[:300])
    sys.exit(1)

courses = data
print("courses:", json.dumps(courses, ensure_ascii=False)[:800])
