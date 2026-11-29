# -*- coding: utf-8 -*-
"""v4.3 补丁 32：文案跟着行为改——完成状态已写入就不再吓唬人；模式说明不再挤成两行。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()

old = '''            app.message_queue.put({"type": tag, "text": f'  {tag_pre}{ok_txt} {sv_txt}｜{detail}'})
            if r["timelitsec"] and (r["verified"] or 0) < r["timelitsec"]:
                app.message_queue.put({"type": "log_warning",
                                       "text": f'  ⚠ 该课时时长仍未达标，再跑一次会自动补齐剩余部分'})'''
new = '''            app.message_queue.put({"type": tag, "text": f'  {tag_pre}{ok_txt} {sv_txt}｜{detail}'})
            if r["timelitsec"] and (r["verified"] or 0) < r["timelitsec"]:
                # 完成状态已经写进去了（平台按 completion_status 判定，不看学时），
                # 这里只提示“学时还差多少”，别让人以为没成功。
                need = int(r["timelitsec"]) - int(r["verified"] or 0)
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'  · 已完成状态已记录；学时 {r["verified"] or 0}/{r["timelitsec"]}s，'
                            f'还差约 {max(1, need // 60)} 分钟，需要学时再用「刷课并计时」补'})'''
if src.count(old) != 1:
    print("MISMATCH warn block", src.count(old))
    sys.exit(1)
src = src.replace(old, new)

old2 = '''            mode_row, text="", font=ctk.CTkFont(size=11), justify="left", wraplength=520,'''
new2 = '''            mode_row, text="", font=ctk.CTkFont(size=11), justify="left", wraplength=640,'''
if src.count(old2) != 1:
    print("MISMATCH wraplength", src.count(old2))
    sys.exit(1)
src = src.replace(old2, new2)

open(P, "w", encoding="utf-8").write(src)
print("patch32 ok")
