# -*- coding: utf-8 -*-
"""v4.5.0 GUI 冒烟：假数据灌入 → 汇总 / 弹窗表格 / 高级设置折叠 → 截图 → 退出。"""
import ctypes
import ctypes.wintypes as wt
import sys
import time

sys.path.insert(0, "src")
sys.path.insert(0, "tools")
import welearn_gui as wg   # noqa: E402
import shot_ui as shot     # noqa: E402

wg.WelearnApp._show_disclaimer = lambda self: None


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


# 后台线程不发网络请求
wg.thread_fetch_units = lambda app, cid: None

app = wg.WelearnApp()
root = app.root
pump(root)

# 假登录（login_success 会触发 _populate_course_menu → _on_course_selected）
courses = [{"per": 51, "name": "新目标大学英语(第二版)视听说教程3", "cid": "2415"}]
app._handle_message({"type": "login_success", "courses": courses})
pump(root)
print("selected_cid:", app.selected_cid, "| scope_loading:", app._scope_loading)

# 假单元 + 139 个小节（79 已完成，第 6 个未开放）
units = []
lessons = []
for ui in range(8):
    units.append({"unitname": f"Unit {ui + 1}", "name": f"Unit {ui + 1} Topic",
                  "visible": "true"})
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
print("scope_label:", app.scope_label.cget("text"))
print("btn_scope state:", app.btn_scope.cget("state"))
print("selected n:", len(app._selected_scids or ()))

# 主界面（高级设置折叠时）
wins = find_window("Welearn")
if wins:
    shot.capture(wins[0][0], wins[0][2], "docs/ui_v45_main.png")
    print("captured main ->", wins[0][1])

# 打开选择小节弹窗
app._open_scope_dialog()
pump(root, 20, 40)
st = app._scope_dlg or {}
print("dialog shown rows:", len(st.get("shown", [])), "| pending:", len(st.get("pending", ())))
dwins = find_window("选择要刷的小节")
if dwins:
    shot.capture(dwins[0][0], dwins[0][2], "docs/ui_v45_dialog.png")
    print("captured dialog ->", dwins[0][1])
else:
    print("dialog window not found!")

# 关弹窗
try:
    app._scope_dialog.destroy()
except Exception:
    pass
app._scope_dialog = None
pump(root, 6)

# 展开高级设置
app._toggle_adv_settings()
pump(root, 16, 40)
try:
    app._refresh_scrollregion()
    app.home_scroll._parent_canvas.yview_moveto(1.0)
except Exception as e:
    print("scroll err", e)
pump(root, 12, 40)
print("adv_toggle text:", app.adv_toggle_btn.cget("text"))
wins = find_window("Welearn")
if wins:
    shot.capture(wins[0][0], wins[0][2], "docs/ui_v45_adv.png")
    print("captured adv ->", wins[0][1])

# 切一档预设看汇总变化
app._on_preset_change("标准")
pump(root, 4)
print("after 标准 adv text:", app.adv_toggle_btn.cget("text"))

app._toggle_adv_settings()
pump(root, 4)
root.after(150, root.destroy)
root.mainloop()
print("smoke v450 ok")
