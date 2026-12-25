# -*- coding: utf-8 -*-
"""日语课（pagecontrol 课件）引擎 —— 内嵌在 Welearn-Gui 里

## 为什么单独一个模块

平台上有两套完全不同的课件系统：

  英语课（本文件之外那些代码处理）：
      地址 index.html#/2/4-3 → 题目在 data/2/4-3.html
      标签 <et-item> / <et-blank>，答案在 key="..."
  日语课（本文件）：
      地址 unit_04/main8.html?m-4-4-8
      标签 <div data-controltype="filling|choice|tf">，答案在 data-solution
      其中**选择题**的答案写在 <li data-solution=""> 上，值为空串，靠属性存在判定

两套解析逻辑互不干扰，所以做成独立模块；GUI 只加一个任务模式入口。

## 实测结论（2026-12-25，cid=2722《新时代大学日语4》）

1. **纯 HTTP 就能拿答案，不需要浏览器**
   GET 课件地址，HTML 里直接有 data-solution。
   实测 U3「练习2」16 道填空题 16/16 全中；U0「练习3」5 道选择题 5/5 全中。

2. **isvisible=false 时平台拒绝一切写操作**
   {"ret":1002,"mess":"未获得进行此项操作的权限"}
   这不是技术问题，是老师没开放该单元。

3. **提交链路和英语课共用同一套后端**
   setscoinfo + savescoinfo160928，格式一致。
   实测把 14 节 crate=0 刷成 100，全部成功。

## 题型

能做：filling / fillinglong（填空）、choice / multichoice（选择）、tf（是非）
做不了：record（录音）、mmd（人机对话）、writing（写作）—— 需要麦克风或主观判分
"""
import json
import random
import re
import time
from html import unescape

# 与主项目共用 Session/headers/文本解码，避免重复造轮子
# 这些符号由主文件在同名模块内提供；本模块通过 set_context() 注入，
# 这样既能独立测试，又不强制主文件改成包结构。
_ctx = {
    "post": None,       # (url, **kw) -> response
    "get": None,
    "headers": None,    # (referer=None, ajax=False) -> dict
    "text": None,       # (resp) -> str
    "sco_url": "https://welearn.sflep.com/Ajax/SCO.aspx",
    "stat_url": "https://welearn.sflep.com/ajax/StudyStat.aspx",
    "course_info_url": "https://welearn.sflep.com/student/course_info.aspx",
}


def set_context(post=None, get=None, headers=None, text=None,
                sco_url=None, stat_url=None, course_info_url=None):
    """由主程序注入运行时依赖（Session 方法、请求头构造、文本解码）。"""
    if post:
        _ctx["post"] = post
    if get:
        _ctx["get"] = get
    if headers:
        _ctx["headers"] = headers
    if text:
        _ctx["text"] = text
    if sco_url:
        _ctx["sco_url"] = sco_url
    if stat_url:
        _ctx["stat_url"] = stat_url
    if course_info_url:
        _ctx["course_info_url"] = course_info_url


# 能做 / 做不了的题型
DOABLE = {"tf", "choice", "multichoice", "filling", "fillinglong"}
UNDOABLE = {"record", "mmd", "writing"}


# ── 小工具 ────────────────────────────────────────────

def _attr(s, name):
    m = re.search(re.escape(name) + r'\s*=\s*"([^"]*)"', s or "")
    return m.group(1) if m else None


def _last_json(body):
    body = (body or "").strip()
    i = body.rfind('{"ret"')
    if i < 0:
        i = body.find("{")
    if i < 0:
        return {}
    try:
        return json.loads(body[i:])
    except ValueError:
        return {}


def _esc(s):
    """模拟 JS escape()，用于 [INTERACTIONINFO]"""
    out = []
    for ch in s:
        c = ord(ch)
        if (48 <= c <= 57) or (65 <= c <= 90) or (97 <= c <= 122) or ch in '@*-_+./':
            out.append(ch)
        elif c < 256:
            out.append(f"%{c:02X}")
        else:
            out.append(f"%u{c:04X}")
    return "".join(out)


# ── 页面解析 ─────────────────────────────────────────

def parse_questions(html):
    """解析日语课页面里的题目。

    返回 list[dict]：
      {type, id, score, answer, correct_label, options, required, doable}
    """
    if not html:
        return []

    out = []
    starts = []
    for m in re.finditer(r'<div([^>]*data-controltype="([a-z]+)"[^>]*)>', html):
        attrs, ctype = m.group(1), m.group(2)
        if ctype in DOABLE or ctype in UNDOABLE:
            starts.append((m.start(), m.end(), ctype, attrs))

    for idx, (s, e, ctype, attrs) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else len(html)
        block = html[e:end]

        qid = _attr(attrs, "data-id") or f"q{idx}"
        score = _attr(attrs, "data-score") or "0"
        required = _attr(attrs, "data-required") is not None
        answer = None
        correct_label = None
        options = []

        if ctype in ("choice", "multichoice", "tf"):
            # ★ 选择题：正确项是"带 data-solution 属性的 li"，值通常为空串
            for li in re.finditer(r'<li([^>]*)>(.*?)</li>', block, re.S):
                li_attrs, body = li.group(1), li.group(2)
                label = None
                m_lab = re.search(r'<span>\s*<span>\s*([A-Za-z]+)[.．、]?\s*</span>', body)
                if m_lab:
                    label = m_lab.group(1).strip()
                text = unescape(re.sub(r'<[^>]+>', ' ', body))
                text = re.sub(r'\s+', ' ', text).strip()
                if label and text.startswith(label):
                    text = text[len(label):].strip(" .．、")

                if "data-solution" in li_attrs:
                    val = _attr(li_attrs, "data-solution")
                    correct_label = label or "A"
                    answer = (val.strip() if val and val.strip() else text)
                options.append({"label": label, "text": text})
        else:
            # 填空/写作：答案在 input/textarea 的 data-solution
            answer = _attr(block, "data-solution")
            if answer is not None:
                answer = unescape(answer)

        out.append({
            "type": ctype,
            "id": qid,
            "score": score,
            "answer": answer,
            "correct_label": correct_label,
            "options": options,
            "required": required,
            "doable": ctype in DOABLE,
        })
    return out


def classify(questions):
    """(can_do, reason)"""
    if not questions:
        return False, "这一节没有可作答的题目（纯阅读/视频）"
    doable = [q for q in questions if q["doable"]]
    if not doable:
        types = {q["type"] for q in questions}
        return False, f"题型做不了：{', '.join(sorted(types))}（需录音/写作）"
    missing = [q for q in doable if not q["answer"]]
    if missing:
        return False, f"有 {len(missing)} 题拿不到答案"
    return True, f"{len(doable)} 道可做题（共 {len(questions)} 题）"


def check_visible(lesson):
    """这一节是否已开放。未开放时平台对所有写操作回 ret:1002。"""
    vis = str((lesson or {}).get("isvisible", "true")).lower()
    if vis != "true":
        return False, "未开放（isvisible=false），平台会拒绝写入"
    return True, ""


# ── 网络操作 ─────────────────────────────────────────

def get_sco_url(session, cid, scoid):
    """scoAddr → 课件地址。日语课形如 //centercourseware.../unit_04/main8.html?m-4-4-8"""
    ref = f"https://welearn.sflep.com/Student/StudyCourse.aspx?cid={cid}&sco={scoid}"
    try:
        r = session.post(_ctx["sco_url"],
                         data={"action": "scoAddr", "cid": cid, "scoid": scoid},
                         headers=_ctx["headers"](ref), timeout=20)
        js = _last_json(_ctx["text"](r))
        if js.get("ret") != 0 or "addr" not in js:
            return None, f"scoAddr 失败: {_ctx['text'](r)[:120]}"
        addr = js["addr"].split("|")[0]
        return ("https:" + addr) if addr.startswith("//") else addr, None
    except Exception as e:
        return None, str(e)


def heartbeat(session, cid, uid, scoid, session_time, total_time,
              timelitsec=0, endcaltime="false"):
    out = {"ok": False, "seconds": 0}
    try:
        r = session.post(_ctx["sco_url"],
                         data={"action": "keepsco_with_getticket_with_updatecmitime",
                               "uid": uid, "cid": cid, "scoid": scoid,
                               "session_time": session_time, "total_time": total_time,
                               "timelitsec": timelitsec, "timelimitsec": timelitsec,
                               "endcaltime": endcaltime, "nocache": random.random()},
                         headers=_ctx["headers"](
                             "https://welearn.sflep.com/Student/StudyCourse.aspx"),
                         timeout=25)
        js = _last_json(_ctx["text"](r))
        out["ok"] = (js.get("ret") == 0)
        out["seconds"] = int(js.get("seconds") or 0)
    except Exception:
        pass
    return out


def build_interactions(questions, crate=100):
    inter, info = [], []
    for i, q in enumerate(questions):
        if not q.get("doable") or not q.get("answer"):
            continue
        correct = True
        if crate < 100:
            correct = random.random() * 100 < crate
        resp = q["answer"] if correct else (q["answer"][:-1] if len(q["answer"]) > 1 else "")
        result = "correct" if correct else "wrong"
        inter.append({
            "id": q["id"],
            "type": "fill-in" if q["type"] in ("filling", "fillinglong") else "choice",
            "learner_response": resp,
            "result": result,
            "weighting": "1",
            "correct_responses": [{"pattern": q["answer"]}],
        })
        info.append(f'{i}[]false[]false[]{_esc(resp)}[]{result}')
    return inter, "$$".join(info)


def submit_one(session, cid, uid, classid, scoid, crate=100, learn_sec=40,
               use_seconds=0, timelitsec=0, stop_check=None, progress_cb=None):
    """完整处理一节：解析 → 计时心跳 → 提交 → 回读。

    返回 dict：
      {"ok","reason","questions","submitted","way1","way2","raw1","raw2","crate_after"}
    """
    res = {"ok": False, "reason": "", "questions": 0, "submitted": 0,
           "way1": False, "way2": False, "raw1": "", "raw2": "", "crate_after": None}
    ref = (f"https://welearn.sflep.com/Student/StudyCourse.aspx"
           f"?cid={cid}&classid={classid}&sco={scoid}")

    url, err = get_sco_url(session, cid, scoid)
    if not url:
        res["reason"] = f"取不到课件地址：{err}"
        return res

    html = None
    for _ in range(3):
        try:
            r = session.get(url, headers=_ctx["headers"](ref), timeout=40)
            if r.status_code == 200:
                html = _ctx["text"](r)
                break
        except Exception:
            time.sleep(2)
    if not html:
        res["reason"] = "课件页面抓取失败"
        return res

    qs = parse_questions(html)
    res["questions"] = len(qs)
    can, why = classify(qs)
    if not can:
        res["reason"] = why
        return res

    # 计时（服务端只认墙钟）
    remain = max(0, timelitsec - use_seconds) if timelitsec else learn_sec
    target = min(learn_sec, remain) if remain else learn_sec
    target = max(0, target)
    elapsed = 0.0
    nxt = 12 + random.random() * 6
    while elapsed < target:
        if stop_check and stop_check():
            res["reason"] = "用户停止"
            return res
        step = min(1.0, target - elapsed)
        time.sleep(step)
        elapsed += step
        if elapsed >= nxt:
            heartbeat(session, cid, uid, scoid, str(int(elapsed)),
                      str(use_seconds + int(elapsed)), timelitsec=timelitsec)
            nxt = elapsed + 12 + random.random() * 6
            if progress_cb:
                try:
                    progress_cb({"elapsed": int(elapsed), "target": int(target)})
                except Exception:
                    pass
    heartbeat(session, cid, uid, scoid, str(int(elapsed)),
              str(use_seconds + int(elapsed)), timelitsec=timelitsec, endcaltime="true")

    # 提交
    inter, info = build_interactions(qs, crate)
    res["submitted"] = len(inter)
    total = use_seconds + int(elapsed)
    # S3 附带：把本次实际停留秒数交出去，主程序的 lane_done 就不用瞎猜
    # （以前 res 里没有 elapsed，worker 只能拿 jp_learn_sec 硬顶，结果卡显示的
    #  「计入 Ns」永远是目标值而不是真实值）。
    res["elapsed"] = int(elapsed)

    # ★ v4.6.6（改动 2）：下面这些字段以前是硬编码的，与官方公式冲突。
    #   依据 docs/AUDIT_crate_result.md Q6（:431-501）：
    #     · :336 旧写 `"scaled": str(crate), "raw": str(crate)` —— 传 crate=88 但本节
    #       只有 5 道题时，官方 T() 只可能算出 0/20/40/60/80/100，88 在 5 题分母下
    #       数学上算不出来；平台任何一次重算都会发现不等。
    #     · :332 `"completion_status": "completed"`、:335 `"progress_measure": "1"`
    #       硬编码，不看实际完成元素数。
    #   官方公式（sco_main.js 的 T()/C(e)，逐字见 AUDIT :306-321、:52-62）：
    #     scaled            = round(得分 / 权重和 * 100)，e>0 才算，否则 "0"
    #     progress_measure  = 已完成元素数 / 元素总数，整数不带小数位
    #     completion_status = c==1 ? "completed" : (c>0 ? "incomplete" : "not_attempted")
    #   注意 weighting 恒为 "1"（见 build_interactions :256），所以权重和 = inter 条数。
    #   ★ classify 守卫（:296-299）保持不动：纯阅读节仍然拒刷，不走这条路径。
    _weight = len(inter)                      # weighting 恒为 "1"，权重和即条数
    _correct = sum(1 for it in inter if it["result"] == "correct")
    _scaled = str(int(round(_correct / _weight * 100))) if _weight > 0 else ""
    # progress：已完成元素数 / 元素总数（qs 是本节解析到的全部元素）
    _total_elems = max(1, len(qs))
    _done_elems = sum(1 for q in qs if q.get("doable") and q.get("answer"))
    _ratio = _done_elems / float(_total_elems)
    if _ratio >= 0.999:
        _progress, _cstatus = "1", "completed"
    elif _ratio > 0:
        _progress = str(int(_ratio)) if float(_ratio).is_integer() else f"{_ratio:.2f}"
        _cstatus = "incomplete"
    else:
        _progress, _cstatus = "0", "not_attempted"

    data = {
        "cmi": {
            "completion_status": _cstatus,          # 派生，不再硬编码 "completed"
            "interactions": inter,
            "launch_data": "", "location": "", "exit": "",
            "progress_measure": _progress,          # 派生，不再硬编码 "1"
            "score": {"scaled": _scaled, "raw": _scaled},
            "session_time": str(int(elapsed)),
            "success_status": "unknown",
            "total_time": str(total),
            "mode": "normal",
        },
        "adl": {"data": []},
        # 改动 4：补 cci.submit_time。官方 C(e) 里 `var t = Date.now().toString()`
        # 然后 n.set("cci.submit_time", t)（AUDIT :59）—— 是毫秒 epoch 字符串，
        # 以前 jp_engine 里根本没有这个键。
        "cci": {"data": [], "service": {}, "retry_count": "0",
                "submit_time": str(int(time.time() * 1000))},
    }
    full = json.dumps(data, ensure_ascii=False)
    if info:
        full += "[INTERACTIONINFO]" + info

    try:
        r1 = session.post(_ctx["sco_url"],
                          data={"action": "setscoinfo", "cid": cid, "scoid": scoid,
                                "uid": uid, "tid": "-1", "data": full, "isend": "false"},
                          headers=_ctx["headers"](ref), timeout=30)
        res["raw1"] = _ctx["text"](r1)[:200]
        res["way1"] = '"ret":0' in res["raw1"]
        time.sleep(random.uniform(0.6, 1.2))
        r2 = session.post(_ctx["sco_url"],
                          data={"action": "savescoinfo160928", "cid": cid, "scoid": scoid,
                                "uid": uid, "tid": "-1",
                                # 改动 2 收尾：v4.6.6 前这三处写死 progress="100" /
                                # crate=str(crate) / cstatus="completed"，与上面派生的
                                # progress_measure 脱节。现在统一用派生值 ——
                                # 官方 EndSCO 的 progress 参数就是 progress_measure*100
                                # （studycourse.html:903-926 取 GetValue 后拼进 URL），
                                # cstatus 取 cmi.completion_status，crate 取 cmi.score.scaled。
                                "progress": str(int(round(float(_progress) * 100)))
                                if _progress not in ("", None) else "0",
                                "crate": _scaled, "status": "unknown",
                                "cstatus": _cstatus, "trycount": "0",
                                "session_time": str(int(elapsed)), "total_time": str(total),
                                "endcaltime": "true", "nocache": random.random()},
                          headers=_ctx["headers"](ref), timeout=30)
        res["raw2"] = _ctx["text"](r2)[:200]
        res["way2"] = '"ret":0' in res["raw2"]
    except Exception as e:
        res["reason"] = f"提交异常：{type(e).__name__}: {e}"
        return res

    res["ok"] = bool(res["way1"] and res["way2"])
    if not res["ok"]:
        res["reason"] = "服务端未接受"
    return res


def read_state(session, cid, uid, classid, unitidx, scoid):
    """回读列表页：iscomplete / crate / 学时"""
    try:
        r = session.get(_ctx["stat_url"],
                        params={"action": "scoLeaves", "cid": cid, "uid": uid,
                                "unitidx": unitidx, "classid": classid},
                        headers=_ctx["headers"](
                            _ctx["course_info_url"] + f"?cid={cid}", ajax=True), timeout=30)
        for c in (r.json().get("info") or []):
            if str(c.get("id")) == str(scoid):
                return {"iscomplete": c.get("iscomplete"), "crate": c.get("crate"),
                        "learntime": c.get("learntime"), "isvisible": c.get("isvisible")}
    except Exception:
        pass
    return None


def needs_repair(lesson):
    """已完成但 crate=0 → 需要重刷。

    真人做的节 crate 是 80~100 或空；`0` 是旧版判型错误留下的痕迹。
    """
    if str((lesson or {}).get("iscomplete", "")) != "已完成":
        return False
    return str((lesson or {}).get("crate", "")).strip() in ("0", "0.0")
