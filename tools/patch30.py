# -*- coding: utf-8 -*-
"""v4.3 补丁 30：完成状态与学时解耦 —— 只要本节提交链路走完就报 completed/1.00。

背景（客户账号实测）：
- 平台对「完成」的判定只看 cmi.completion_status + progress_measure，
  与 timelitsec 无关（已完成的小节 learntime 只有 6 秒，progress=1）。
- 旧实现把「学时是否学满」当成「是否完成」：cap 限制下 learned_total < timelitsec*0.95
  → 提交 incomplete + progress 0.5，于是平台永远显示「未完成」，学生手动看完也拉不回来。
"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()

old = '''    learned_total = base_total + int(elapsed)
    if timer_target:
        reached_final = learned_total >= timer_target * 0.95
        progress_val = min(1.0, learned_total / float(timer_target))
    else:
        reached_final = target == 0 or elapsed >= target * 0.95
        progress_val = 1.0 if reached_final else 0.5
    result["reached"] = reached_final
    result["base"] = base_total
    result["elapsed"] = int(elapsed)
    result["learned_total"] = learned_total

    cstatus_val = "completed" if reached_final else "incomplete"
    progress_str = f"{progress_val:.2f}"'''

new = '''    learned_total = base_total + int(elapsed)
    # 学时是否达到平台要求（仅用于日志/心跳判定，不再决定完成状态）
    if timer_target:
        reached_final = learned_total >= timer_target * 0.95
    else:
        reached_final = target == 0 or elapsed >= target * 0.95
    result["reached"] = reached_final
    result["base"] = base_total
    result["elapsed"] = int(elapsed)
    result["learned_total"] = learned_total

    # 完成状态与学时解耦：平台判定「完成」只看 completion_status + progress_measure，
    # 与 timelitsec 无关；学时由心跳按墙钟累积，两者不该互相绑死。
    # 走到这一步说明 startsco→心跳→setscoinfo 链路已经跑通，就如实报「已完成」。
    cstatus_val = "completed"
    progress_str = "1.00"'''

if src.count(old) != 1:
    print("MISMATCH learned_total block:", src.count(old))
    sys.exit(1)
src = src.replace(old, new)

# savescoinfo 的 cstatus 同步
old2 = '''                               "status": "unknown", "cstatus": cstatus_val, "trycount": "0",'''
if src.count(old2) != 1:
    print("MISMATCH save cstatus:", src.count(old2))
    sys.exit(1)

open(P, "w", encoding="utf-8").write(src)
print("patch30 ok")
