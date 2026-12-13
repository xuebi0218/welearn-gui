# -*- coding: utf-8 -*-
r"""v4.5 端到端验证：1800 秒口径在真实平台上是否成立、能否被认可。

两个阶段：
  --phase a   三 cid 抽样 timelitsec（只读，约 2 分钟）
  --phase b   真跑一节到 useSeconds>=1800 并提交，回读验证（约 30 分钟）

跑法：
  python tools\verify_v45_e2e.py --phase a
  python tools\verify_v45_e2e.py --phase b

产出：docs\recon\verify_v45_<phase>_<stamp>.json
"""
import argparse
import io
import json
import os
import random
import re
import statistics
import sys
import time

import requests

sys.path.insert(0, "src")
import welearn_gui as wg  # noqa: E402

OUT = "docs/recon"
os.makedirs(OUT, exist_ok=True)
STAMP = time.strftime("%Y%m%d_%H%M%S")
COOKIE_FILE = r"..\tutorial-video\03-构建\cookie_live.txt"
CIDS = ["2415", "2416", "2417"]
REQUIRED = 1800          # 平台口径
HB_GAP = 50              # 心跳间隔秒
HB_JITTER = 8


def make_session():
    cookie = io.open(COOKIE_FILE, encoding="utf-8").read().strip()
    s = requests.Session()
    s.headers.update(wg._build_headers("https://welearn.sflep.com/student/index.aspx"))
    s.headers["Cookie"] = cookie
    return s


def ctx(s, cid):
    """拿 (uid, classid, lessons)。"""
    page = s.get(f"https://welearn.sflep.com/student/course_info.aspx?cid={cid}", timeout=25).text
    m = re.search(r'"uid":\s*(\d+)', page)
    if not m:
        raise SystemExit(f"cid={cid} Cookie 已失效（页面无 uid），先重新登录")
    uid = m.group(1)
    classid = re.search(r'"classid":"(.*?)"', page).group(1)
    units = wg.welearn_get_units(s, cid, uid) or []
    lessons = []
    for i, _u in enumerate(units):
        for c in (wg.welearn_get_lessons(s, cid, uid, i, classid) or []):
            if c.get("isvisible") != "false":
                lessons.append({
                    "scoid": c["id"],
                    "name": (c.get("name") or "")[:34],
                    "unit": i,
                    # 平台返回中文「已完成」/「未完成」，不是布尔
                    "done": ("已" in str(c.get("iscomplete", ""))) and ("未" not in str(c.get("iscomplete", ""))),
                    "learntime": c.get("learntime"),
                })
    return uid, classid, lessons


def startsco(s, cid, uid, classid, scoid):
    r = s.post(wg.AJAX_SCO_URL,
               data={"action": "startsco160928", "cid": cid, "scoid": scoid,
                     "uid": uid, "classid": classid, "tid": -1, "nocache": time.time()},
               headers=wg._build_headers("https://welearn.sflep.com/student/StudyCourse.aspx",
                                        ajax=True), timeout=25)
    try:
        return json.loads(wg._text(r))
    except Exception:
        return {}


# ────────────────────────── Phase A ──────────────────────────
def phase_a():
    s = make_session()
    result = {"stamp": STAMP, "phase": "a", "courses": []}
    all_vals = []
    for cid in CIDS:
        uid, classid, lessons = ctx(s, cid)
        undone = [x for x in lessons if not x["done"]]
        pool = undone or lessons
        sample = pool[:4] + pool[len(pool) // 2: len(pool) // 2 + 4]
        seen, uniq = set(), []
        for x in sample:
            if x["scoid"] not in seen:
                seen.add(x["scoid"])
                uniq.append(x)
        rows = []
        for L in uniq:
            js = startsco(s, cid, uid, classid, L["scoid"])
            L["timelitsec"] = js.get("timelitsec")
            L["useSeconds"] = js.get("useSeconds")
            L["scored"] = (js.get("configs") or {}).get("isscored")
            rows.append(L)
            if L["timelitsec"]:
                all_vals.append(L["timelitsec"])
            print(f"  cid={cid} {L['name']:<34} timelitsec={L['timelitsec']:<6}"
                  f" use={L['useSeconds']:<6} done={L['done']}")
        vals = [r["timelitsec"] for r in rows if r["timelitsec"]]
        result["courses"].append({
            "cid": cid, "uid": uid, "lessons_total": len(lessons),
            "lessons_done": len([x for x in lessons if x["done"]]),
            "sampled": len(rows),
            "timelitsec_set": sorted(set(vals)),
            "median": statistics.median(vals) if vals else None,
            "rows": rows,
        })
        print(f"  → cid={cid} 共 {len(lessons)} 节，已完成 {len([x for x in lessons if x['done']])} 节，"
              f"timelitsec={sorted(set(vals))}\n")

    result["all_timelitsec"] = sorted(set(all_vals))
    result["global_median"] = statistics.median(all_vals) if all_vals else None
    result["consistent_1800"] = all(v == REQUIRED for v in all_vals) and bool(all_vals)
    p = os.path.join(OUT, f"verify_v45_a_{STAMP}.json")
    io.open(p, "w", encoding="utf-8").write(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"\n汇总：timelitsec 取值 {result['all_timelitsec']}  中位数 {result['global_median']}")
    print(f"三课一致性（全部 == 1800）：{result['consistent_1800']}")
    print("原始：", p)
    return 0 if result["consistent_1800"] else 1


# ────────────────────────── Phase B ──────────────────────────
def phase_b(cid="2415"):
    s = make_session()
    uid, classid, lessons = ctx(s, cid)
    undone = [x for x in lessons if not x["done"]]
    if not undone:
        raise SystemExit(f"cid={cid} 没有未完成的课，换一门或换账号")
    # 优先选非计分、非习题类（Exercise/Test/Quiz），避免提交时触发答题校验
    import re as _re
    safe = [x for x in undone
            if not _re.search(r"Exercise|Test|Quiz|Critical", x["name"], _re.I)]
    L = (safe or undone)[0]
    print(f"目标：{L['name']}  scoid={L['scoid']}")

    js = startsco(s, cid, uid, classid, L["scoid"])
    tl = js.get("timelitsec") or REQUIRED
    use0 = int(js.get("useSeconds") or 0)
    print(f"平台要求 {tl}s，已有 {use0}s，还差 {max(0, tl - use0)}s")

    rec = {"stamp": STAMP, "phase": "b", "cid": cid, "uid": uid, "scoid": L["scoid"],
           "name": L["name"], "timelitsec": tl, "use_start": use0, "beats": []}

    total = use0
    t0 = time.time()
    n = 0
    while total < tl:
        gap = HB_GAP + random.randint(-3, HB_JITTER)
        time.sleep(gap)
        n += 1
        left = tl - total
        claim = min(gap + 4, max(1, left))
        r = wg.welearn_heartbeat_full(s, cid, uid, L["scoid"], claim, total + claim, tl, "false")
        got = r["seconds"]
        total += got
        rec["beats"].append({"n": n, "claim": claim, "got": got, "total": total,
                             "ok": r["ok"], "wall": round(time.time() - t0, 1)})
        if not r["ok"]:
            print(f"  #{n:<3} ret!=0，终止")
            rec["abort"] = "heartbeat ret!=0"
            break
        if n % 3 == 0 or total >= tl:
            print(f"  #{n:<3} +{got:<3}s → {total}/{tl}s  (墙钟 {time.time() - t0:.0f}s)")

    # 提交完成
    print(f"\n累计 {total}s / 要求 {tl}s，提交完成…")
    ok_sub = wg.welearn_time_finalize(s, cid, uid, L["scoid"],
                                      progress="1.00", crate=92,
                                      cstatus="completed", session_time=0,
                                      total_time=total, endcaltime="true")
    time.sleep(3)

    # 回读
    back = wg.welearn_verify_learntime(s, cid, uid, classid, L["unit"], L["scoid"])
    rec["submit_ok"] = ok_sub
    rec["verify"] = back
    print(f"提交返回 ok={ok_sub}")
    print(f"回读：{json.dumps(back, ensure_ascii=False)[:300]}")

    # 再用 startsco 读一次权威 useSeconds
    js2 = startsco(s, cid, uid, classid, L["scoid"])
    rec["use_after"] = js2.get("useSeconds")
    rec["endcaltime_after"] = js2.get("endcaltime")
    print(f"服务端 useSeconds: {use0} → {js2.get('useSeconds')}  endcaltime={js2.get('endcaltime')}")

    rec["pass"] = bool(
        (js2.get("useSeconds") or 0) >= tl * 0.98
        and (back.get("complete") in (True, "true") or (js2.get("endcaltime") in (True, "true")))
    )
    p = os.path.join(OUT, f"verify_v45_b_{STAMP}.json")
    io.open(p, "w", encoding="utf-8").write(json.dumps(rec, ensure_ascii=False, indent=1))
    print(f"\n判定：{'通过' if rec['pass'] else '未通过'}    原始：{p}")
    return 0 if rec["pass"] else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["a", "b"], required=True)
    ap.add_argument("--cid", default="2415")
    a = ap.parse_args()
    sys.exit(phase_a() if a.phase == "a" else phase_b(a.cid))
