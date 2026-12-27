# -*- coding: utf-8 -*-
"""v4.7.6 刷课节奏限制改为“只提醒、不拦截”的离线回归自检（不联网、不写平台）。

覆盖：
  A. _quota_advice_text 单日建议仅产出提醒文案，不返回可拦截的额度；
  B. 真实 welearn_curriculum_submit（假网络/假 AI）：lesson_cap 不截断目标时长，
     只置 lesson_cap_advisory；默认 duration_cap=0 不截断；显式正数才截断；
     平台 timelitsec 封顶仍单独标记为 platform_capped；
  C. 真实 _curriculum_worker：非时段继续跑、超过单日建议不切片、超过 4 路照常并行、
     休息只提醒不 sleep、lesson_cap 原样传入；全部用假 session/假提交；
  D. 真实 _time_worker：非时段继续跑、超过单日建议仍处理全部、无强制 sleep；
  E. 源码级：旧拦截/截断/强制等待代码已删除，版本号已更新。

跑法： python tools/selftest_v476.py
"""
import inspect
import json
import threading
import types
from pathlib import Path

import sys

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src'
sys.path.insert(0, str(SRC))
import welearn_gui as G  # noqa: E402

RAW = HERE.parent / 'docs' / 'recon' / 'record_zero_20261227_001744' / 'raw'
WRI_HTML = RAW / 'sco_m-1-2-27.html'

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
        self.encoding = 'utf-8'


class CaptureSession:
    def __init__(self):
        self.posts = []

    def post(self, url, data=None, **kw):
        self.posts.append(dict(data or {}))
        return Resp('{"ret":0}')

    def get(self, url, **kw):
        return Resp('')


class Queue:
    def __init__(self):
        self.items = []
        self.lock = threading.Lock()

    def put(self, item):
        with self.lock:
            self.items.append(item)


# ── A. 单日建议只提醒 ─────────────────────────────────────────────
print("\n[A] _quota_advice_text 只产出提醒")
lvl, txt = G._quota_advice_text(99, 0, 99)
check("cap=0 → 不提醒、空文案", lvl == "log" and txt == "", (lvl, txt))
lvl, txt = G._quota_advice_text(24, 24, 50)
check("已达建议单日 → log_warning 且写明继续",
      lvl == "log_warning" and "达到建议单日 24 节" in txt and "继续" in txt, txt)
lvl, txt = G._quota_advice_text(20, 24, 10)
check("预计超过建议单日 → log_warning 且写明不截断/拦截",
      lvl == "log_warning" and "仅提醒" in txt and "不会截断或拦截" in txt, txt)
lvl, txt = G._quota_advice_text(5, 24, 10)
check("未超建议 → info 提醒仅作参考",
      lvl == "log" and "仅作提醒" in txt and "不拦截" in txt, txt)
lvl, txt = G._quota_advice_text("bad", "bad", "bad")
check("非法输入不外抛", lvl == "log" and txt == "", (lvl, txt))


# ── B. 真实 submit：lesson_cap 只提醒，不截断 ────────────────────
print("\n[B] welearn_curriculum_submit：lesson_cap / duration_cap / 平台封顶")
have_fixture = WRI_HTML.exists()
check("真实写作课件样本存在", have_fixture, WRI_HTML)


def run_real_submit(learntime, lesson_cap=420, duration_cap=0, req_lit=0, req_used=0):
    wri_html = WRI_HTML.read_text(encoding="utf-8", errors="ignore")
    sess = CaptureSession()
    progress = []
    hb_calls = []

    def fake_submit(session, cid, scoid, control, essay_text, index=0, referer=None, timeout=45):
        return {'ok': True, 'emp_eid': '654409', 'eguid': '4395_m-1-2-27_0',
                'agent': 'qwen_cet4'}

    def fake_wait(session, emp_eid, agent, referer=None, timeout=120,
                  poll_interval=2.0, stop_check=None):
        return {'ok': True, 'score': 93, 'score_float': 93.33, 'remark': 'ok',
                'emp_eid': emp_eid, 'agent': agent, 'status': '2', 'elapsed': 0.1}

    def fake_req(*a, **k):
        return {'ok': True, 'timelitsec': req_lit, 'use_seconds': req_used,
                'review': False, 'isscored': True}

    def fake_hb(session, cid, uid, scoid, elapsed, total, **kw):
        hb_calls.append((elapsed, total, kw))
        return True

    patches = {
        'welearn_get_sco_addr': lambda session, cid, scoid: ('https://example.test/main.html', ''),
        '_fetch_sco_template_detail': lambda session, url: (wri_html, ''),
        'welearn_sco_requirements': fake_req,
        'welearn_time_heartbeat': fake_hb,
        'welearn_writing_submit_essay': fake_submit,
        'welearn_writing_wait_result': fake_wait,
        'welearn_verify_learntime': lambda *a, **k: learntime,
        'welearn_selfcheck': lambda *a, **k: (True, 'mock ok'),
        'welearn_end_sco': lambda *a, **k: True,
    }
    saved_sleep = G.time.sleep
    G.time.sleep = lambda *a, **k: None
    try:
        r = with_patches(patches, lambda: G.welearn_curriculum_submit(
            sess, 4395, 13353306, 798296, 'm-1-2-27', 77, learntime=learntime,
            unitidx=1, adaptive=False, lesson_cap=lesson_cap, duration_cap=duration_cap,
            progress_cb=lambda info: progress.append(dict(info))))
    finally:
        G.time.sleep = saved_sleep
    return r, sess, progress, hb_calls


if have_fixture:
    r, sess, progress, hb_calls = run_real_submit(1200, lesson_cap=420)
    check("目标 1200s 未被 lesson_cap=420 截断",
          r.get("target") == 1200 and r.get("elapsed") == 1200, (r.get("target"), r.get("elapsed")))
    check("lesson_cap 只打建议标记", r.get("lesson_cap_advisory") is True
          and r.get("suggested_lesson_cap") == 420 and r.get("capped") is False,
          (r.get("lesson_cap_advisory"), r.get("suggested_lesson_cap"), r.get("capped")))
    check("进度回调目标也是 1200", bool(progress) and progress[0].get("target") == 1200,
          progress[:1])
    check("仍写入真实分数 93，且为官方两包",
          r.get("cmi_scaled") == "93" and r.get("way1") is True and r.get("way2") is True
          and {p.get("action") for p in sess.posts} == {"setscoinfo", "savescoinfo160928"},
          (r.get("cmi_scaled"), list({p.get("action") for p in sess.posts})))
    sv = [p for p in sess.posts if p.get("action") == "savescoinfo160928"][0]
    check("落库 session_time=1200（按用户设定跑满）", sv.get("session_time") == "1200",
          sv.get("session_time"))
    check("默认 duration_cap=0 不截断，platform_capped=False",
          r.get("capped") is False and r.get("platform_capped") is False,
          (r.get("capped"), r.get("platform_capped")))

    r2, sess2, pg2, hb2 = run_real_submit(1200, lesson_cap=420, duration_cap=300)
    check("显式 duration_cap=300 才由调用方截断并标记 capped",
          r2.get("target") == 300 and r2.get("capped") is True
          and r2.get("lesson_cap_advisory") is True,
          (r2.get("target"), r2.get("capped"), r2.get("lesson_cap_advisory")))

    r3, sess3, pg3, hb3 = run_real_submit(600, lesson_cap=420, req_lit=300, req_used=0)
    check("平台 timelitsec=300 封顶：target=300，标 platform_capped 而非工具 capped",
          r3.get("target") == 300 and r3.get("platform_capped") is True
          and r3.get("platform_cap") == 300 and r3.get("capped") is False,
          (r3.get("target"), r3.get("platform_capped"), r3.get("platform_cap"), r3.get("capped")))

    r4, sess4, pg4, hb4 = run_real_submit(0, lesson_cap=0)
    check("写作题 learntime=0 正常流程不受影响",
          r4.get("cmi_scaled") == "93" and r4.get("lesson_cap_advisory") is False,
          (r4.get("cmi_scaled"), r4.get("lesson_cap_advisory")))


# ── C. worker 运行时：不拦截 / 不切片 / 并行 / 无强制 sleep ──────
print("\n[C] _curriculum_worker：提醒不拦截、6 路并行、无强制休息")
lessons = [(0, {"id": "s%d" % i, "location": "Unit1 Lesson%d" % (i + 1),
                "iscomplete": "未完成", "crate": ""}) for i in range(6)]
app = types.SimpleNamespace(
    selected_cid=4395, uid=13353306, classid=798296, session=object(),
    curriculum_duration=1200, curriculum_rate=88, curriculum_random=False,
    curriculum_max_threads=6, lesson_cap=60, daily_lesson_cap=2,
    cooldown_every=1, cooldown_range=(400, 900), big_break_every=1,
    big_break_range=(1800, 3600), allow_redo_done=True, lesson_only=False,
    stop_requested=False, _config={}, _selected_scids={"s%d" % i for i in range(6)},
    units=[], message_queue=Queue())

calls = []
calls_lock = threading.Lock()
barrier = threading.Barrier(3)      # 6 节里前 3 个必须同时在跑，证明并发 >1
barrier_errors = []
sleep_calls = []
barrier_entered = [0]


def fake_cur_submit(session, cid, uid, classid, scoid, crate, **kw):
    should_wait = False
    with calls_lock:
        # 只让最先到的 3 个线程进 barrier；第 4 个起不再加入，避免错位到下一代
        if barrier_entered[0] < 3:
            barrier_entered[0] += 1
            should_wait = True
    try:
        if should_wait:
            barrier.wait(timeout=4)
    except Exception as e:
        barrier_errors.append("%s: %s" % (type(e).__name__, e))
    learntime = int(kw.get("learntime") or 0)
    lesson_cap = int(kw.get("lesson_cap") or 0)
    with calls_lock:
        calls.append({"scoid": scoid, "learntime": learntime, "lesson_cap": lesson_cap,
                      "thread": threading.current_thread().name, "crate": crate})
    kw.get("progress_cb") and kw["progress_cb"](
        {"elapsed": 0, "target": learntime, "timelitsec": 0, "base": 0, "reached": False})
    return {
        "note": "", "way1": True, "way2": True, "stopped": False,
        "elapsed": learntime, "target": learntime, "verified": learntime, "base": 0,
        "capped": False, "selfcheck": True, "selfcheck_detail": "mock ok",
        "sco_type": "objective", "elements": 1, "timelitsec": 0,
        "learned_total": learntime, "writing": None,
        "lesson_cap_advisory": bool(lesson_cap and learntime > lesson_cap),
        "suggested_lesson_cap": lesson_cap,
        "platform_capped": False, "platform_cap": 0,
    }


def fake_sleep(*a, **k):
    sleep_calls.append(a)


saved_sleep = G.time.sleep
G.time.sleep = fake_sleep
try:
    with_patches({
        "in_active_window": lambda ts=None: (False, "现在是 02:00，不在建议学习时段（08:00–23:00）。"),
        "_collect_lessons": lambda app, **kw: (lessons, ""),
        "_lesson_done": lambda c: False,
        "_clone_session": lambda s: object(),
        "welearn_check_gates": lambda *a, **k: (False, ""),
        "_quota_today": lambda cfg: {"lessons": 5, "seconds": 100},
        "_quota_add": lambda cfg, **kw: {"lessons": 6, "seconds": 200},
        "welearn_curriculum_submit": fake_cur_submit,
    }, lambda: G._curriculum_worker(app))
finally:
    G.time.sleep = saved_sleep

msgs = app.message_queue.items
texts = "\n".join(str(m.get("text") or "") for m in msgs)
check("6 路并行下 6 节全部提交，超过单日建议 2 节也不切片",
      len(calls) == 6 and {c["scoid"] for c in calls} == {"s%d" % i for i in range(6)}, len(calls))
check("每节按用户设定 1200s 运行（lesson_cap=60 只作建议标记）",
      all(c["learntime"] == 1200 and c["lesson_cap"] == 60 for c in calls),
      [(c["learntime"], c["lesson_cap"]) for c in calls[:2]])
check("确实有多线程同时执行（3 路 barrier 通过）",
      not barrier_errors and len({c["thread"] for c in calls}) >= 3,
      (barrier_errors, sorted({c["thread"] for c in calls})))
check("worker 内无任何 time.sleep（无错峰/强制休息）", sleep_calls == [], sleep_calls)
check("非时段只发提醒，不阻止运行",
      "不在建议学习时段" in texts and "仅提醒，不影响运行" in texts, "")
check("超过单日建议只发提醒，不拦截",
      "达到建议单日 2 节" in texts and "本次仍按你的选择继续" in texts, "")
check("超过 4 路只发提醒", "6 路并行：仅提醒" in texts, "")
check("短休息/长休息都只提醒、不暂停",
      "建议休息约" in texts and "仅提醒，不暂停" in texts
      and "建议长休息约" in texts, "")
check("单节超提醒线只发提醒，不截断",
      "仅提醒；已按你的设定运行，未截断" in texts, "")
check("没有 log_error 混入正常流程",
      not any(m.get("type") == "log_error" for m in msgs),
      [m.get("text") for m in msgs if m.get("type") == "log_error"])
check("全部成功后进度为 6/6",
      "进度 6/6" in texts, [m.get("text") for m in msgs if "进度" in str(m.get("text"))])


# ── D. _time_worker 运行时：同样不拦截、不切片、无强制 sleep ─────
print("\n[D] _time_worker：非时段继续、不切片、无强制 sleep")
tapp = types.SimpleNamespace(
    selected_cid=4395, uid=13353306, classid=798296, session=object(),
    time_duration=1200, time_mode=1, time_max_threads=3, daily_lesson_cap=1,
    cooldown_every=1, cooldown_range=(400, 900), big_break_every=1,
    big_break_range=(1800, 3600), lesson_cap=420, stop_requested=False,
    _config={}, _selected_scids=set(), units=[], message_queue=Queue())
tcalls = []
tsleeps = []
tsaved = G.time.sleep
G.time.sleep = lambda *a, **k: tsleeps.append(a)
try:
    with_patches({
        "in_active_window": lambda ts=None: (False, "现在是 02:00，不在建议学习时段（08:00–23:00）。"),
        "_collect_lessons": lambda app, **kw: (lessons[:3], ""),
        "_lesson_done": lambda c: False,
        "_clone_session": lambda s: object(),
        "_quota_today": lambda cfg: {"lessons": 3, "seconds": 100},
        "_quota_add": lambda cfg, **kw: {"lessons": 4, "seconds": 200},
        "_time_one": lambda app, cid, uid, classid, unit_i, course, learn, errors,
                          _processed, session=None: tcalls.append((course.get("id"), learn)),
    }, lambda: G._time_worker(tapp))
finally:
    G.time.sleep = tsaved

ttexts = "\n".join(str(m.get("text") or "") for m in tapp.message_queue.items)
check("3 节全部处理，不按单日建议 1 节切片", len(tcalls) == 3, tcalls)
check("每节按用户设定 1200s", all(x[1] == 1200 for x in tcalls), tcalls)
check("_time_worker 内无强制 sleep", tsleeps == [], tsleeps)
check("非时段只提醒", "不在建议学习时段" in ttexts and "仅提醒，不影响运行" in ttexts, "")
check("超过单日建议只提醒", "达到建议单日 1 节" in ttexts and "本次仍按你的选择继续" in ttexts, "")
check("无 log_error", not any(m.get("type") == "log_error" for m in tapp.message_queue.items), "")


# ── E. 源码级断言 ───────────────────────────────────────────────
print("\n[E] 源码级：旧拦截/截断/强制等待已删除")
src_cur = inspect.getsource(G._curriculum_worker)
src_time = inspect.getsource(G._time_worker)
src_jp = inspect.getsource(G._jp_worker)
src_start = inspect.getsource(G.WelearnApp._on_start_task)
src_submit = inspect.getsource(G.welearn_curriculum_submit)

check("版本号不低于 4.7.6", tuple(int(x) for x in G.APP_VERSION.split(".")[:3]) >= (4, 7, 6),
      G.APP_VERSION)
check("_curriculum_worker 不再切片 all_lessons[:daily_cap]",
      "all_lessons[:daily_cap]" not in src_cur and "[:daily_cap]" not in src_cur, "")
check("_curriculum_worker 不再强制截断并发到 8",
      "min(8," not in src_cur.replace(" ", ""), "")
check("_curriculum_worker 里没有 time.sleep（错峰/强制休息已删）",
      "time.sleep" not in src_cur, "")
check("_curriculum_worker 调用了 _quota_advice_text 且仅 put 消息",
      "_quota_advice_text" in src_cur and 'app.message_queue.put({"type": _adv_level' in src_cur, "")
check("_time_worker 里没有 time.sleep，且不再 min(8)",
      "time.sleep" not in src_time and "min(8," not in src_time.replace(" ", ""), "")
check("_jp_worker 不再调用 _sleep_interruptible 强制休息",
      "_sleep_interruptible" not in src_jp, "")
check("_jp_worker 仍保留平台回读 2~3s 等待（不是节奏拦截）",
      "time.sleep(random.uniform(2.0, 3.0))" in src_jp, "")
check("welearn_curriculum_submit 不再用 lesson_cap 改 target",
      "target = _lesson_cap" not in src_submit and "min(target, _lesson_cap" not in src_submit, "")
_submit_sig = inspect.signature(G.welearn_curriculum_submit)
check("welearn_curriculum_submit 默认 duration_cap=0",
      _submit_sig.parameters["duration_cap"].default == 0, "")
check("welearn_curriculum_submit 默认 lesson_cap=0",
      _submit_sig.parameters["lesson_cap"].default == 0, "")
check("_on_start_task 不再用 _quota_override 预检拦截",
      "_quota_override" not in src_start, "")
check("_on_start_task 不再把 planned 截到单日建议",
      "planned = min(planned" not in src_start and "min(planned, cap)" not in src_start, "")
check("_on_start_task 不再把并发 clamp 成 min(8)",
      "min(8," not in src_start.replace(" ", ""), "")
check("_on_start_task 仍保留 >0 与 0~100 的输入范围校验",
      "并发路数必须大于 0" in src_start and "正确率需在 0~100 之间" in src_start, "")
check("UI 帮助文案写明节奏限制只作提醒",
      "都只作提醒：不拦截、不切片、不强制暂停" in inspect.getsource(G.WelearnApp._build_help_page), "")

print("-" * 60)
print("PASS=%d FAIL=%d" % (len(PASS), len(FAIL)))
if FAIL:
    print("失败项：")
    for _f in FAIL:
        print("  - " + _f)
    sys.exit(1)
