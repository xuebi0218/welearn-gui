# -*- coding: utf-8 -*-
"""v4.2 补丁 27：修多路刷时长混用主 Session + 单实例锁 + 跨运行日配额账本。"""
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


# ── 1. 心跳/收尾误用 app.session（多路时 Cookie 与连接池互相污染）──
rep('''                welearn_time_heartbeat(app.session, cid, uid, scoid, str(elapsed),''',
    '''                welearn_time_heartbeat(session, cid, uid, scoid, str(elapsed),''')
rep('''        welearn_time_heartbeat(app.session, cid, uid, scoid, str(elapsed),''',
    '''        welearn_time_heartbeat(session, cid, uid, scoid, str(elapsed),''')
rep('''        ok = welearn_time_finalize(app.session, cid, uid, scoid,''',
    '''        ok = welearn_time_finalize(session, cid, uid, scoid,''')

# ── 2. 单实例锁：两个进程同账号跑会互相顶票据 ──
rep('''# ═══ 版本号：全项目唯一来源 ═══''',
    '''# ═══ 单实例锁：同机只允许一个窗口，否则两个进程同账号会互相顶掉 studyTicket ═══
_SINGLETON_PORT = 47821
_singleton_sock = None


def acquire_singleton():
    """占用一个本地端口当锁；占不到说明已有一个实例在跑。"""
    global _singleton_sock
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", _SINGLETON_PORT))
        s.listen(1)
        _singleton_sock = s
        return True
    except OSError:
        s.close()
        return False


def release_singleton():
    global _singleton_sock
    if _singleton_sock is not None:
        try:
            _singleton_sock.close()
        except Exception:
            pass
        _singleton_sock = None


# ═══ 版本号：全项目唯一来源 ═══''')

# 入口处加锁
rep('''    app = WelearnApp()''',
    '''    if not acquire_singleton():
        try:
            import tkinter.messagebox as mb
            mb.showwarning("WeLearn 学习助手",
                           "已经有一个窗口在运行了。\\n\\n"
                           "同一台电脑同时开两个会互相顶掉学习票据，"
                           "导致时长记不上，所以这里直接拦住。")
        except Exception:
            pass
        sys.exit(0)
    app = WelearnApp()''')

# 退出时释放
rep('''        self.root.destroy()''',
    '''        release_singleton()
        self.root.destroy()''')

# ── 3. 跨运行日配额账本（模块级，读写同一个 config 文件）──
rep('''def _save_config(cfg):''',
    '''def _quota_today(cfg):
    """取当天的累计账本；跨天自动归零。"""
    today = time.strftime("%Y-%m-%d")
    q = (cfg or {}).get("daily_quota") or {}
    if q.get("date") != today:
        return {"date": today, "lessons": 0, "seconds": 0}
    return {"date": today, "lessons": int(q.get("lessons") or 0),
            "seconds": int(q.get("seconds") or 0)}


def _quota_add(cfg, lessons=0, seconds=0):
    """记一笔并落盘，返回最新账本。"""
    q = _quota_today(cfg)
    q["lessons"] += int(lessons)
    q["seconds"] += int(seconds)
    try:
        cfg["daily_quota"] = q
        _save_config(cfg)
    except Exception:
        pass
    return q


def _quota_left(cfg, cap):
    """今天还能跑几节。"""
    try:
        cap = int(cap)
    except (TypeError, ValueError):
        cap = 24
    return max(0, cap - _quota_today(cfg)["lessons"])


def _save_config(cfg):''')

open(P, "w", encoding="utf-8").write(src)
print("patch27 ok")
