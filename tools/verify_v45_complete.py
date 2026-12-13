# -*- coding: utf-8 -*-
r"""对已跑满学时的小节补发 setscoinfo，验证「completion_status 才是完成判据」。

起因：verify_v45_e2e.py --phase b 跑满 1807 秒后，learntime 入账 00:30:07，
但 iscomplete 仍是「未完成」——因为只发了 savescoinfo160928，漏了 setscoinfo 的 CMIData。

跑法：python tools\verify_v45_complete.py [scoid]
"""
import io
import json
import os
import re
import sys
import time

import requests

sys.path.insert(0, "src")
import welearn_gui as wg  # noqa: E402

OUT = "docs/recon"
KEY = "ITEM-f44d43d6-9d15-4579-a986-395f30a1c3f6"   # 15. Conversation
CID = "2415"


def main(scoid=KEY):
    cookie = io.open(r"..\tutorial-video\03-构建\cookie_live.txt", encoding="utf-8").read().strip()
    s = requests.Session()
    s.headers.update(wg._build_headers("https://welearn.sflep.com/student/index.aspx"))
    s.headers["Cookie"] = cookie

    page = s.get(f"https://welearn.sflep.com/student/course_info.aspx?cid={CID}", timeout=25).text
    uid = re.search(r'"uid":\s*(\d+)', page).group(1)
    classid = re.search(r'"classid":"(.*?)"', page).group(1)

    # 1. 先读当前学时
    req = wg.welearn_sco_requirements(s, CID, uid, classid, scoid,
                                      referer=f"https://welearn.sflep.com/Student/StudyCourse.aspx?cid={CID}&classid={classid}&sco={scoid}")
    total = int(req.get("use_seconds") or 0)
    print(f"当前 useSeconds={total}  timelitsec={req.get('timelitsec')}")

    # 2. 构造 CMIData（与 welearn_curriculum_submit 同构）
    now_utc = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    data_obj = {
        "cmi": {
            "completion_status": "completed",
            "interactions": [],
            "launch_data": "",
            "location": "",
            "exit": "",
            "progress_measure": "1.00",
            "score": {"scaled": "88", "raw": "88", "min": "0", "max": "100"},
            "session_time": "0",
            "success_status": "unknown",
            "total_time": str(total),
            "mode": "normal",
            "timestamp": now_utc,
        },
        "adl": {"data": []},
        "cci": {
            "data": [],
            "service": {
                "dictionary": {"headword": "", "short_cuts": ""},
                "new_words": [], "notes": [], "writing_marking": [],
                "record": {"files": []}, "play": {"offline_media_id": ""},
            },
            "retry_count": "0",
            "submit_time": now_utc,
        },
    }
    referer = f"https://welearn.sflep.com/Student/StudyCourse.aspx?cid={CID}&classid={classid}&sco={scoid}"
    r1 = s.post(wg.AJAX_SCO_URL,
                data={"action": "setscoinfo", "cid": CID, "scoid": scoid, "uid": uid,
                      "data": json.dumps(data_obj, ensure_ascii=False), "isend": "False"},
                headers=wg._build_headers(referer), timeout=20)
    ok1 = '"ret":0' in wg._text(r1)
    print(f"setscoinfo → {wg._text(r1)[:120]}  ok={ok1}")

    time.sleep(1.5)
    r2 = s.post(wg.AJAX_SCO_URL,
                data={"action": "savescoinfo160928", "cid": CID, "scoid": scoid, "uid": uid,
                      "progress": "1.00", "crate": 88, "status": "unknown",
                      "cstatus": "completed", "trycount": "0",
                      "session_time": 0, "total_time": total,
                      "endcaltime": "true", "nocache": 1},
                headers=wg._build_headers(referer), timeout=20)
    ok2 = '"ret":0' in wg._text(r2)
    print(f"savescoinfo160928 → {wg._text(r2)[:120]}  ok={ok2}")

    # 3. 回读
    time.sleep(3)
    units = wg.welearn_get_units(s, CID, uid) or []
    found = None
    for i, _ in enumerate(units):
        for c in (wg.welearn_get_lessons(s, CID, uid, i, classid) or []):
            if c.get("id") == scoid:
                found = c
    print("\n回读：")
    print(json.dumps(found, ensure_ascii=False, indent=1))

    done = bool(found) and ("已" in str(found.get("iscomplete", ""))) and ("未" not in str(found.get("iscomplete", "")))
    rec = {"stamp": time.strftime("%Y%m%d_%H%M%S"), "scoid": scoid, "use": total,
           "set": ok1, "save": ok2, "after": found, "done": done}
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, f"verify_v45_complete_{rec['stamp']}.json")
    io.open(p, "w", encoding="utf-8").write(json.dumps(rec, ensure_ascii=False, indent=1))
    print(f"\n完成判定：{'已完成 ✓' if done else '仍未完成 ✗'}    原始：{p}")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else KEY))
