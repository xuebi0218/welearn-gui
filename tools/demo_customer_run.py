# -*- coding: utf-8 -*-
"""用客户 Cookie 真实跑一遍「只刷课」，把界面跑起来并截图（验证 v4.3 修复）。"""
import os
import sys
import time

sys.path.insert(0, "src")
import welearn_gui as wg   # noqa: E402

COOKIE = open("tools/cookie.txt", encoding="utf-8").read().strip()

from tkinter import messagebox as _mb
_mb.askyesno = lambda *a, **k: True
_mb.showinfo = lambda *a, **k: None
_mb.showwarning = lambda *a, **k: None
wg.messagebox.askyesno = _mb.askyesno
wg.messagebox.showinfo = _mb.showinfo
wg.messagebox.showwarning = _mb.showwarning

app = wg.WelearnApp()
app.root.title(f"Welearn 刷课工具 v{wg.APP_VERSION} · demo{os.getpid()}")
app.root.geometry("1120x760+20+20")

# 填 Cookie 并登录
app.cookie_entry.insert("1.0", COOKIE)

app._on_login()
app.root.update()

time.sleep(6)
app.root.update()

# 等课程/单元加载完
for _ in range(30):
    if getattr(app, "uid", None):
        break
    time.sleep(1)
    app.root.update()
print("uid:", getattr(app, "uid", None), "cid:", getattr(app, "selected_cid", None))

# 选第一门课 + 第一个单元，只刷课
try:
    vals = app.course_menu.cget("values")
    pick = next((v for v in vals if "教程4" in v), vals[0])
    app.course_menu.set(pick)
    app._on_course_selected(pick)
    app.root.update()
    time.sleep(6)
    uvals = app.unit_menu.cget("values")
    u = next((v for v in uvals if v.startswith("1")), uvals[0])
    app.unit_menu.set(u)
    app._on_unit_selected(u)
    app.root.update()
    time.sleep(3)
    print("course:", pick, "unit:", u)
except Exception as e:
    print("select fail", e)

app.task_mode_var.set("lessononly")
app._on_task_mode_change()
app.threads_entry.delete(0, "end")
app.threads_entry.insert(0, "3")
app.root.update()

app._on_start_task()

# 把设置区收起来，让运行状态卡直接可见（只是截图用）
for _ch in list(app.task_frame.pack_slaves()):
    if _ch is not getattr(app, "prog_frame", None):
        try:
            _ch.pack_forget()
        except Exception:
            pass
app.root.update()

deadline = time.time() + 150
while time.time() < deadline:
    app.root.update()
    time.sleep(0.2)

app.root.update()
print("log tail:", "\n".join(app.log_box.get("1.0", "end").strip().splitlines()[-8:]))
