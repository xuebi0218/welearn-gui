# -*- coding: utf-8 -*-
"""v4.8.0 轻量直提兜底 + 旧版回归（离线自检，不联网、不写平台）。

覆盖：
  A. welearn_light_submit 真机实证过的包：startsco → 等待/心跳 → setscoinfo
     (completed/progress=1/interactions=[]/scaled=目标分) → savescoinfo160928；
  B. 服务端回读校验：计分节正确率必须等于目标值；不计分节（isscored=false）
     列表显示「无」不算失败；回读仍是 0 分/被拒时不能报成功；
  C. 边界：startsco 失败、setscoinfo 被拒时不再发 savescoinfo、心跳连续失败、
     等待中途停止、isAutoCommit 二段式补交；
  D. 真实 _curriculum_worker：只有旧流程明确没提交（manual/unsupported/
     writing_failed）才兜底，且沿用 worker 按用户设置算出的 crate；正常客观题
     仍走老路；成功日志不再写“跳过/需人工”；
  E. 源码级断言：无空格占位、目标正确率沿用、关键安全顺序。

跑法： python tools/selftest_v48.py
"""
import inspect
import json
import sys
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
sys.path.insert(0, str(SRC))
import welearn_gui as G  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name
          + ((" | " + str(extra)) if extra else ""))


def with_patches(patches, fn):
    saved = {}
    try:
        for name, val in patches.items():
            saved[name] = getattr(G, name)
            setattr(G, name, val)
        return fn()
    finally:
        for name, val in saved.items():
            setattr(G, name, val)


class Resp:
    def __init__(self, text):
        self.text = text
        self.encoding = "utf-8"


class ScriptedSession:
    """假 session：按请求 action 返回预设 JSON，并记录每个请求的 POST 字段。"""

    def __init__(self, responder=None):
        self.posts = []
        self.responder = responder or (lambda data, i: '{"ret":0}')

    def post(self, url, data=None, **kw):
        d = dict(data or {})
        self.posts.append(d)
        return Resp(self.responder(d, len(self.posts)))

    def get(self, url, **kw):
        return Resp("")


class Queue:
    def __init__(self):
        self.items = []
        self.lock = threading.Lock()

    def put(self, item):
        with self.lock:
            self.items.append(item)


_DEFAULT_CMI = {"completion": "completed", "progress": "1", "scaled": "81",
                "interactions": 0, "total_time": "591"}


def run_light(req=None, row=None, cmi=_DEFAULT_CMI, responder=None, dwell=40.0,
              stop_check=None, progress_cb=None):
    """用假时钟跑真实的 welearn_light_submit；返回 (result, records)。"""
    req = dict(req or {"ok": True, "timelitsec": 1800, "use_seconds": 551,
                       "isscored": True, "review": False, "error": ""})
    row = dict(row or {"done": True, "iscomplete": "已完成", "learntime": "00:09:52",
                       "completetime": "2026-12-27 13:35:54", "crate": "81",
                       "learncount": "1"})
    if cmi is not None:
        cmi = dict(cmi)
    sess = ScriptedSession(responder)
    hbs, end_calls, pg = [], [], []
    clock = {"t": 1000.0}

    def fake_time():
        return clock["t"]

    def fake_sleep(sec):
        clock["t"] += max(0.0, float(sec))

    saved_sleep, saved_time = G.time.sleep, G.time.time
    G.time.sleep, G.time.time = fake_sleep, fake_time
    try:
        def fake_req(*a, **k):
            return dict(req)

        def fake_hb(session, cid, uid, scoid, session_time, total_time,
                    timelitsec=0, endcaltime="false"):
            hbs.append({"session_time": session_time, "total_time": total_time,
                        "timelitsec": timelitsec, "endcaltime": endcaltime})
            return True

        def fake_read_row(*a, **k):
            return dict(row) if row is not None else None

        def fake_read_cmi(*a, **k):
            return dict(cmi) if cmi is not None else None

        def fake_end(session, uid):
            end_calls.append(uid)

        def _progress(info):
            pg.append(dict(info))
            if progress_cb:
                progress_cb(info)

        r = with_patches({
            "welearn_sco_requirements": fake_req,
            "welearn_time_heartbeat": fake_hb,
            "welearn_read_lesson_state": fake_read_row,
            "welearn_read_cmi": fake_read_cmi,
            "welearn_end_sco": fake_end,
        }, lambda: G.welearn_light_submit(sess, 4395, 13353306, 808153, "sco-1", 81,
                                          unitidx=4, dwell=dwell, progress_cb=_progress,
                                          stop_check=stop_check))
    finally:
        G.time.sleep, G.time.time = saved_sleep, saved_time
    return r, {"session": sess, "hbs": hbs, "ends": end_calls, "progress": pg,
               "clock": clock}


def parse_data(payload):
    """拆出 setscoinfo.data 里的 JSON 主体。"""
    raw = payload.get("data") or ""
    body = raw.split("[INTERACTIONINFO]")[0]
    return json.loads(body)


# ── A. 计分节成功 ─────────────────────────────────────────────────
print("\n[A] welearn_light_submit：计分节按目标正确率直提")
r, rec = run_light()
posts = rec["session"].posts
sets = [p for p in posts if p.get("action") == "setscoinfo"]
saves = [p for p in posts if p.get("action") == "savescoinfo160928"]
check("返回 ok=True / note=light_ok", r.get("ok") is True and r.get("note") == "light_ok",
      (r.get("ok"), r.get("note"), r.get("light_detail")))
check("way1/way2=True、stopped=False、selfcheck=True",
      r.get("way1") is True and r.get("way2") is True and r.get("stopped") is False
      and r.get("selfcheck") is True, (r.get("way1"), r.get("way2"), r.get("selfcheck")))
check("目标正确率沿用传入的 crate=81（不是写死 100）",
      r.get("crate") == 81 and "81" in (r.get("light_detail") or ""), r.get("light_detail"))
check("按 40s 保底等待并正常发心跳（每 15s 左右一次）",
      len(rec["hbs"]) >= 3 and rec["hbs"][0]["session_time"] == "1"
      and rec["hbs"][-1]["session_time"] == "40", rec["hbs"])
check("心跳都带 timelitsec/endcaltime=false，total_time 累加",
      all(h["timelitsec"] == 1800 and h["endcaltime"] == "false" for h in rec["hbs"])
      and int(rec["hbs"][-1]["total_time"]) == 591, rec["hbs"][:2])
check("只发 setscoinfo + savescoinfo160928 两包",
      [p.get("action") for p in posts] == ["setscoinfo", "savescoinfo160928"],
      [p.get("action") for p in posts])
check("setscoinfo: tid=-1 / isend=false", sets and sets[0].get("tid") == "-1"
      and sets[0].get("isend") == "false" and sets[0].get("uid") == 13353306)
payload = parse_data(sets[0]) if sets else {}
cmi_p = payload.get("cmi") or {}
check("cmi: completed / progress=1 / 无交互", cmi_p.get("completion_status") == "completed"
      and cmi_p.get("progress_measure") == "1" and cmi_p.get("interactions") == [],
      {k: cmi_p.get(k) for k in ("completion_status", "progress_measure", "interactions")})
check("cmi.score.scaled=raw=目标 81", cmi_p.get("score") == {"scaled": "81", "raw": "81"},
      cmi_p.get("score"))
check("data 带 [INTERACTIONINFO]，且无任何 learner_response/空格占位",
      "[INTERACTIONINFO]" in sets[0].get("data", "")
      and "learner_response" not in sets[0].get("data", "")
      and "student_response" not in sets[0].get("data", ""), "")
check("savescoinfo160928: crate=81/progress=100/cstatus=completed/status=unknown",
      saves and saves[0].get("crate") == "81" and saves[0].get("progress") == "100"
      and saves[0].get("cstatus") == "completed" and saves[0].get("status") == "unknown"
      and saves[0].get("trycount") == "0", saves[:1])
check("savescoinfo160928: session_time=40 / total_time=591 / endcaltime=false",
      saves and saves[0].get("session_time") == "40" and saves[0].get("total_time") == "591"
      and saves[0].get("endcaltime") == "false", saves[:1])
check("成功详情写明正确率与学时、无作答占位",
      "已完成" in r.get("light_detail", "") and "正确率 81%" in r.get("light_detail", "")
      and "无作答占位" in r.get("light_detail", ""), r.get("light_detail"))
check("结束时调用 end_sco 清理会话", len(rec["ends"]) == 1 and rec["ends"][0] == 13353306,
      rec["ends"])
check("learned_total 用于统计 = 551 + 40", r.get("learned_total") == 591,
      r.get("learned_total"))
check("verified 回读学时 = 00:09:52 → 592s", r.get("verified") == 592, r.get("verified"))


# ── B. 不计分节 / 回读校验 ────────────────────────────────────────
print("\n[B] 回读校验：计分/不计分/坏结果")
r2, rec2 = run_light(
    req={"ok": True, "timelitsec": 1800, "use_seconds": 0, "isscored": False, "error": ""},
    row={"done": True, "iscomplete": "已完成", "learntime": "00:00:41",
         "completetime": "2026-12-27 13:34:48", "crate": "无", "learncount": "1"},
    cmi={"completion": "completed", "progress": "1", "scaled": "85", "interactions": 0},
)
check("不计分节列表 crate=无 也判成功", r2.get("ok") is True and r2.get("isscored") is False,
      (r2.get("ok"), r2.get("light_detail")))
check("不计分节详情明确写“本节不计分/平台显示无”，不谎称写入 85 分",
      "本节不计分" in r2.get("light_detail", "") and "平台正确率列：无" in r2.get("light_detail", ""),
      r2.get("light_detail"))
check("不计分节发包仍不产生 interaction", r2.get("ok") is True and r2.get("elements") == 0)

r3, _ = run_light(row={"done": True, "iscomplete": "已完成", "learntime": "00:00:41",
                       "crate": "0", "completetime": "x", "learncount": "1"},
                  cmi={"completion": "completed", "progress": "1", "scaled": "0", "interactions": 0})
check("计分节回读仍是 0 分 → 不报成功", r3.get("ok") is False and r3.get("note") == "light_failed",
      (r3.get("ok"), r3.get("light_detail")))
check("回读未确认时 selfcheck=False、way1/way2=False",
      r3.get("selfcheck") is False and r3.get("way1") is False and r3.get("way2") is False,
      (r3.get("selfcheck"), r3.get("way1"), r3.get("way2")))

r4, _ = run_light(row={"done": False, "iscomplete": "未完成", "learntime": "00:00:41",
                       "crate": "-", "completetime": "", "learncount": "1"})
check("列表页仍未完成 → 不报成功",
      r4.get("ok") is False and "未确认" in r4.get("light_detail", ""), r4.get("light_detail"))

r5, _ = run_light(cmi=None)
check("cmi 读不到时不能只凭列表页报成功",
      r5.get("ok") is False and r5.get("note") == "light_failed"
      and "回读未确认" in r5.get("light_detail", ""), r5.get("light_detail"))

for _bad_cmi, _label in (
    ({"completion": "completed", "progress": "0", "scaled": "81", "interactions": 0},
     "progress 不是 1"),
    ({"completion": "completed", "progress": "1", "scaled": "81", "interactions": 1},
     "interactions 不是 0"),
):
    _rb, _ = run_light(cmi=_bad_cmi)
    check(f"cmi {_label} → 回读不报成功",
          _rb.get("ok") is False and _rb.get("note") == "light_failed",
          _rb.get("light_detail"))

r6, _ = run_light(cmi={"completion": "completed", "progress": "1", "scaled": "60", "interactions": 0})
check("cmi.scaled 与目标不一致 → 不自欺成功",
      r6.get("ok") is False and r6.get("note") == "light_failed", r6.get("light_detail"))


# ── C. 边界与安全顺序 ─────────────────────────────────────────────
print("\n[C] 边界：startsco 失败/写包被拒/心跳失败/停止/二段补交")
r7, rec7 = run_light(req={"ok": False, "error": "boom"})
check("startsco 失败 → 不发任何写包，返回 light_failed",
      r7.get("ok") is False and rec7["session"].posts == []
      and "startsco 失败" in r7.get("light_detail", ""), r7.get("light_detail"))

r8, rec8 = run_light(responder=lambda d, i: '{"ret":1,"msg":"bad"}')
check("setscoinfo 被拒 → note=light_failed、只发了 1 包（不再发 savescoinfo）",
      r8.get("ok") is False and [p.get("action") for p in rec8["session"].posts] == ["setscoinfo"]
      and r8.get("selfcheck") is False, (r8.get("light_detail"),
                                        [p.get("action") for p in rec8["session"].posts]))
check("setscoinfo 被拒时仍清理 end_sco", len(rec8["ends"]) == 1)

def save_reject(data, i):
    if data.get("action") == "savescoinfo160928":
        return '{"ret":1,"msg":"save rejected"}'
    return '{"ret":0}'

r9, rec9 = run_light(responder=save_reject)
check("savescoinfo160928 被拒 → 不报成功，详情点明保存未接受",
      r9.get("ok") is False and "savescoinfo160928 未返回 ret=0" in r9.get("light_detail", ""),
      r9.get("light_detail"))

# 心跳连续失败：进入第 3 次心跳后放弃，不发写包
hb_count = {"n": 0}
def hb_always_false(*a, **k):
    hb_count["n"] += 1
    return False

saved_sleep, saved_time = G.time.sleep, G.time.time
clock = {"t": 1000.0}
saved_hb = G.welearn_time_heartbeat
sess_hb = ScriptedSession()
ends_hb = []
G.time.sleep = lambda sec: clock.__setitem__("t", clock["t"] + max(0.0, float(sec)))
G.time.time = lambda: clock["t"]
G.welearn_time_heartbeat = hb_always_false
G.welearn_end_sco = lambda session, uid: ends_hb.append(uid)
try:
    r10 = with_patches({
        "welearn_sco_requirements": lambda *a, **k: {
            "ok": True, "timelitsec": 1800, "use_seconds": 0, "isscored": True},
        "welearn_read_lesson_state": lambda *a, **k: None,
        "welearn_read_cmi": lambda *a, **k: None,
    }, lambda: G.welearn_light_submit(sess_hb, 4395, 13353306, 808153, "sco-1", 81))
finally:
    G.time.sleep, G.time.time = saved_sleep, saved_time
    G.welearn_time_heartbeat = saved_hb
check("心跳连续 3 次失败 → 放弃且零写包、end_sco",
      r10.get("ok") is False and "心跳连续 3 次失败" in r10.get("light_detail", "")
      and sess_hb.posts == [] and len(ends_hb) == 1 and hb_count["n"] == 3,
      (r10.get("light_detail"), hb_count["n"], [p.get("action") for p in sess_hb.posts]))

# 等待中途停止
stop_calls = {"n": 0}
def stop_after_three(*a, **k):
    stop_calls["n"] += 1
    return stop_calls["n"] >= 3

r11, rec11 = run_light(stop_check=stop_after_three)
check("等待中 stop_check=True → stopped=True / note=light_stopped / zero 写包",
      r11.get("stopped") is True and r11.get("note") == "light_stopped"
      and r11.get("ok") is False and rec11["session"].posts == []
      and r11.get("selfcheck") is None,
      (r11.get("note"), r11.get("stopped"), r11.get("selfcheck"),
       [p.get("action") for p in rec11["session"].posts]))
check("停止分支也调用 end_sco", len(rec11["ends"]) == 1)

# isAutoCommit 二段式：第一次 save 回 true+seconds=5，第二次 save 回 false
state_auto = {"save_n": 0}
def responder_auto(data, i):
    if data.get("action") == "setscoinfo":
        return '{"ret":0}'
    if data.get("action") == "savescoinfo160928":
        state_auto["save_n"] += 1
        if state_auto["save_n"] == 1:
            return '{"ret":0,"seconds":5,"isAutoCommit":"true"}'
        return '{"ret":0,"isAutoCommit":"false"}'
    return '{"ret":0}'

r12, rec12 = run_light(responder=responder_auto)
posts12 = rec12["session"].posts
sets12 = [p for p in posts12 if p.get("action") == "setscoinfo"]
saves12 = [p for p in posts12 if p.get("action") == "savescoinfo160928"]
check("isAutoCommit=true → 自动补 setscoinfo(isend=true) + 再保存一次",
      r12.get("ok") is True and len(sets12) == 2 and len(saves12) == 2
      and sets12[0].get("isend") == "false" and sets12[1].get("isend") == "true",
      [(p.get("action"), p.get("isend")) for p in posts12])
check("二段补交 seconds=5 计入 total_time：591 → 596",
      saves12 and saves12[0].get("total_time") == "591" and saves12[-1].get("total_time") == "596"
      and r12.get("auto_commit") is True and r12.get("way3") is True,
      [s.get("total_time") for s in saves12])
check("二段补交后 learned_total 同步为 596", r12.get("learned_total") == 596,
      r12.get("learned_total"))


# ── D. worker 集成：只在旧流程没提交时兜底 ────────────────────────
print("\n[D] _curriculum_worker：旧流程失败才兜底，沿用目标正确率")
def run_worker(old_note, crate=81):
    lesson = {"id": "sco-1", "location": "Unit1 Writing", "iscomplete": "未完成", "crate": ""}
    lessons = [(4, lesson)]
    app = types.SimpleNamespace(
        selected_cid=4395, uid=13353306, classid=808153, session=object(),
        curriculum_duration=120, curriculum_rate=crate, curriculum_random=False,
        curriculum_max_threads=1, lesson_cap=0, daily_lesson_cap=0,
        cooldown_every=0, cooldown_range=(1, 2), big_break_every=0,
        big_break_range=(1, 2), allow_redo_done=False, lesson_only=False,
        stop_requested=False, _config={}, _selected_scids={"sco-1"},
        units=[], message_queue=Queue())
    calls = {"fallback": [], "old": []}

    def fake_old(session, cid, uid, classid, scoid, cr, **kw):
        calls["old"].append({"scoid": scoid, "crate": cr, "kw": kw})
        if old_note:
            return {
                "note": old_note, "way1": False, "way2": False, "stopped": False,
                "elapsed": 0, "target": 0, "verified": None, "base": 0, "capped": False,
                "selfcheck": False, "selfcheck_detail": "old not submitted",
                "sco_type": "pagecontrol", "elements": 0, "timelitsec": 0,
                "learned_total": 0, "parse_err": "旧流程解析不了" if old_note == "unsupported" else "",
                "manual_types": ["写作"] if old_note == "manual" else [],
                "writing_error": "等待 AI 批阅超时" if old_note == "writing_failed" else "",
            }
        return {
            "note": "", "way1": True, "way2": True, "stopped": False,
            "elapsed": 120, "target": 120, "verified": 120, "base": 0, "capped": False,
            "selfcheck": True, "selfcheck_detail": "objective ok",
            "sco_type": "objective", "elements": 1, "timelitsec": 0, "learned_total": 120,
        }

    def fake_light(session, cid, uid, classid, scoid, cr, **kw):
        calls["fallback"].append({"scoid": scoid, "crate": cr, "kw": kw})
        return {
            "ok": True, "note": "light_ok", "light_submit": True,
            "light_detail": f"已完成｜正确率 {cr}%（平台回读 {cr}）｜学时 00:01:15｜无作答占位",
            "crate": cr, "isscored": True, "elapsed": 40, "target": 40, "verified": 75,
            "base": 35, "capped": False, "platform_capped": False, "timelitsec": 900,
            "way1": True, "way2": True, "stopped": False, "auto_commit": False,
            "way3": False, "selfcheck": True, "selfcheck_detail": "light ok",
            "sco_type": "light", "elements": 0, "learned_total": 75,
        }

    with_patches({
        "in_active_window": lambda ts=None: (True, ""),
        "_collect_lessons": lambda a, **k: (lessons, ""),
        "_lesson_done": lambda c: False,
        "_clone_session": lambda s: object(),
        "welearn_check_gates": lambda *a, **k: (False, ""),
        "_quota_today": lambda cfg: {"lessons": 0, "seconds": 0},
        "_quota_add": lambda cfg, **kw: {"lessons": 1, "seconds": 75},
        "welearn_curriculum_submit": fake_old,
        "welearn_light_submit": fake_light,
    }, lambda: G._curriculum_worker(app))
    return calls, app.message_queue.items


for _note in ("manual", "unsupported"):
    _calls, _msgs = run_worker(_note)
    _text = "\n".join(str(m.get("text") or "") for m in _msgs)
    _done = [m for m in _msgs if m.get("type") == "lane_done"]
    check(f"旧流程 note={_note} → 触发轻量直提且沿用目标 81%",
          len(_calls["fallback"]) == 1 and _calls["fallback"][0]["crate"] == 81
          and _calls["fallback"][0]["scoid"] == "sco-1"
          and "改用轻量直提：目标正确率 81%" in _text,
          (_calls["fallback"], [t for t in _text.splitlines() if "轻量" in t]))
    check(f"note={_note} → 不再按旧分支写跳过/需人工/中止提示",
          "这节没提交" not in _text and "脚本已跳过、没有自动提交" not in _text
          and "已中止本节，未写入 0 分占位记录" not in _text, "")
    check(f"note={_note} → 只记成功（无 log_error），lane_done 非 unsupported",
          not any(m.get("type") == "log_error" for m in _msgs)
          and _done and _done[0].get("unsupported") in (None, False)
          and _done[0].get("way1") is True and _done[0].get("way2") is True,
          [m.get("type") for m in _msgs])
    check(f"note={_note} → 日志写明轻量直提完成、无占位，汇总计数 1",
          "轻量直提✓ 已完成｜正确率 81%" in _text
          and "其中 1 节走轻量直提兜底" in _text
          and any(m.get("type") == "curriculum_complete" and m.get("way1_ok") == 1
                  and m.get("way2_ok") == 1 and m.get("stopped") is False for m in _msgs),
          [t for t in _text.splitlines() if "直提" in t or "跳过" in t])

# v4.8.2：写作已经开始提交/批阅，不能再用“空 interactions + 目标分”覆盖。
_calls_w, _msgs_w = run_worker("writing_failed")
_text_w = "\n".join(str(m.get("text") or "") for m in _msgs_w)
_done_w = [m for m in _msgs_w if m.get("type") == "lane_done"]
check("写作失败不走轻量直提（不覆盖已提交的作文/批阅）",
      _calls_w["fallback"] == [] and len(_calls_w["old"]) == 1,
      (_calls_w["fallback"], len(_calls_w["old"])))
check("写作失败按失败记账，而不是按跳过",
      _done_w and _done_w[0].get("way1") is False and _done_w[0].get("way2") is False
      and _done_w[0].get("unsupported") is False
      and any(m.get("type") == "curriculum_complete" and m.get("way1_fail") == 1
              and m.get("way2_fail") == 1 for m in _msgs_w)
      and "轻量直提✓" not in _text_w,
      ([m for m in _msgs_w if m.get("type") in ("lane_done", "curriculum_complete")],
       [t for t in _text_w.splitlines() if "直提" in t or "写作" in t]))

_calls_n, _msgs_n = run_worker("")
check("正常客观题成功 → 不触发轻量直提，仍走老路",
      _calls_n["fallback"] == [] and len(_calls_n["old"]) == 1
      and "答题记录✓ 进度保存✓" in "\n".join(str(m.get("text") or "") for m in _msgs_n),
      (_calls_n["fallback"], [m.get("text") for m in _msgs_n if m.get("text")]))
check("正常客观题日志出现“平台确认✓”，不出现轻量直提字样",
      "平台确认✓ objective ok" in "\n".join(str(m.get("text") or "") for m in _msgs_n)
      and "轻量直提" not in "\n".join(str(m.get("text") or "") for m in _msgs_n), "")

# 随机正确率范围也沿用 worker 结果，而不是 helper 自己再 random
_calls_r, _msgs_r = run_worker("manual", crate=68)
check("目标正确率直接用 worker 传入值（示例 68），helper 不写死 85/100",
      _calls_r["old"][0]["crate"] == 68 and _calls_r["fallback"][0]["crate"] == 68,
      (_calls_r["old"][0]["crate"], _calls_r["fallback"][0]["crate"]))


# ── E. 源码级断言 ─────────────────────────────────────────────────
print("\n[E] 源码级：协议、旧路径不动、无占位")
src_light = inspect.getsource(G.welearn_light_submit)
src_worker = inspect.getsource(G._curriculum_worker)
src_submit = inspect.getsource(G.welearn_curriculum_submit)
_ver = tuple(int(x) for x in G.APP_VERSION.split("."))
check("APP_VERSION 不低于 4.8.0", _ver >= (4, 8, 0), G.APP_VERSION)
check("轻量协议：startsco→等真实时间→setscoinfo→savescoinfo160928",
      "welearn_sco_requirements" in src_light
      and src_light.index("welearn_sco_requirements") < src_light.index('action": "setscoinfo"')
      < src_light.index('"action": "savescoinfo160928"'), "")
check("等待 40s 保底 + 每 15s 心跳，且检查 stop_check",
      "wait_target = 40.0 if dwell is None" in src_light
      and "elapsed - last_hb >= 15.0" in src_light and "stop_check()" in src_light, "")
check("空 interactions、completed、progress=1、scaled/raw=str(crate)",
      '"interactions": []' in src_light and '"completion_status": "completed"' in src_light
      and '"progress_measure": "1"' in src_light
      and '"score": {"scaled": str(crate), "raw": str(crate)}' in src_light, "")
check("setscoinfo 被拒即 return，绝不单独发 savescoinfo",
      "if not way1:" in src_light and "return False, False, False" in src_light
      and src_light.index("if not way1:") < src_light.index('data={"action": "savescoinfo160928"'), "")
check("data 只带 [INTERACTIONINFO] 空尾，不拼任何 learner_response",
      'full_data = json.dumps(data_obj, ensure_ascii=False) + "[INTERACTIONINFO]"' in src_light
      and "learner_response" not in src_light and "student_response" not in src_light, "")
check("回读以列表页 done + crate 为准；不计分节不要求 crate 等于目标",
      "welearn_read_lesson_state" in src_light and "welearn_read_cmi" in src_light
      and "score_ok = (not isscored) or (row_crate == str(crate))" in src_light, "")
check("worker 仅在旧 note 为 manual/unsupported 时兜底，writing_failed 被排除",
      '_old_note in ("unsupported", "manual")' in src_worker
      and '("unsupported", "manual", "writing_failed")' not in src_worker
      and src_worker.index("welearn_curriculum_submit") < src_worker.index("welearn_light_submit"), "")
check("worker 把同一个 crate 传给轻量兜底",
      "session, cid, uid, classid, scoid, crate,\n                    unitidx=unit_i" in src_worker, "")
check("旧 welearn_curriculum_submit 的空格占位防护仍在（未被本版破坏）",
      "or ' '" not in inspect.getsource(G.generate_interactions)
      and "classify_submission_elements" in src_submit, "")
check("代码注释明确非计分节显示“无/不显示”是平台规则",
      "不计分" in src_light and "不是提交失败" in src_light, "")

print("\n" + "=" * 60)
print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
if FAIL:
    print("失败清单：")
    for _n in FAIL:
        print("  -", _n)
    sys.exit(1)
print("全部通过")
print("=" * 60)
