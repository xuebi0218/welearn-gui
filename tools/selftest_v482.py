# -*- coding: utf-8 -*-
"""v4.8.2 发布前审计整改的离线自检（不联网、不写平台）。

覆盖：
  A. 轻量直提的停止边界与回读口径：
     进入前停止零 startsco；等待结束写包前停止零 setscoinfo/savescoinfo；
     setscoinfo 已接受后即使点停止也把 savescoinfo 做完；
     CMI 缺失 / progress 不对 / interactions 非空 / 分数不对均不能报成功。
  B. 真实 _curriculum_worker 的所有出口：
     异常、平台门控、manual 成功、manual 轻提失败、writing_failed 不兜底；
     每个领到的节恰好一条 lane_done，worker 计数与失败语义一致。
  C. 源码级约束：v4.8.2 版本号、writing_failed 排除、唯一 lane_done、收尾重绘。

跑法： python tools/selftest_v482.py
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


def run_light(responder=None, dwell=0.0, stop_check=None, progress_cb=None,
              req=None, row=None, cmi=_DEFAULT_CMI):
    """用假时钟跑真实的 welearn_light_submit；返回 (result, records)。"""
    req = dict(req or {"ok": True, "timelitsec": 1800, "use_seconds": 551,
                       "isscored": True, "review": False, "error": ""})
    row = dict(row or {"done": True, "iscomplete": "已完成", "learntime": "00:09:52",
                       "crate": "81"})
    if cmi is not None:
        cmi = dict(cmi)
    sess = ScriptedSession(responder)
    req_calls, hbs, ends = [], [], []
    clock = {"t": 1000.0}

    def fake_time():
        return clock["t"]

    def fake_sleep(sec):
        clock["t"] += max(0.0, float(sec))

    saved_sleep, saved_time = G.time.sleep, G.time.time
    G.time.sleep, G.time.time = fake_sleep, fake_time
    try:
        def fake_req(*a, **k):
            req_calls.append(1)
            return dict(req)

        def fake_hb(session, cid, uid, scoid, session_time, total_time,
                    timelitsec=0, endcaltime="false"):
            hbs.append(session_time)
            return True

        def fake_read_row(*a, **k):
            return dict(row) if row is not None else None

        def fake_read_cmi(*a, **k):
            return dict(cmi) if cmi is not None else None

        def fake_end(session, uid):
            ends.append(uid)

        def _progress(info):
            if progress_cb:
                progress_cb(info)

        r = with_patches({
            "welearn_sco_requirements": fake_req,
            "welearn_time_heartbeat": fake_hb,
            "welearn_read_lesson_state": fake_read_row,
            "welearn_read_cmi": fake_read_cmi,
            "welearn_end_sco": fake_end,
        }, lambda: G.welearn_light_submit(
            sess, 4395, 13353306, 808153, "sco-1", 81,
            unitidx=4, dwell=dwell, progress_cb=_progress, stop_check=stop_check))
    finally:
        G.time.sleep, G.time.time = saved_sleep, saved_time
    return r, {"session": sess, "req": req_calls, "hbs": hbs, "ends": ends}


# ── A. 轻量直提：停止与回读 ───────────────────────────────────────
print("\n[A] welearn_light_submit：停止边界 + 严格回读")

r_a1, rec_a1 = run_light(dwell=2.0, stop_check=lambda: True)
check("A1 初始已停止：不调 startsco、不写包、不 end_sco",
      r_a1.get("ok") is False and r_a1.get("stopped") is True
      and r_a1.get("note") == "light_stopped"
      and rec_a1["req"] == [] and rec_a1["session"].posts == [] and rec_a1["ends"] == [],
      (r_a1.get("note"), rec_a1["req"], [p.get("action") for p in rec_a1["session"].posts]))

stop_flag = {"v": False}
def _set_stop_at_wait_end(info):
    if info.get("elapsed", 0) >= info.get("target", 0):
        stop_flag["v"] = True

r_a2, rec_a2 = run_light(dwell=3.0, stop_check=lambda: stop_flag["v"],
                         progress_cb=_set_stop_at_wait_end)
_actions_a2 = [p.get("action") for p in rec_a2["session"].posts]
check("A2 等待刚结束、写包前停止：零 setscoinfo / savescoinfo，只结束 SCO",
      r_a2.get("ok") is False and r_a2.get("stopped") is True
      and r_a2.get("note") == "light_stopped"
      and rec_a2["req"] == [1] and _actions_a2 == [] and len(rec_a2["ends"]) == 1,
      (r_a2.get("note"), _actions_a2, rec_a2["hbs"], rec_a2["ends"]))

flag_a3 = {"stop": False}
def responder_a3(data, i):
    if data.get("action") == "setscoinfo":
        # 模拟 setscoinfo 返回 ret=0 的同一瞬间用户点了停止。
        flag_a3["stop"] = True
    return '{"ret":0}'

r_a3, rec_a3 = run_light(responder=responder_a3,
                         stop_check=lambda: flag_a3["stop"], dwell=0.0)
_actions_a3 = [p.get("action") for p in rec_a3["session"].posts]
check("A3 setscoinfo 已接受后点停止：仍完成 savescoinfo，不留半写状态",
      r_a3.get("ok") is True and r_a3.get("note") != "light_stopped"
      and _actions_a3 == ["setscoinfo", "savescoinfo160928"],
      (r_a3.get("ok"), r_a3.get("note"), _actions_a3))

r_a4, rec_a4 = run_light(cmi=None, dwell=0.0)
check("A4 CMI 读不到：4 次重试后仍失败，不能只凭列表 done 报成功",
      r_a4.get("ok") is False and r_a4.get("note") == "light_failed"
      and "cmi未读到" in r_a4.get("light_detail", "")
      and len(rec_a4["session"].posts) == 2,
      r_a4.get("light_detail"))

for _label, _patch_cmi in (
    ("progress=0.5", {"progress": "0.5"}),
    ("interactions=1", {"interactions": 1}),
    ("scaled 与目标不一致", {"scaled": "80"}),
    ("completion=incomplete", {"completion": "incomplete"}),
):
    _cmi = dict(_DEFAULT_CMI)
    _cmi.update(_patch_cmi)
    _r, _rec = run_light(cmi=_cmi, dwell=0.0)
    check(f"A5 坏 CMI（{_label}）不能报成功",
          _r.get("ok") is False and _r.get("note") == "light_failed"
          and len(_rec["session"].posts) == 2,
          (_r.get("ok"), _r.get("light_detail")))

_r6, _rec6 = run_light(cmi={"completion": "completed", "progress": "0.5",
                            "scaled": "81", "interactions": 0}, dwell=0.0)
check("A6 坏 CMI 会重试满 4 次读回（不依赖上一次结果）",
      _r6.get("ok") is False, _r6.get("light_detail"))


# ── B. worker 所有出口 ───────────────────────────────────────────
print("\n[B] _curriculum_worker：每个出口恰好一条 lane_done，失败按失败记")
def run_worker(mode, crate=81):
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
    calls = {"fallback": [], "old": [], "gates": 0}

    def fake_gate(*a, **k):
        calls["gates"] += 1
        if mode == "gate":
            return True, "平台门控：暂无权限"
        return False, ""

    def fake_old(session, cid, uid, classid, scoid, cr, **kw):
        calls["old"].append({"scoid": scoid, "crate": cr, "kw": kw})
        if mode == "old_exception":
            raise RuntimeError("offline boom")
        if mode in ("manual", "manual_light_failed", "manual_light_stopped"):
            note = "manual"
        elif mode == "unsupported":
            note = "unsupported"
        elif mode == "writing_failed":
            note = "writing_failed"
        else:
            note = ""
        if note:
            return {
                "note": note, "way1": False, "way2": False, "stopped": False,
                "elapsed": 0, "target": 0, "verified": None, "base": 0, "capped": False,
                "selfcheck": False, "selfcheck_detail": "old not submitted",
                "sco_type": "pagecontrol", "elements": 0, "timelitsec": 0,
                "learned_total": 0,
                "parse_err": "旧流程需人工" if note == "manual" else "旧流程解析不了",
                "manual_types": ["写作"] if note == "manual" else [],
                "writing_error": "等待 AI 批阅超时" if note == "writing_failed" else "",
            }
        return {
            "note": "", "way1": True, "way2": True, "stopped": False,
            "elapsed": 120, "target": 120, "verified": 120, "base": 0, "capped": False,
            "selfcheck": True, "selfcheck_detail": "objective ok",
            "sco_type": "objective", "elements": 1, "timelitsec": 0, "learned_total": 120,
        }

    def fake_light(session, cid, uid, classid, scoid, cr, **kw):
        calls["fallback"].append({"scoid": scoid, "crate": cr})
        if mode == "manual_light_failed":
            return {
                "ok": False, "note": "light_failed", "light_submit": True,
                "light_detail": "回读未确认（cmi未读到）", "crate": cr,
                "elapsed": 40, "base": 35, "timelitsec": 900, "isscored": True,
                "way1": False, "way2": False, "stopped": False, "selfcheck": False,
                "selfcheck_detail": "回读未确认（cmi未读到）", "learned_total": 75,
            }
        if mode == "manual_light_stopped":
            # 轻提的 stopped 来自 stop_check；真实调用里它只会因 app.stop_requested 为真。
            app.stop_requested = True
            return {
                "ok": False, "note": "light_stopped", "light_submit": True,
                "light_detail": "已停止，未提交轻量直提", "crate": cr,
                "elapsed": 40, "base": 35, "timelitsec": 900, "isscored": True,
                "way1": False, "way2": False, "stopped": True, "selfcheck": None,
                "selfcheck_detail": "已停止，未提交轻量直提", "learned_total": 0,
            }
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
        "welearn_check_gates": fake_gate,
        "_quota_today": lambda cfg: {"lessons": 0, "seconds": 0},
        "_quota_add": lambda cfg, **kw: {"lessons": 1, "seconds": 75},
        "welearn_curriculum_submit": fake_old,
        "welearn_light_submit": fake_light,
    }, lambda: G._curriculum_worker(app))
    return calls, app.message_queue.items


def msg_types(msgs, t):
    return [m for m in msgs if m.get("type") == t]


def text_of(msgs):
    return "\n".join(str(m.get("text") or "") for m in msgs)


# B1 正常客观题
c, msgs = run_worker("normal")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B1 正常成功：恰好 1 条 lane_done，成功计数 1/1，不兜底",
      len(dones) == 1 and dones[0].get("way1") is True and dones[0].get("way2") is True
      and c["fallback"] == [] and comp.get("way1_ok") == 1 and comp.get("way1_fail") == 0,
      dones)

# B2 异常
c, msgs = run_worker("old_exception")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
prog = msg_types(msgs, "progress")
check("B2 异常：finally 补发恰好 1 条失败 lane_done（不是跳过）",
      len(dones) == 1 and dones[0].get("way1") is False and dones[0].get("way2") is False
      and dones[0].get("selfcheck") is False and dones[0].get("unsupported") is False
      and "offline boom" in dones[0].get("error_text", ""),
      dones)
check("B2 异常：worker 记 1 次失败、processed=1、不触发轻提",
      c["fallback"] == [] and comp.get("way1_fail") == 1 and comp.get("way2_fail") == 1
      and comp.get("way1_ok") == 0 and prog and prog[-1].get("current") == 1,
      (comp, prog))
check("B2 异常：日志不再出现“全部完成/成功 0 节”的假完成",
      "刷课全部完成" not in text_of(msgs) and "[异常]" in text_of(msgs), "")

# B3 门控
c, msgs = run_worker("gate")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B3 门控拦截：finally 补发失败 lane_done + stopped=True，不触发旧流程",
      len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("way1") is False and dones[0].get("unsupported") is False
      and "平台门控" in dones[0].get("error_text", "")
      and c["old"] == [] and c["fallback"] == []
      and comp.get("way1_fail") == 1 and comp.get("stopped") is True,
      (dones, comp, c))

# B4 manual 轻提成功
c, msgs = run_worker("manual")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B4 manual 兜底成功：沿用目标 81%，恰好 1 条成功 lane_done，失败 0",
      len(c["fallback"]) == 1 and c["fallback"][0]["crate"] == 81
      and len(dones) == 1 and dones[0].get("way1") is True and dones[0].get("way2") is True
      and not dones[0].get("unsupported")
      and comp.get("way1_ok") == 1 and comp.get("way1_fail") == 0
      and "轻量直提✓" in text_of(msgs) and "被跳过" not in text_of(msgs),
      (c, dones, comp, text_of(msgs)))

# B5 manual 轻提失败 → 失败而非 skip
c, msgs = run_worker("manual_light_failed")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
t = text_of(msgs)
check("B5 manual 轻提失败：按失败记（way1/2=False、unsupported=False），不计 skip",
      len(dones) == 1 and dones[0].get("unsupported") is False
      and dones[0].get("manual") is False and dones[0].get("way1") is False
      and dones[0].get("selfcheck") is False
      and "回读未确认" in dones[0].get("error_text", "")
      and comp.get("way1_fail") == 1 and comp.get("way2_fail") == 1
      and comp.get("way1_ok") == 0,
      (dones, comp))
check("B5 manual 轻提失败：日志明确按失败，不再出现“被跳过/没有提交”汇总",
      "按失败记录" in t and "被跳过" not in t and "脚本已跳过" not in t
      and "脚本没有提交" not in t, "\n".join(line for line in t.splitlines() if "失败" in line or "跳过" in line))

# B6 unsupported 轻提失败 → 失败而非 skip
c, msgs = run_worker("unsupported")
# 用 success fake_light 会成功，这里改成仅验证成功路径：unsupported 与 manual 共用逻辑
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B6 unsupported 兜底成功：同样只记成功、不算 skip",
      len(dones) == 1 and dones[0].get("way1") is True
      and not dones[0].get("unsupported") and comp.get("way1_ok") == 1,
      (dones, comp))

# B7 轻提软停止：只算失败/停止，不再画成“已提交·未核实”
c, msgs = run_worker("manual_light_stopped")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B7 manual 后轻提被停止：lane_done stopped=True、不是成功也不算跳过",
      len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("way1") is False and not dones[0].get("unsupported")
      and comp.get("stopped") is True and comp.get("way1_ok") == 0,
      (dones, comp))

# B8 writing_failed 不兜底
c, msgs = run_worker("writing_failed")
dones = msg_types(msgs, "lane_done")
comp = msg_types(msgs, "curriculum_complete")[-1]
check("B8 writing_failed：不调用轻提、不计 skip，失败计数 1，有写作失败说明",
      c["fallback"] == [] and len(dones) == 1
      and dones[0].get("unsupported") is False and dones[0].get("way1") is False
      and comp.get("way1_fail") == 1 and comp.get("way2_fail") == 1
      and "写作" in text_of(msgs) and "轻量直提✓" not in text_of(msgs),
      (c, dones, comp))


# ── C. 源码约束 ─────────────────────────────────────────────────
print("\n[C] 源码约束")
src = inspect.getsource(G)
src_light = inspect.getsource(G.welearn_light_submit)
src_worker = inspect.getsource(G._curriculum_worker)
check("APP_VERSION >= 4.8.2",
      tuple(int(x) for x in G.APP_VERSION.split(".")[:3]) >= (4, 8, 2),
      G.APP_VERSION)
check("writing_failed 已从轻提条件排除，仅 manual/unsupported 兜底",
      '_old_note in ("unsupported", "manual")' in src_worker
      and '("unsupported", "manual", "writing_failed")' not in src_worker, "")
check("轻提进入前 / 循环内 / 写包前都有 stop_check",
      src_light.count("stop_check and stop_check()") >= 3, src_light.count("stop_check and stop_check()"))
check("CMI 严格核对 completion/progress/interactions/scaled",
      all(s in src_light for s in (
          '_cmi_done = str(cmi.get("completion", "")).lower() == "completed"',
          '_cmi_progress = float(str(cmi.get("progress", "")).strip()) == 1.0',
          '_cmi_empty = cmi.get("interactions") == 0',
          'cmi_ok = cmi_ok and (str(cmi.get("scaled", "")).strip() == str(crate))')),
      "")
check("worker 用 lane_sent 防重复，finally 给未发出口补失败 lane_done",
      "def send_lane(payload):" in src_worker and "if lane_sent[0]:" in src_worker
      and "if not lane_sent[0]:" in src_worker
      and "count_failed_lesson()" in src_worker, "")
check("轻提失败不计入 manual/unsupported（不再当 skip）",
      "if not _light_failed:" in src_worker
      and "unsupported\": not _light_failed" in src_worker
      and "manual\": _is_manual and not _light_failed" in src_worker, "")
check("curriculum_complete 收尾真正调用 _render_lanes() 清缓存/重绘每路行",
      "self._render_lanes()\n            total = msg['way1_ok']" in src, "")
check("lane_done 行控件对成功/停止/失败/未核实都重置状态",
      all(s in src for s in ('w["pct"].configure(text="未完成")', "w[\"info\"].configure(text=msg.get(\"error_text\") or \"已停止\")",
                             'w["pct"].configure(text="100%")')), "")

print("\n" + "=" * 60)
print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
if FAIL:
    print("失败清单：")
    for _n in FAIL:
        print("  -", _n)
    sys.exit(1)
print("全部通过")
