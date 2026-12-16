# -*- coding: utf-8 -*-
"""v4.5.0 教程视频补充截图：主页下半截（高级设置折叠 + 开始运行）+ 弹窗筛选态。"""
import ctypes
import ctypes.wintypes as wt
import sys
import time

sys.path.insert(0, "src")
sys.path.insert(0, "tools")
import welearn_gui as wg   # noqa: E402
import shot_ui as shot     # noqa: E402

wg.WelearnApp._show_disclaimer = lambda self: None
wg.thread_fetch_units = lambda app, cid: None


def find_window(substr):
    user32 = ctypes.windll.user32
    hits = []

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if substr in buf.value:
            r = shot.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if r.right - r.left > 300:
                hits.append((hwnd, buf.value, r))
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)(cb), 0)
    return hits


def pump(root, n=12, ms=25):
    for _ in range(n):
        root.update()
        time.sleep(ms / 1000.0)


def walk(w):
    out = [w]
    for c in w.winfo_children():
        out.extend(walk(c))
    return out


app = wg.WelearnApp()
root = app.root
pump(root)

courses = [{"per": 51, "name": "新目标大学英语(第二版)视听说教程3", "cid": "2415"}]
app._handle_message({"type": "login_success", "courses": courses})
pump(root)

units = [{"unitname": f"Unit {ui + 1}", "name": f"Unit {ui + 1} Topic",
          "visible": "true"} for ui in range(8)]
lessons = []
for i in range(139):
    ui = i // 18
    done = i < 79
    lessons.append({
        "unit_idx": ui,
        "unit": f"Unit {ui + 1} Unit {ui + 1} Topic",
        "scoid": str(90000 + i),
        "name": f"{i % 18 + 1:02d}. Listening & Speaking Task {i + 1}",
        "location": f"Unit{ui + 1}/Task{i + 1}",
        "done": done,
        "visible": i != 5,
        "learntime": 300 + i * 7,
        "completetime": "2026-12-10 21:0%d" % (i % 9 + 1) if done else "",
        "raw": {},
    })
app._handle_message({"type": "units_loaded", "cid": "2415", "uid": 1234, "classid": 5678,
                     "units": units, "lessons": lessons, "failed_units": []})
pump(root)

# 1) 主页滚到底：任务模式 + 折叠的高级设置 + 开始运行
try:
    app.home_scroll._parent_canvas.yview_moveto(1.0)
except Exception as e:
    print("scroll err", e)
pump(root, 16, 40)
wins = find_window("Welearn")
if wins:
    shot.capture(wins[0][0], wins[0][2], "docs/ui_v45_main_bottom.png")
    print("bottom ->", wins[0][1], wins[0][2].right - wins[0][2].left)

# 2) 弹窗：只看未完成
app._open_scope_dialog()
pump(root, 20, 40)
win = app._scope_dialog
if win is not None:
    for w in walk(win):
        if w.__class__.__name__ == "CTkCheckBox" and "只看未完成" in str(w.cget("text")):
            w.toggle()
            print("toggled only_undone")
            break
    pump(root, 12, 40)
    dwins = find_window("选择要刷的小节")
    if dwins:
        shot.capture(dwins[0][0], dwins[0][2], "docs/ui_v45_dialog_undone.png")
        print("dialog undone ->", dwins[0][1])
    # 再点一下「全不选」看未选态？不截了
    try:
        win.destroy()
    except Exception:
        pass
    app._scope_dialog = None
pump(root, 6)
root.after(120, root.destroy)
root.mainloop()
print("shots v450 ok")
