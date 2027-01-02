# -*- coding: utf-8 -*-
"""v4.8.1 真机 GUI 暴露的 3 个界面问题回归（离线，不联网、不写平台）。

覆盖：
  A. 「只刷课」的并发路数、正确率设置与「刷课并计时」共用同一组状态；
  B. 完成后的统计行清零「进行中」，不再残留 1~4 个假运行；
  C. 完成日志按节数报成功，不再把并列的 way1_ok + way2_ok 当成功次数。

跑法： python tools/selftest_v481.py
"""
import sys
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


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class Entry:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def configure(self, **kw):
        pass

    def insert(self, *a, **k):
        pass

    def delete(self, *a, **k):
        pass


class Widget:
    def __init__(self):
        self.last = None

    def configure(self, **kw):
        self.last = kw

    def set(self, *a, **k):
        pass

    def pack(self, *a, **k):
        pass

    def pack_forget(self):
        pass

    def winfo_ismapped(self):
        return False

    def destroy(self):
        pass


class RootStub:
    def after(self, *a, **k):
        pass


def make_start_app(mode, threads="3", rate_kind="random", rate_lo="75", rate_hi="88"):
    """构造不创建真实 Tk 窗口的 App 替身，调用真实的 _on_start_task。"""
    app = object.__new__(G.WelearnApp)
    app.selected_cid = "4395"
    app.uid = "13353306"
    app.classid = "798296"
    app.running = False
    app.stop_requested = False
    app.task_mode_var = Var(mode)
    app._selected_scids = {"SCO-1"}
    app._scope_lessons = [{"scoid": "SCO-1", "visible": True, "done": False,
                           "raw": {"iscomplete": "未完成", "crate": ""}}]
    app.threads_entry = Entry(threads)
    app.time_var = Var("random")
    app.time_min_entry = Entry("30")
    app.time_max_entry = Entry("45")
    app.fixed_time_entry = Entry("60")
    app.rate_var = Var(rate_kind)
    app.rand_min_entry = Entry(rate_lo)
    app.rand_max_entry = Entry(rate_hi)
    app.fixed_rate_entry = Entry("91")
    app.curriculum_rate = [80, 92]
    app.curriculum_random = True
    app.curriculum_duration = [600, 900]
    app.curriculum_max_threads = 4
    app.time_duration = [60, 60]
    app.time_mode = 1
    app.time_max_threads = 99
    app.daily_lesson_cap = 24
    app.lesson_cap = 0
    app._config = {}
    app._done_count = 0
    app._ok_count = 0
    app._fail_count = 0
    app._skip_count = 0
    app._earned_sec = 0
    app._task_total = 0
    app._lane_state = {}
    app.lane_rows = {}
    app.result_card = Widget()
    app.prog_badge = Widget()
    app.prog_pct = Widget()
    app.task_progress_bar = Widget()
    app.task_stats_label = Widget()
    app.task_progress_label = Widget()
    app.stat_line = Widget()
    app.root = RootStub()
    app.logs = []
    app._log = lambda text, level=None: app.logs.append((level, text))
    app._set_running = lambda *a, **k: None
    app._render_lanes = lambda *a, **k: None
    app._refresh_scope_after_run = lambda *a, **k: None
    app._show_result_card = lambda *a, **k: None
    return app


def run_start(app):
    """跑真实的 _on_start_task，但拦下后台线程和弹窗。"""
    started = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None, **kw):
            self.target, self.args = target, args

        def start(self):
            started.append((self.target, self.args))

    old_thread = G.threading.Thread
    old_ask = G.messagebox.askyesno
    try:
        G.threading.Thread = FakeThread
        G.messagebox.askyesno = lambda *a, **k: True
        G.WelearnApp._on_start_task(app)
    finally:
        G.threading.Thread = old_thread
        G.messagebox.askyesno = old_ask
    return started


print("A. 只刷课的并发与正确率设置")
app = make_start_app("lessononly", threads="2", rate_lo="75", rate_hi="88")
started = run_start(app)
check("lessononly 真正使用 2 路（不是遗留默认 4 路）", app.curriculum_max_threads == 2,
      app.curriculum_max_threads)
check("lessononly 读取界面正确率范围 75~88",
      app.curriculum_rate == [75, 88] and app.curriculum_random is True,
      (app.curriculum_rate, app.curriculum_random))
check("lessononly 启动课程 worker", started and started[0][0] is G.thread_curriculum_execute,
      started[0][0].__name__ if started else "未启动")
check("lessononly 课程时长仍固定 30~45 秒", app.curriculum_duration == [30, 45],
      app.curriculum_duration)

app = make_start_app("lessononly", threads="5", rate_kind="fixed", rate_lo="75", rate_hi="88")
app.fixed_rate_entry = Entry("91")
started = run_start(app)
check("lessononly 固定正确率 91 也生效",
      app.curriculum_rate == 91 and app.curriculum_random is False,
      (app.curriculum_rate, app.curriculum_random))
check("lessononly 5 路只提醒不调低", app.curriculum_max_threads == 5,
      app.curriculum_max_threads)

app = make_start_app("curriculum", threads="3", rate_lo="70", rate_hi="85")
started = run_start(app)
check("curriculum 原路径仍正常", app.curriculum_max_threads == 3
      and app.curriculum_rate == [70, 85]
      and started and started[0][0] is G.thread_curriculum_execute,
      (app.curriculum_max_threads, app.curriculum_rate))

app = make_start_app("timeonly", threads="6")
started = run_start(app)
check("timeonly 仍写入 time_max_threads，不污染 curriculum 并发",
      app.time_max_threads == 6 and app.curriculum_max_threads == 4
      and started and started[0][0] is G.thread_time_execute,
      (app.time_max_threads, app.curriculum_max_threads))


print("B/C. 完成消息：清零进行中、成功数不双计")


def make_ui(ok=13, fail=0, skip=0, total=13):
    ui = types.SimpleNamespace()
    ui._lane_state = {0: {"done": False, "elapsed": 38, "target": 40},
                      1: {"done": True, "elapsed": 41, "target": 42}}
    ui._running_n = 1
    ui._task_total = total
    ui._done_count = total
    ui._ok_count = ok
    ui._fail_count = fail
    ui._skip_count = skip
    ui._earned_sec = 600
    ui.stat_line = Widget()
    ui.task_stats_label = Widget()
    ui.task_progress_bar = Widget()
    ui.task_progress_label = Widget()
    ui.prog_pct = Widget()
    ui.prog_badge = Widget()
    ui.result_title = Widget()
    ui.result_big = Widget()
    ui.result_sub = Widget()
    ui.result_hint = Widget()
    ui.result_retry = Widget()
    ui.result_card = Widget()
    ui.lane_area = Widget()
    ui.lane_rows = {}
    ui.root = RootStub()
    ui.logs = []
    ui._log = lambda text, level=None: ui.logs.append((level, text))
    ui._set_running = lambda *a, **k: None
    ui._refresh_scope_after_run = lambda *a, **k: None
    ui._show_result_card = lambda *a, **k: None
    ui._refresh_stat_line = lambda: G.WelearnApp._refresh_stat_line(ui)
    ui.render_calls = 0

    def _fake_render_lanes():
        # _render_lanes 的真实实现会按每路 done 状态把 _running_n 清成 0，
        # 再刷新统计行。这里保留同样的效果，并记录收尾确实调用了它。
        ui.render_calls += 1
        ui._running_n = sum(1 for v in ui._lane_state.values() if not v.get("done"))
        G.WelearnApp._refresh_stat_line(ui)

    ui._render_lanes = _fake_render_lanes
    return ui


ui = make_ui(ok=13, fail=0, skip=0, total=13)
msg = {"type": "curriculum_complete", "way1_ok": 13, "way1_fail": 0,
       "way2_ok": 13, "way2_fail": 0, "stopped": False}
G.WelearnApp._handle_message(ui, msg)
stat_text = (ui.stat_line.last or {}).get("text", "")
success_logs = [t for lvl, t in ui.logs if lvl == "log_success"]
check("完成后 _running_n 清零", ui._running_n == 0, ui._running_n)
check("完成后真的调用 _render_lanes 刷新每路行控件", ui.render_calls == 1, ui.render_calls)
check("残留 lane 全部标为 done", all(v.get("done") for v in ui._lane_state.values()),
      ui._lane_state)
check("统计行显示进行中 0 · 待处理 0",
      "已完成 13" in stat_text and "进行中 0" in stat_text and "待处理 0" in stat_text,
      stat_text)
check("13 节成功日志显示『成功 13 节』而不是 26 次",
      any("成功 13 节" in t and "26" not in t for t in success_logs), success_logs)
check("方式1/方式2明细仍保留", "方式1 成功:13" in (ui.task_stats_label.last or {}).get("text", ""),
      ui.task_stats_label.last)

# v4.8.2：worker 异常/门控早退现在也补发失败 lane_done，界面不能假报“成功 0 失败 0”。
ui_fail = make_ui(ok=0, fail=0, skip=0, total=0)
G.WelearnApp._handle_message(ui_fail, {
    "type": "lane_done", "lane": 0, "loc": "异常节", "way1": False, "way2": False,
    "selfcheck": False, "selfcheck_detail": "offline boom", "error_text": "offline boom",
    "stopped": False, "unsupported": False,
})
G.WelearnApp._handle_message(ui_fail, {
    "type": "curriculum_complete", "way1_ok": 0, "way1_fail": 1,
    "way2_ok": 0, "way2_fail": 1, "stopped": False,
})
_fail_logs = [t for lvl, t in ui_fail.logs if lvl == "log_success"]
check("失败 lane_done 进入界面 _fail_count，不再假报成功",
      ui_fail._fail_count == 1 and ui_fail._ok_count == 0
      and any("成功 0 节 · 失败 1 节" in t for t in _fail_logs),
      (ui_fail._fail_count, ui_fail._ok_count, _fail_logs))
check("失败明细写入方式1/方式2失败数",
      "失败:1" in (ui_fail.task_stats_label.last or {}).get("text", ""),
      ui_fail.task_stats_label.last)

ui = make_ui(ok=11, fail=2, skip=1, total=14)
msg = {"type": "curriculum_complete", "way1_ok": 13, "way1_fail": 1,
       "way2_ok": 11, "way2_fail": 3, "stopped": True}
G.WelearnApp._handle_message(ui, msg)
stopped_logs = [t for lvl, t in ui.logs if lvl == "log_warning"]
check("停止日志按 成功/失败/跳过 分别报节数",
      any("成功 11 节" in t and "失败 2 节" in t and "跳过 1 节" in t for t in stopped_logs),
      stopped_logs)
check("停止后也清零进行中", ui._running_n == 0 and (ui.stat_line.last or {}).get("text", "").endswith("进行中 0 · 待处理 0"),
      (ui._running_n, ui.stat_line.last))
check("停止后 _render_lanes 也被调用", ui.render_calls >= 1, ui.render_calls)

print("D. 版本")
check("APP_VERSION 不低于 4.8.2",
      tuple(int(x) for x in G.APP_VERSION.split(".")[:3]) >= (4, 8, 2),
      G.APP_VERSION)

print()
print("=" * 60)
print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
if FAIL:
    print("失败清单：")
    for name in FAIL:
        print("  - " + name)
    sys.exit(1)
