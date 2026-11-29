# -*- coding: utf-8 -*-
"""v4.2 补丁 29：审计 high 项收敛（T1/S1/D1/T3/E1/S3/S4）。"""
import sys

P = "src/welearn_gui.py"
src = open(P, encoding="utf-8").read()


def rep(old, new, cnt=1):
    global src
    n = src.count(old)
    if n != cnt:
        print("MISMATCH(%d):" % n, repr(old[:80]))
        sys.exit(1)
    src = src.replace(old, new)


# T1 开始按钮可重入
rep('''    def _on_start_task(self):
        if not self.selected_cid or not self.uid:''',
    '''    def _on_start_task(self):
        if getattr(self, "running", False):
            self._log("[!] 已经在运行了；要重来请先点「停止」。", "log_warning")
            return
        if not self.selected_cid or not self.uid:''')

# D1 result 补 base
rep('''              "reached": False, "elapsed": 0, "learned_total": 0, "capped": False}''',
    '''              "reached": False, "elapsed": 0, "learned_total": 0, "capped": False,
              "base": 0}''')
rep('''    result["reached"] = reached_final''',
    '''    result["reached"] = reached_final
    result["base"] = base_total''')

# E1 time_init 走 _text()
rep("""    if '学习数据不正确' in resp.text:""",
    """    if '学习数据不正确' in _text(resp):""", cnt=2)
rep("""    back = json.loads(resp.text)['comment']""",
    """    back = json.loads(_text(resp))['comment']""")

# T3 配额写入加锁
rep('''def _quota_add(cfg, lessons=0, seconds=0):
    """记一笔并落盘，返回最新账本。"""
    q = _quota_today(cfg)''',
    '''_QUOTA_LOCK = threading.Lock()


def _quota_add(cfg, lessons=0, seconds=0):
    """记一笔并落盘，返回最新账本（多路并发要串行，否则读-改-写丢更新）。"""
    with _QUOTA_LOCK:
        return _quota_add_locked(cfg, lessons, seconds)


def _quota_add_locked(cfg, lessons=0, seconds=0):
    q = _quota_today(cfg)''')

# S1 刷时长收尾
rep('''            self._set_running(False, "就绪")

    def _scroll_to_progress(self):''',
    '''            try:
                self.prog_badge.configure(
                    text="已停止" if msg["stopped"] else "已完成",
                    text_color=("#b45309", "#e0b070"))
                earned = int(getattr(self, "_earned_sec", 0))
                mm, ss = divmod(earned, 60)
                self.result_card.pack(fill="x", padx=14, pady=(0, 10), before=self.lane_area)
                self.result_title.configure(
                    text="刷时长已停止" if msg["stopped"] else "刷时长完成")
                self.result_big.configure(text=f"{mm:02d}:{ss:02d}")
                self.result_sub.configure(
                    text=f"本次入账 {earned}s · 错误 {msg['errors']} 个")
                self.result_hint.configure(
                    text="时长按心跳墙钟累加，已逐节回读校验" if not msg["errors"]
                    else "有失败项：日志里看具体课时，可重跑")
                self.result_retry.pack_forget()
                self._refresh_scrollregion()
            except Exception:
                pass
            self._set_running(False, "就绪")

    def _scroll_to_progress(self):''')

# S3 _task_total
rep('''        self.task_progress_bar.set(0, animate=False)
        if hasattr(self, "_lane_state"):''',
    '''        self.task_progress_bar.set(0, animate=False)
        self._task_total = 0
        if hasattr(self, "_lane_state"):''')
rep('''        elif t == "progress":
            current, total = msg["current"], msg["total"]''',
    '''        elif t == "progress":
            current, total = msg["current"], msg["total"]
            self._task_total = total''')

# S4 清空时销毁旧行
rep('''            self._lane_state.clear()
            self._render_lanes()''',
    '''            self._lane_state.clear()
            for _w in list(getattr(self, "lane_rows", {}).values()):
                try:
                    _w["row"].destroy()
                except Exception:
                    pass
            self.lane_rows.clear()
            self._render_lanes()''')

open(P, "w", encoding="utf-8").write(src)
print("patch29 ok")
