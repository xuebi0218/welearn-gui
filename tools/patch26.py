# -*- coding: utf-8 -*-
"""v4.2 补丁 26：版本号单一来源（APP_VERSION），顺手修「关于」里写死的旧版本。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()


def rep(old, new, cnt=1):
    global src
    n = src.count(old)
    if n != cnt:
        print("MISMATCH(%d):" % n, old[:80].replace("\n", "\\n"))
        sys.exit(1)
    src = src.replace(old, new)


# 1) 头部：文档字符串改成动态说明 + 定义常量
rep('''Welearn 刷课工具 GUI v3.5
整合刷课模式和刷时长模式，使用 CustomTkinter 构建界面。''',
    '''Welearn 刷课工具 GUI
整合刷课模式和刷时长模式，使用 CustomTkinter 构建界面。''')

rep('''import re
import sys''',
    '''import re
import sys

# ═══ 版本号：全项目唯一来源 ═══
# 改版本只改这一行；界面、关于页、检查更新、打包脚本全部读它。
APP_VERSION = "4.2"
VERSION_TAG = "v" + APP_VERSION
APP_NAME_ZH = "Welearn 刷课工具"
APP_NAME_EN = "Welearn Tool"''')

# 2) 窗口标题
rep('''        self.root.title("Welearn 刷课工具 v4.1")''',
    '''        self.root.title(f"{APP_NAME_ZH} {VERSION_TAG}")''')
rep('''        self.root.title("Welearn 刷课工具 v4.1" if self.lang == "zh" else "Welearn Tool v4.1")''',
    '''        self.root.title(f"{APP_NAME_ZH} {VERSION_TAG}" if self.lang == "zh"
                        else f"{APP_NAME_EN} {VERSION_TAG}")''')

# 3) 底栏
rep('''        ctk.CTkLabel(bottom_frame, text="v4.1 · 免费开源",''',
    '''        ctk.CTkLabel(bottom_frame, text=f"{VERSION_TAG} · 免费开源",''')

# 4) 设置页「关于」——写死的 v3.5 就是用户看到的问题
rep('''        ctk.CTkLabel(container, text="当前版本: v3.5",
                     font=ctk.CTkFont(size=14), text_color="gray").pack(anchor="w", padx=20, pady=2)''',
    '''        ctk.CTkLabel(container, text=f"当前版本: {VERSION_TAG}",
                     font=ctk.CTkFont(size=14), text_color="gray").pack(anchor="w", padx=20, pady=2)
        ctk.CTkLabel(container, text=f"更新通道: GitHub · {APP_VERSION} · 免费开源",
                     font=ctk.CTkFont(size=12), text_color=("#94a3b8", "#64748b")
                     ).pack(anchor="w", padx=20, pady=(0, 2))''')

# 5) 关于对话框
rep('''        ctk.CTkLabel(dialog, text="v4.1 · 免费开源", text_color="gray").pack(pady=(0, 20))''',
    '''        ctk.CTkLabel(dialog, text=f"{VERSION_TAG} · 免费开源", text_color="gray").pack(pady=(0, 20))''')

# 6) 检查更新日志
rep('''                self._log(f"最新版本: {latest}，当前: v4.1")''',
    '''                self._log(f"最新版本: {latest}，当前: {VERSION_TAG}")''')

open(P, "w", encoding="utf-8").write(src)
print("patch26 ok")
