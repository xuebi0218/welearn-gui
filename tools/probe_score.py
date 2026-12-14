# -*- coding: utf-8 -*-
"""只读探针：登录指定账号，逐节 startsco 读 cmi，找出 score.scaled 异常的节。

只读：不调用 setscoinfo / savescoinfo，不提交完成状态。
用法：python -X utf8 tools/probe_score.py <学号> <密码> [cid]
"""
import io
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import requests  # noqa: E402

import welearn_gui as W  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def main():
    if len(sys.argv) < 3:
        print("用法: python -X utf8 tools/probe_score.py <学号> <密码> [cid]")
        return 2
    user, pwd = sys.argv[1], sys.argv[2]
    only = sys.argv[3] if len(sys.argv) > 3 else None

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    ok, courses = W.welearn_password_login(s, user, pwd)
    print("登录:", ok)
    if not ok:
        return 1
    for c in courses:
        print(f"  cid={c['cid']}  per={c['per']}  {c['name']}")

    out = {"user": user, "stamp": time.strftime("%Y%m%d_%H%M%S"), "courses": []}
    for c in courses:
        cid = str(c["cid"])
        if only and cid != only:
            continue
        uid, classid = W.welearn_get_course_info(s, cid)
        units = W.welearn_get_units(s, cid, uid) or []
        print(f"\n=== cid={cid} uid={uid} classid={classid} units={len(units)} ===")
        rows = []
        for idx, u in enumerate(units):
            uidx = u.get("unitidx")
            if uidx is None:
                uidx = idx
            lessons = W.welearn_get_lessons(s, cid, uid, uidx, classid) or []
            for les in lessons:
                scoid = les.get("id")
                rec = {"unit": uidx, "scoid": scoid,
                       "name": les.get("location") or les.get("name"),
                       "done": les.get("iscomplete"),
                       "learntime": les.get("learntime")}
                try:
                    cmi = W.welearn_time_init(s, cid, uid, scoid) or {}
                    rec.update({
                        "status": cmi.get("status"),
                        "cstatus": cmi.get("cstatus"),
                        "crate": cmi.get("crate"),
                        "progress": cmi.get("progress"),
                        "use_seconds": cmi.get("total_time"),
                    })
                except Exception as e:
                    rec["error"] = str(e)[:120]
                rows.append(rec)
                print(f"  [{rec.get('cstatus')}] crate={rec.get('crate')!r} "
                      f"prog={rec.get('progress')!r} {str(rec.get('name'))[:44]}")
                time.sleep(0.2)
        out["courses"].append({"cid": cid, "uid": uid, "classid": classid, "rows": rows})

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "docs", "recon", f"score_{out['stamp']}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n->", os.path.abspath(path))

    bad = []
    for c in out["courses"]:
        for r in c["rows"]:
            cr = r.get("crate")
            try:
                v = float(str(cr))
            except Exception:
                continue
            if v > 100:
                bad.append((c["cid"], r["name"], cr, r.get("cstatus")))
    print("\n=== 异常（score > 100）===")
    for b in bad:
        print(f"  cid={b[0]}  crate={b[2]}  cstatus={b[3]}  {str(b[1])[:50]}")
    print("共", len(bad), "节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
