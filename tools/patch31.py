# -*- coding: utf-8 -*-
"""v4.3 补丁 31：界面更直白——模式说人话、加一句当前模式说明、未登录不允许开始。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()

old = '''        ctk.CTkRadioButton(mode_row, text="📝 刷课并计时（解析题目+答题记录+学习时长）",
                           variable=self.task_mode_var, value="curriculum",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="🎯 只刷课（只做题+答题记录，不补时长）",
                           variable=self.task_mode_var, value="lessononly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="⏱ 仅刷时长（心跳保活，不操作题目）",
                           variable=self.task_mode_var, value="timeonly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)'''
new = '''        ctk.CTkRadioButton(mode_row, text="刷课并计时 · 做题 + 留记录 + 补学时",
                           variable=self.task_mode_var, value="curriculum",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="只刷课 · 30~45 秒/节，只把完成度做上去",
                           variable=self.task_mode_var, value="lessononly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="仅刷时长 · 不动题目，只补学习时长",
                           variable=self.task_mode_var, value="timeonly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)

        # 一句话说明当前模式会做什么（跟着单选项变）
        self.mode_hint = ctk.CTkLabel(
            mode_row, text="", font=ctk.CTkFont(size=11), justify="left", wraplength=520,
            text_color=("#64748b", "#8aa4c8"))
        self.mode_hint.pack(anchor="w", pady=(4, 0))
        self._update_mode_hint()'''
if src.count(old) != 1:
    print("MISMATCH radios", src.count(old))
    sys.exit(1)
src = src.replace(old, new)

# 模式说明 + 切换时刷新
old2 = '''    def _on_task_mode_change(self):
        """切换任务模式时显示/隐藏正确率面板"""
        mode = self.task_mode_var.get()'''
new2 = '''    def _update_mode_hint(self):
        mode = self.task_mode_var.get()
        tips = {
            "curriculum": "先做题留答题记录，再按平台要求把学习时长补齐——完成度和学时一起拿。",
            "lessononly": "只做得快：30~45 秒一节，把「未完成」变「已完成」。"
                          "学时不够不影响完成状态，回头再用「刷课并计时」补时间。",
            "timeonly": "已经做完题、只差时长时用。不发答题记录，只按平台要求累计学习时间。",
        }
        try:
            self.mode_hint.configure(text=tips.get(mode, ""))
        except Exception:
            pass

    def _on_task_mode_change(self):
        """切换任务模式时显示/隐藏正确率面板"""
        mode = self.task_mode_var.get()
        self._update_mode_hint()'''
if src.count(old2) != 1:
    print("MISMATCH mode handler", src.count(old2))
    sys.exit(1)
src = src.replace(old2, new2)

# 未登录 / 未选课程时，开始按钮给出明确原因
old3 = '''        if not self.selected_cid or not self.uid:
            self._log("[!] 请先选择课程和单元", "log_error")
            return'''
new3 = '''        if not self.selected_cid or not self.uid:
            if not getattr(self, "uid", None):
                self._log("[!] 还没登录：先在「登录方式」里粘贴 Cookie 点登录，"
                          "再拉取课程", "log_error")
            else:
                self._log("[!] 还没选课程或单元：上面的下拉框里选一个再开始", "log_error")
            self._set_status("等待登录 / 选择课程")
            return'''
if src.count(old3) != 1:
    print("MISMATCH start guard", src.count(old3))
    sys.exit(1)
src = src.replace(old3, new3)

open(P, "w", encoding="utf-8").write(src)
print("patch31 ok")
