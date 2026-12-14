# -*- coding: utf-8 -*-
"""修复 score.scaled 超范围（900 之类）的历史提交。

原理：score.raw 本来就是对的（100），只是 scaled 写成了 900。
做法：原样取回该节完整 CMi，只把 cmi.score.scaled / raw 改成目标值，
      用同一份 CMi 回写 setscoinfo，再跟一次 savescoinfo160928 把 crate 列对齐。

用法：
  python -X utf8 tools/fix_score.py <学号> <密码> <cid> --dry-run
  python -X utf8 tools/fix_score.py <学号> <密码> <cid> --apply --limit 1
  python -X utf8 tools/fix_score.py <学号> <密码> <cid> --apply
  python -X utf8 tools/fix_score.py <学号> <密码> <cid> --rollback <备份文件>
"""
import argparse
import io
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import requests  # noqa: E402

import welearn_gui as W  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REF = "https://welearn.sflep.com/student/StudyCourse.aspx"
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "recon")


def get_cmi(s, uid, cid, scoid):
    r = s.post(W.AJAX_SCO_URL,
               data={"action": "getscoinfo_v7", "uid": uid, "cid": cid, "scoid": scoid},
               headers=W._build_headers(REF), timeout=20)
    raw = W._text(r)
    try:
        return json.loads(json.loads(raw)["comment"]), raw
    except Exception:
        return None, raw


def submit_cmi(s, uid, cid, scoid, data_obj):
    body = json.dumps(data_obj, ensure_ascii=False)
    r = s.post(W.AJAX_SCO_URL,
               data={"action": "setscoinfo", "cid": cid, "scoid": scoid,
                     "uid": uid, "data": body, "isend": "False"},
               headers=W._build_headers(REF), timeout=20)
    return '"ret":0' in W._text(r), W._text(r)[:160]


def submit_save(s, uid, cid, scoid, crate, cmi):
    total = int(float(cmi.get("total_time") or 0))
    sess = int(float(cmi.get("session_time") or 0))
    prog = cmi.get("progress_measure") or "1"
    try:
        prog_int = str(int(round(float(prog) * 100)))
    except Exception:
        prog_int = "100"
    r = s.post(W.AJAX_SCO_URL,
               data={"action": "savescoinfo160928", "cid": cid, "scoid": scoid, "uid": uid,
                     "progress": prog_int, "crate": str(crate),
                     "status": "unknown", "cstatus": cmi.get("completion_status") or "completed",
                     "trycount": "0", "session_time": str(sess), "total_time": str(total),
                     "endcaltime": "true", "nocache": random.random()},
               headers=W._build_headers(REF), timeout=20)
    return '"ret":0' in W._text(r), W._text(r)[:160]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("user")
    ap.add_argument("pwd")
    ap.add_argument("cid")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--rollback")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--target", type=int, default=0, help="固定目标分，0=按 raw 修正为 80~95 随机")
    a = ap.parse_args()

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    ok, _ = W.welearn_password_login(s, a.user, a.pwd)
    print("登录:", ok)
    if not ok:
        return 1
    uid, classid = W.welearn_get_course_info(s, a.cid)
    print("uid:", uid, "classid:", classid)

    # ── 收集全部节 ──
    items = []
    for idx, u in enumerate(W.welearn_get_units(s, a.cid, uid) or []):
        uidx = u.get("unitidx")
        if uidx is None:
            uidx = idx
        for les in (W.welearn_get_lessons(s, a.cid, uid, uidx, classid) or []):
            items.append({"unit": uidx, "scoid": les.get("id"),
                          "name": les.get("location") or ""})
    print("总节数:", len(items))

    if a.rollback:
        with io.open(a.rollback, encoding="utf-8") as f:
            backups = json.load(f)
        print("回滚条数:", len(backups))
        for b in backups:
            ok1, t1 = submit_cmi(s, uid, a.cid, b["scoid"], json.loads(b["cmi_json"]))
            cmi = json.loads(b["cmi_json"])["cmi"]
            crate = cmi.get("score", {}).get("raw", "")
            ok2, t2 = submit_save(s, uid, a.cid, b["scoid"], crate, cmi)
            print(f"  {b['scoid']} setscoinfo={ok1} savescoinfo={ok2}")
            time.sleep(1.0)
        return 0

    stamp = time.strftime("%Y%m%d_%H%M%S")
    backups, todo = [], []
    for it in items:
        cmi_obj, raw = get_cmi(s, uid, a.cid, it["scoid"])
        if not cmi_obj:
            continue
        cmi = cmi_obj.get("cmi") or {}
        scaled = str((cmi.get("score") or {}).get("scaled", "")).strip()
        rawscore = str((cmi.get("score") or {}).get("raw", "")).strip()
        try:
            scaled_n = float(scaled)
        except Exception:
            scaled_n = None
        it["scaled"], it["raw"] = scaled, rawscore
        if scaled_n is not None and scaled_n > 100:
            todo.append(it)
            backups.append({"scoid": it["scoid"], "name": it["name"], "cmi_json": json.dumps(cmi_obj, ensure_ascii=False)})
        time.sleep(0.15)

    print(f"\n异常节: {len(todo)}")
    for t in todo:
        print(f"  {t['scoid']}  scaled={t['scaled']} raw={t['raw']}  {t['name'][:56]}")

    if a.dry_run:
        print("\n[dry-run] 未做任何写入。")
        return 0

    bk_path = os.path.join(OUT_DIR, f"scorebackup_{stamp}.json")
    os.makedirs(OUT_DIR, exist_ok=True)
    with io.open(bk_path, "w", encoding="utf-8") as f:
        json.dump(backups, f, ensure_ascii=False, indent=2)
    print("\n备份 ->", os.path.abspath(bk_path))

    n = 0
    for t in todo:
        if a.limit and n >= a.limit:
            break
        cmi_obj, _ = get_cmi(s, uid, a.cid, t["scoid"])
        if not cmi_obj:
            print("  取回失败, 跳过", t["scoid"])
            continue
        cmi = cmi_obj["cmi"]
        old = (cmi.get("score") or {}).get("scaled")
        target = a.target if a.target else random.randint(80, 95)
        cmi["score"] = {"scaled": str(target), "raw": str(target),
                        "min": "0", "max": "100"}
        ok1, msg1 = submit_cmi(s, uid, a.cid, t["scoid"], cmi_obj)
        time.sleep(1.2)
        ok2, msg2 = submit_save(s, uid, a.cid, t["scoid"], target, cmi)
        time.sleep(0.8)
        chk, _ = get_cmi(s, uid, a.cid, t["scoid"])
        now = ((chk or {}).get("cmi", {}).get("score") or {}).get("scaled")
        print(f"  {t['scoid']}  {old} -> {now}  (sets={ok1} save={ok2})")
        n += 1
        time.sleep(0.6)
    print(f"\n已处理 {n} 节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
