# -*- coding: utf-8 -*-
"""v4.3 补丁 33：日额度用完时给一次「继续」选择，别让客户以为卡死。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()

old = '''    daily_cap = _quota_left(getattr(app, "_config", None), getattr(app, 'daily_lesson_cap', 24))'''
new = '''    _override = bool(getattr(app, "_quota_override", False))
    daily_cap = (10 ** 6 if _override else
                 _quota_left(getattr(app, "_config", None), getattr(app, 'daily_lesson_cap', 24)))'''
if src.count(old) != 1:
    print("MISMATCH quota", src.count(old))
    sys.exit(1)
src = src.replace(old, new)

old2 = '''        app.message_queue.put({"type": "log_error",
                               "text": "🛑 今天的单日上限已经用完了（防集中完成）。想去掉限制，"
                                       "到设置里把「单日上限」调大，或明天再跑。"})'''
new2 = '''        app.message_queue.put({"type": "log_error",
                               "text": "🛑 今天的单日上限已经用完了（防集中完成被复核）。"
                                       "想继续就在弹窗里选「继续」，或明天再跑。"})'''
if src.count(old2) != 1:
    print("MISMATCH quota msg", src.count(old2))
    sys.exit(1)
src = src.replace(old2, new2)

# 开始前询问一次
old3 = '''        mode = self.task_mode_var.get()  # "curriculum" or "timeonly"'''
new3 = '''        mode = self.task_mode_var.get()  # curriculum / lessononly / timeonly

        # 今日额度用完了：先问一次，别让人看到「一启动就停」以为坏了
        self._quota_override = False
        if mode in ("curriculum", "lessononly"):
            try:
                left = _quota_left(getattr(self, "_config", None),
                                   getattr(self, "daily_lesson_cap", 24))
                if left <= 0:
                    used = _quota_today(getattr(self, "_config", None))["lessons"]
                    if messagebox.askyesno(
                            "今日额度已用完",
                            f"今天已经跑了 {used} 节，达到单日上限。\\n\\n"
                            "继续跑会更像「集中完成」，被平台复核的概率会升高。\\n"
                            "确定今天继续吗？"):
                        self._quota_override = True
                        self._log("[!] 已选择今天继续，本次不受单日上限限制", "log_warning")
                    else:
                        self._log("今天先到这里：额度已用完，明天再跑更安全", "log_warning")
                        return
            except Exception:
                pass'''
if src.count(old3) != 1:
    print("MISMATCH start hook", src.count(old3))
    sys.exit(1)
src = src.replace(old3, new3)

open(P, "w", encoding="utf-8").write(src)
print("patch33 ok")
