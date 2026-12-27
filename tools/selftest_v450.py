# -*- coding: utf-8 -*-
"""v4.5.0 自检：小节级勾选（弹窗表格）+ 高级设置折叠。

跑法：python -X utf8 tools/selftest_v450.py
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src", "welearn_gui.py")

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append((name, detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"  [{detail}]" if detail else ""))


s = io.open(SRC, encoding="utf-8").read()


def extract(name):
    """取源码里顶层/类内方法 def name(...) 到下一个同级 def 之前的代码。"""
    m = re.search(r"^[ \t]*def " + re.escape(name) + r"\(", s, re.M)
    if not m:
        return ""
    start = s.rfind("\n", 0, m.start()) + 1
    rest = s[m.end():]
    m2 = re.search(r"^[ \t]*(?:def |class |# ═|@)", rest, re.M)
    end = m.end() + (m2.start() if m2 else len(rest))
    return s[start:end]


print("\n【1】版本与清理")
m = re.search(r'APP_VERSION = "([\d.]+)"', s)
check("版本号不低于 4.5.0", m and tuple(int(x) for x in m.group(1).split(".")) >= (4, 5, 0),
      m.group(1) if m else "未找到")
check("旧的单元下拉已移除（无 unit_menu 引用）", "unit_menu" not in s)
check("ttk 已导入", "import tkinter.ttk as ttk" in s)
check("旧 _populate_unit_menu 已删除", "def _populate_unit_menu" not in s)

print("\n【2】小节选择（弹窗）")
check("_open_scope_dialog 存在", "def _open_scope_dialog(self):" in s)
check("用的是 ttk.Treeview 表格", "ttk.Treeview(" in s)
check("表格有 6 列（勾选/单元/小节/状态/已学/完成时间）",
      all(f'"{c}"' in s for c in ("check", "unit", "name", "status", "learntime", "done_at")))
check("有搜索框", "搜索小节名 / 单元名" in s)
check("有单元筛选", 'unit_names = ["全部单元"]' in s)
check("有「只看未完成」", "只看未完成" in s)
check("有批量按钮（全选/全不选/反选/只选未完成）",
      all(x in s for x in ('"全选"', '"全不选"', '"反选"', '"只选未完成"')))
check("有「↻ 重读」按钮", "↻ 重读" in s)
check("点最左列勾选（#1）", 'col == "#1"' in s)
check("双击行也能切换", 'tree.bind("<Double-1>"' in s)
check("确定按钮带已选数", 'text=f"确定（已选 {n} 节）"' in s)
check("卡片文案：已选 N 节（未完成 X · 已完成 Y / 共 T）", '已选 {n} 节（未完成 {undone}' in s)

print("\n【3】高级设置折叠")
check("_toggle_adv_settings 存在", "def _toggle_adv_settings(self):" in s)
check("_refresh_adv_summary 存在", "def _refresh_adv_summary(self):" in s)
check("折叠区默认不展开（adv_open=False 时 pack_forget）",
      'if not getattr(self, "_adv_open", False)' in s or 'if self._adv_open' in s)
check("正确率/时长/并发面板挂到 adv_frame",
      "rate_panel = ctk.CTkFrame(self.adv_frame" in s and "shared_panel = ctk.CTkFrame(self.adv_frame" in s)
check("按钮摘要含预设/正确率/时长/路数", "⚙ 高级设置 ·" in s)
check("切换任务模式会刷新摘要",
      s.count("self._refresh_adv_summary()") >= 4)

print("\n【4】执行链路按勾选过滤")
check("thread_fetch_units 一次性拉小节", "lessons, failed = fetch_course_lessons(" in s)
check("_collect_lessons 按 _selected_scids 过滤", "if it.get(\"scoid\") not in sel:" in s)
check("刷课 worker 刷新小节（refresh=True）", s.count("refresh=True") >= 2)
check("跑完自动重拉小节状态（_refresh_scope_after_run）",
      s.count("self._refresh_scope_after_run()") >= 2)
check("开始前拦截空选", "还没勾选任何小节" in s)
check("开始前拦截未加载", "小节列表还在读取" in s)
check("确认框显示实际计划处理节数",
      '_sel_desc = (f"勾选 {len(_sel)} 个"' in s
      and '本次{_sel_desc}小节，将处理 {planned} 节' in s)

print("\n【5】行为模拟（从源码抽函数单独跑）")
ns = {}
exec(compile(extract("_lesson_done"), "<a>", "exec"), ns)
exec(compile(extract("_lesson_visible"), "<b>", "exec"), ns)
exec(compile(extract("_fmt_sec_short"), "<c>", "exec"), ns)
exec(compile(extract("_default_selection"), "<d>", "exec"), ns)

lesson_done, lesson_visible = ns["_lesson_done"], ns["_lesson_visible"]
fmt_sec, default_sel = ns["_fmt_sec_short"], ns["_default_selection"]

check("iscomplete='已完成' → done", lesson_done({"iscomplete": "已完成"}) is True)
check("iscomplete='未完成' → not done", lesson_done({"iscomplete": "未完成"}) is False)
check("iscomplete='' → not done", lesson_done({}) is False)
check("isvisible='false' → 不可见", lesson_visible({"isvisible": "false"}) is False)
check("isvisible 缺失 → 可见", lesson_visible({}) is True)
for sec, want in [(0, "00:00"), (59, "00:59"), (83, "01:23"), (3723, "1:02:03")]:
    check(f"fmt_sec({sec}) -> {want}", fmt_sec(sec) == want, fmt_sec(sec))

fake = [
    {"scoid": "1", "visible": True, "done": False},
    {"scoid": "2", "visible": True, "done": True},
    {"scoid": "3", "visible": False, "done": False},
    {"scoid": "4", "visible": True, "done": False},
]
check("默认勾选 = 可见且未完成", default_sel(fake) == {"1", "4"}, str(default_sel(fake)))

# _collect_lessons 行为（用桩替换网络函数）
class _Q:
    def __init__(self):
        self.msgs = []

    def put(self, m):
        self.msgs.append(m)


class _App:
    selected_cid = "2415"
    uid = 1
    classid = 2
    units = [{"unitname": "U1", "name": "T1"}]
    session = None
    stop_requested = False
    selected_unit_idx = 0
    message_queue = _Q()
    _scope_lessons = fake + [{"scoid": "5", "visible": True, "done": True,
                              "unit_idx": 0, "raw": {"id": "5"}}]
    _selected_scids = {"1", "2", "5"}


env = {
    "_lesson_done": lesson_done, "_lesson_visible": lesson_visible,
    "fetch_course_lessons": lambda *a, **k: (None, []),
    "welearn_get_lessons": lambda *a, **k: [],
}
exec(compile(extract("_collect_lessons"), "<e>", "exec"), env)
collect = env["_collect_lessons"]
app = _App()
out, err = collect(app, True, refresh=False)
check("只跑勾选 ∩ 未完成 → 1 条", [c.get("id") for _, c in out] == ["1"], str(out))
app2 = _App()
app2._selected_scids = {"1", "2"}
out, err = collect(app2, False, refresh=False)
check("不筛完成时勾选 ∩ 可见 → 2 条", sorted(c.get("id") for _, c in out) == ["1", "2"], str(out))
app3 = _App()
app3._selected_scids = set()
out, err = collect(app3, True, refresh=False)
check("空勾选 → 0 条（不会偷偷全跑）", out == [], str(out))

fresh = [{"scoid": "1", "visible": True, "done": False,
          "unit_idx": 0, "raw": {"id": "1", "location": "x"}}]
env["fetch_course_lessons"] = lambda *a, **k: (fresh, [])
app4 = _App()
app4._selected_scids = {"1", "2", "5"}
out, err = collect(app4, True, refresh=True)
check("refresh=True 会发 lessons_refreshed 消息",
      any(m.get("type") == "lessons_refreshed" for m in app4.message_queue.msgs))
check("refresh 后用新列表 + 勾选过滤", [c.get("id") for _, c in out] == ["1"], str(out))

print("\n【6】可编译")
try:
    compile(s, SRC, "exec")
    check("源码可编译", True)
except SyntaxError as e:
    check("源码可编译", False, str(e))

print(f"\n通过 {len(OK)} / 共 {len(OK) + len(BAD)}，失败 {len(BAD)}")
if BAD:
    for n, d in BAD:
        print("  ✗", n, d)
    sys.exit(1)
print("结论: 全部通过")
