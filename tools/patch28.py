# -*- coding: utf-8 -*-
"""v4.2 补丁 28：结果卡「重跑未完成”按钮 + 今日额度显示。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()


def rep(old, new, cnt=1):
    global src
    n = src.count(old)
    if n != cnt:
        print("MISMATCH(%d):" % n, old[:90].replace("\n", "\\n"))
        sys.exit(1)
    src = src.replace(old, new)


# 1) 结果卡加按钮（默认隐藏）
rep('''        self.result_title = ctk.CTkLabel(self.result_card, text="本次运行完成",''',
    '''        self.result_retry = ctk.CTkButton(
            self.result_card, text="↻ 重跑未完成的节", height=26, width=150,
            corner_radius=6, font=ctk.CTkFont(size=11),
            fg_color=("#3f6ee0", "#2f5bd0"), hover_color=("#3560cc", "#3d6ee6"),
            command=self._retry_unfinished)
        self.result_title = ctk.CTkLabel(self.result_card, text="本次运行完成",''')

# 2) 结束时有失败才显示按钮
rep('''            else:
                self.result_hint.configure(text="本次没有产生提交")''',
    '''            else:
                self.result_hint.configure(text="本次没有产生提交")

            if fail_n:
                self.result_retry.pack(anchor="w", padx=14, pady=(2, 10))
            else:
                self.result_retry.pack_forget()''')

# 3) 重跑入口：再点一次开始即可（采集阶段只会拿到未完成的节）
rep('''    def _populate_course_menu(self):''',
    '''    def _retry_unfinished(self):
        """结果卡上的重跑按钮：未完成的节会被重新采集，已有的会自动跳过。"""
        try:
            import tkinter.messagebox as mb
        except Exception:
            mb = None
        if getattr(self, "running", False):
            return
        if mb and not mb.askyesno("重跑未完成的节",
                                  "会重新采集「未完成」的小节再跑一遍，已完成的不动。\\n"
                                  "继续吗？"):
            return
        self._on_start_task()

    def _populate_course_menu(self):''')

# 4) 额度显示在预估行尾
rep('''            text=f"⏱ 单节 {lo//60}~{hi//60} 分 × {lanes} 路 ⇒ 单日 {cap} 节约 {per_day_min/60:.1f} 小时")''',
    '''            text=f"⏱ 单节 {lo//60}~{hi//60} 分 × {lanes} 路 ⇒ 单日 {cap} 节约 "
                 f"{per_day_min/60:.1f} 小时 · 今日已跑 {_quota_today(self._config)['lessons']} 节")''')

open(P, "w", encoding="utf-8").write(src)
print("patch28 ok")
