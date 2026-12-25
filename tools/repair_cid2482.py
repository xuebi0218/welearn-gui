# -*- coding: utf-8 -*-
"""修复 cid=2482 的 crate=0 小节（app 包 + pagecontrol 解析）。

用法：
    python tools/repair_cid2482.py --dry-run   # 只看清单
    python tools/repair_cid2482.py             # 真跑

背景（2026-12-25 实测）：
  · 该课 web 包整包缺失（247 节全 404），但 `scoAddr?type=app` 全 200
  · app 包是 pagecontrol 课件，答案在 `<input data-solution="...">`
  · v4.7.2 已让主引擎支持：先 web、404 回退 app、pagecontrol 解析
  · 52 节 crate=0 是旧版"解析失败仍提交"留下的
"""
import argparse
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import requests
import welearn_gui as G

CID = 2482


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--crate", type=int, default=85)
    ap.add_argument("--learn-sec", type=int, default=25)
    args = ap.parse_args()

    s = requests.Session()
    ok, res = G.welearn_password_login(s, "<该账号手机号>", "<已移除>")
    if not ok:
        print("登录失败:", str(res)[:150])
        return 1
    uid, classid = G.welearn_get_course_info(s, CID)
    units = G.welearn_get_units(s, CID, uid)
    print(f"cid={CID} uid={uid} classid={classid} units={len(units)}")

    rows = []
    for u in range(len(units)):
        for c in (G.welearn_get_lessons(s, CID, uid, u, classid) or []):
            c["_u"] = u
            rows.append(c)
    print(f"共 {len(rows)} 节")

    todo = [x for x in rows if str(x.get("crate")) in ("0", "0.0")
            and str(x.get("iscomplete")) == "已完成"]
    print(f"crate=0 且已完成: {len(todo)} 节")
    if args.dry_run:
        for x in todo:
            print(f"  U{x['_u']} {x['name'][:46]:48s} {x['id']}")
        return 0

    ok_n = fail_n = skip_n = 0
    fails = []
    for i, x in enumerate(todo, 1):
        sid, u, name = str(x["id"]), x["_u"], x["name"]
        print(f"\n[{i}/{len(todo)}] U{u} {name[:44]}")
        try:
            r = G.welearn_curriculum_submit(s, CID, uid, classid, sid,
                                            crate=args.crate,
                                            learntime=args.learn_sec,
                                            unitidx=u, adaptive=True,
                                            lesson_cap=420)
        except Exception as e:
            print(f"  异常: {type(e).__name__}: {e}")
            fail_n += 1
            fails.append((name, f"异常 {type(e).__name__}"))
            continue

        if r.get("note") == "unsupported":
            why = r.get("parse_err") or "不支持"
            print(f"  跳过: {why}")
            skip_n += 1
            fails.append((name, why))
            time.sleep(1)
            continue

        if not (r.get("way1") and r.get("way2")):
            print(f"  提交失败 way1={r.get('way1')} way2={r.get('way2')}")
            fail_n += 1
            fails.append((name, "提交被拒"))
            time.sleep(2)
            continue

        time.sleep(3)
        after = None
        for y in (G.welearn_get_lessons(s, CID, uid, u, classid) or []):
            if str(y["id"]) == sid:
                after = str(y.get("crate"))
        print(f"  元素 {r.get('elements')} 题 · crate 0 → {after} · selfcheck={r.get('selfcheck')}")
        if after not in ("0", "0.0"):
            ok_n += 1
        else:
            fail_n += 1
            fails.append((name, "crate 仍为 0"))
        time.sleep(2)

    print("\n" + "=" * 55)
    print(f"成功 {ok_n} · 失败 {fail_n} · 跳过 {skip_n}")
    if fails:
        print("\n未完成清单：")
        for n, w in fails:
            print(f"  · {n[:44]:46s} {w}")
    print("=" * 55)
    return 0


if __name__ == "__main__":
    sys.exit(main())
