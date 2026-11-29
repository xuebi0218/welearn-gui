# -*- coding: utf-8 -*-
"""4 路并发跑未完成 ITEM（每节 30s），验证完成率是否真的上涨。"""
import json
import re
import sys
import threading

import requests

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()
CID = "294"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 8


def new_session():
    s = requests.Session()
    s.headers.update(wg._build_headers())
    for part in COOKIE.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            s.cookies.set(k.strip(), v.strip())
    return s


main = new_session()
ok, courses = wg.welearn_validate_session(main, COOKIE)
assert ok
uid, classid = wg.welearn_get_course_info(main, CID)

def counts():
    total = done = 0
    for u in range(8):
        ls = wg.welearn_get_lessons(main, CID, uid, u, classid) or []
        total += len(ls)
        done += sum(1 for l in ls if l.get("iscomplete") == "已完成")
    return done, total


before = counts()
print("before:", before)

items = [l for l in (wg.welearn_get_lessons(main, CID, uid, 0, classid) or [])
         if l.get("iscomplete") != "已完成"][:N]
print("run:", len(items))
lock = threading.Lock()
ok_n = 0


def work(chunk):
    global ok_n
    s = new_session()
    for it in chunk:
        r = wg.welearn_curriculum_submit(s, CID, uid, classid, it["id"], crate=it.get("crate"),
                                         learntime=30, adaptive=False, lesson_cap=45)
        with lock:
            if r.get("way1") and r.get("way2"):
                ok_n += 1
            print("  ", it["name"][:22], "way1", r.get("way1"), "way2", r.get("way2"),
                  "got", r.get("learned_total"))


threads = [threading.Thread(target=work, args=(items[i::4],)) for i in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()

after = counts()
print("submitted ok:", ok_n)
print("after:", after, "delta", after[0] - before[0])
