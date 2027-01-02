#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v4.8.3 自检：会话失效 / 门控异常 / 传输错误不再被误判成“题型不支持→轻量直提”。

覆盖：
  A. 响应分类（prelogin / FileNotFound.aspx / 滑块 / 限流 / 服务端 / 空响应）
  B. 两道门控：ret=1002、HTML 登录页、网络异常、正常放行
  C. scoAddr：HTML / 权限 JSON / ret!=0 / 网络异常 / 正常 URL
  D. startsco160928 的严格分类
  E. 旧流程在提交前遇到传输错误 → note=transport_error，绝不进入轻提
  F. 轻量直提：startsco / 心跳 / 写包 / 回读失败时保留传输类型；login 可重登重试一次，
     写包已接受后回读失效只重读、绝不重复写入
  G. worker：门控登录失效自动重登后重查；提交前登录失效重登重试一次；
     其余传输错误（含轻提）立即停手、记失败、不当作跳过、不继续下一节
  H. 并发 lane 行注册表带 row；旧 lane 行可以被清理
"""
import contextlib
import io
import json
import os
import sys
import threading
import types
from queue import Queue
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)
import welearn_gui as G  # noqa: E402

_stdout = io.StringIO()
PASS = 0
FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} :: {extra!r}"[:1400])


@contextlib.contextmanager
def patched(mapping):
    with contextlib.ExitStack() as st:
        for k, v in mapping.items():
            st.enter_context(mock.patch.object(G, k, v))
        yield


class FakeTime:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, sec):
        self.now += max(0.0, float(sec))


class Resp:
    def __init__(self, text, status=200, ctype="application/json", url=""):
        self.text = text
        self.encoding = "utf-8"
        self.status_code = status
        self.headers = {"Content-Type": ctype}
        self.url = url


def J(obj, **kw):
    return Resp(json.dumps(obj, ensure_ascii=False), **kw)


PREL = Resp("<script>top.location.href='/user/prelogin.aspx?loginret=1'</script>",
            ctype="text/html")
ASPNET_ERR = Resp("<html><title>Server Error in '/' Application.</title><body>"
                  "aspxerrorpath=/Ajax/SCO.aspx</body></html>",
                  ctype="text/html",
                  url="https://welearn.sflep.com/FileNotFound.aspx?aspxerrorpath=/Ajax/SCO.aspx")


def print_title(s):
    print(f"\n{s}")


# ── A. 响应分类 ─────────────────────────────────────────────────────
print_title("[A] 响应分类")
for label, resp, expect in [
    ("prelogin 脚本", PREL, "login"),
    ("FileNotFound.aspx 错误页", ASPNET_ERR, "login"),
    ("HTTP 401", Resp("", 401, "text/html"), "login"),
    ("滑块验证", Resp("<html>请完成滑块验证</html>", ctype="text/html"), "verify"),
    ("HTTP 403", Resp("forbidden", 403, "text/plain"), "verify"),
    ("HTTP 429", Resp("slow down", 429, "text/plain"), "rate_limit"),
    ("HTTP 502", Resp("bad gateway", 502, "text/html"), "server"),
    ("空响应 200", Resp("", 200, "application/json"), "empty"),
    ("HTML 维护页", Resp("<html>maintenance</html>", 200, "text/html"), "html"),
    ("纯文本", Resp("oops", 200, "text/plain"), "non_json"),
]:
    kind, msg = G._classify_response_issue(resp, resp.text)
    check(f"{label} → {expect}", kind == expect and bool(msg), (kind, msg))

pk, pm = G._json_permission_issue({"ret": 1002, "mess": "未获得进行此项操作的权限"})
check("JSON ret=1002 + 权限文案 → login", pk == "login" and "未获得进行此项操作" in pm, (pk, pm))
pk2 = G._json_permission_issue({"ret": "0"})
check("JSON ret=0 不是权限问题", pk2 is None, pk2)


# ── B. 门控 ─────────────────────────────────────────────────────────
print_title("[B] welearn_check_gates 不再静音放行")
class GateSess:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.calls.append(data.get("action"))
        rep = self.replies.pop(0)
        if isinstance(rep, Exception):
            raise rep
        return rep


s = GateSess([J({"ret": 1002, "mess": "未获得进行此项操作的权限"})])
blocked, why = G.welearn_check_gates(s, 13353306, 4395)
iss = G._get_last_issue(s, "gate") or {}
check("B1 isPausing ret=1002 → blocked，不再当成“没暂停”放行",
      blocked is True and "登录状态" in why and iss.get("kind") == "login", (blocked, why, iss))
check("B1 ret=1002 后不再继续请求 checkNoCaptcha", s.calls == ["isPausing"], s.calls)

s = GateSess([J({"ret": 0, "isPausing": False}), PREL])
blocked, why = G.welearn_check_gates(s, 13353306, 4395)
iss = G._get_last_issue(s, "gate") or {}
check("B2 checkNoCaptcha 返回 prelogin HTML → blocked/login",
      blocked is True and iss.get("kind") == "login" and "登录状态" in why, (blocked, why, iss))

s = GateSess([requests_err := __import__("requests").exceptions.ConnectionError("断网")])
blocked, why = G.welearn_check_gates(s, 13353306, 4395)
iss = G._get_last_issue(s, "gate") or {}
check("B3 门控请求网络异常 → blocked/network，而不是静音",
      blocked is True and iss.get("kind") == "network" and "无法确认" in why, (blocked, why, iss))

s = GateSess([J({"ret": -1, "mess": "服务繁忙"})])
blocked, why = G.welearn_check_gates(s, 13353306, 4395)
iss = G._get_last_issue(s, "gate") or {}
check("B4 门控返回非零 ret → blocked/ret", blocked is True and iss.get("kind") == "ret", (blocked, why, iss))

s = GateSess([J({"ret": 0, "isPausing": False}), J({"ret": 0, "status": 1})])
blocked, why = G.welearn_check_gates(s, 13353306, 4395)
check("B5 正常门控仍放行（返回二维 tuple，兼容旧测试）",
      blocked is False and why == "" and G._get_last_issue(s, "gate") is None, (blocked, why))


# ── C. scoAddr ──────────────────────────────────────────────────────
print_title("[C] welearn_get_sco_addr")
class PostSess:
    def __init__(self, handler):
        self.handler = handler
        self.posts = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append(dict(data or {}))
        rep = self.handler(data or {})
        if isinstance(rep, Exception):
            raise rep
        return rep

    def get(self, *a, **k):
        return Resp("", 200, "text/html")


s = PostSess(lambda d: PREL)
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
iss = G._get_last_issue(s, "scoAddr") or {}
check("C1 prelogin HTML → 不再抛裸 JSONDecodeError，issue=login",
      url is None and err and "login" in err and iss.get("kind") == "login", (url, err, iss))

s = PostSess(lambda d: ASPNET_ERR)
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
iss = G._get_last_issue(s, "scoAddr") or {}
check("C2 FileNotFound.aspx HTML → login issue", url is None and iss.get("kind") == "login", (err, iss))

s = PostSess(lambda d: J({"ret": 1002, "mess": "未获得进行此项操作的权限"}))
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
iss = G._get_last_issue(s, "scoAddr") or {}
check("C3 JSON ret=1002 → login issue", url is None and iss.get("kind") == "login", (err, iss))

s = PostSess(lambda d: J({"ret": -3, "mess": "no"}))
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
iss = G._get_last_issue(s, "scoAddr") or {}
check("C4 业务 ret!=0 → kind=ret（不是传输错误）",
      url is None and err == "scoAddr 返回 ret=-3" and iss.get("kind") == "ret", (err, iss))

s = PostSess(lambda d: __import__("requests").exceptions.Timeout("超时"))
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
iss = G._get_last_issue(s, "scoAddr") or {}
check("C5 网络异常 → scope network issue", url is None and iss.get("kind") == "network", (err, iss))

s = PostSess(lambda d: J({"ret": 0, "addr": "//cti.example/course/2/4-3.html"}))
url, err = G.welearn_get_sco_addr(s, 4395, "sco-1")
check("C6 正常 addr 解析成功并清空 issue",
      err is None and url == "https://cti.example/course/2/4-3.html"
      and G._get_last_issue(s, "scoAddr") is None, (url, err))


# ── D. startsco160928 ───────────────────────────────────────────────
print_title("[D] welearn_sco_requirements")
for label, reply, want_kind in [
    ("ret=1002", J({"ret": 1002, "mess": "未获得进行此项操作的权限"}), "login"),
    ("HTML 登录页", PREL, "login"),
    ("HTTP 502", Resp("bad gateway", 502, "text/html"), "server"),
    ("网络异常", __import__("requests").exceptions.ConnectionError("断网"), "network"),
]:
    s = PostSess(lambda d, _r=reply: _r)
    r = G.welearn_sco_requirements(s, 4395, 13353306, 808153, "sco-1")
    iss = G._get_last_issue(s, "startsco") or {}
    check(f"D {label} → ok=False / issue_kind={want_kind}",
          r.get("ok") is False and r.get("issue_kind") == want_kind
          and iss.get("kind") == want_kind, (r, iss))

s = PostSess(lambda d: J({"ret": 0, "timelitsec": 900, "useSeconds": 12,
                          "isscored": True, "review": False}))
r = G.welearn_sco_requirements(s, 4395, 13353306, 808153, "sco-1")
check("D 正常 ret=0 → ok=True 且清 issue",
      r.get("ok") is True and G._get_last_issue(s, "startsco") is None, r)


# ── E. 旧流程传输错误 → note=transport_error，不进入轻提 ─────────────
print_title("[E] welearn_curriculum_submit 传输错误短路")
PURE_READ = "<et-item><et-preface>read only</et-preface></et-item>"
SUBMIT_ARGS = (4395, 13353306, 808153, "sco-1", 81)

def fake_old_submit():
    return G.welearn_curriculum_submit(
        s, *SUBMIT_ARGS, learntime=0, stop_check=lambda: False, unitidx=4,
        adaptive=False, lesson_cap=0, progress_cb=None)

def run_submit_with(sco_addr, template, responder, extra=None):
    global s
    s = PostSess(responder)
    mapping = {
        "welearn_get_sco_addr": lambda *a, **k: sco_addr,
        "_fetch_sco_template_detail": lambda *a, **k: template,
    }
    if extra:
        mapping.update(extra)
    with patched(mapping):
        return fake_old_submit()

# E1 scoAddr 登录失效：根本不得到 startsco
mreq = mock.Mock(side_effect=AssertionError("不应调用 startsco"))
s = PostSess(lambda d: PREL)
with patched({"welearn_sco_requirements": mreq}):
    r = fake_old_submit()
check("E1 scoAddr 登录失效 → transport_error/login，未走 unsupported/manual",
      r.get("note") == "transport_error" and r.get("transport_kind") == "login"
      and r.get("transport_error") is True and r.get("way1") is False
      and r.get("way2") is False and r.get("selfcheck") is None
      and r.get("unsupported") is not True and r.get("manual") is not True
      and "未提交" in (r.get("selfcheck_detail") or ""), r)
check("E1 未发起任何 startsco 请求", mreq.call_count == 0 and s.posts[-1].get("action") == "scoAddr", s.posts)

# E2 模板抓取网络异常
r = run_submit_with(("https://x/index.html", None), (None, "网络异常（ConnectionError）"),
                    lambda d: Resp("", 200, "text/html"))
check("E2 模板抓取网络异常 → transport_error/network，不是 unsupported",
      r.get("note") == "transport_error" and r.get("transport_kind") == "network"
      and r.get("unsupported") is not True and s.posts == [], (r, s.posts))

# E3 模板 404 仍是业务上的 courseware_missing（保持旧语义，被拦截但不是传输错误）
r = run_submit_with(("https://x/index.html", None),
                    (None, "平台课件资源不存在（HTTP 404）"),
                    lambda d: Resp("", 200, "text/html"))
check("E3 模板 404 → 仍为 unsupported/courseware_missing（不误判成登录失效）",
      r.get("note") == "unsupported" and r.get("courseware_missing") is True
      and not r.get("transport_error"), r)

# E4 startsco ret=1002 → transport_error，开始写之前就停
r = run_submit_with(("https://x/index.html", None), (PURE_READ, None),
                    lambda d: J({"ret": 1002, "mess": "未获得进行此项操作的权限"}))
check("E4 startsco ret=1002 → transport_error，未进入心跳/写包",
      r.get("note") == "transport_error" and r.get("transport_error") is True
      and r.get("way1") is False and r.get("way2") is False
      and [p.get("action") for p in s.posts] == ["startsco160928"], (r, s.posts))
check("E4 startsco 权限错误被归为 login/ret（可重登或停手）",
      r.get("transport_kind") in ("login", "ret") and "未提交" in (r.get("selfcheck_detail") or ""), r)

# E5 startsco 网络异常
r = run_submit_with(("https://x/index.html", None), (PURE_READ, None),
                    lambda d: __import__("requests").exceptions.ConnectionError("断网"))
check("E5 startsco 网络异常 → transport_error/network",
      r.get("note") == "transport_error" and r.get("transport_kind") == "network", r)


# ── F. 轻量直提 ─────────────────────────────────────────────────────
print_title("[F] welearn_light_submit 传输错误保留 + 会话恢复 + 不重复写")
GOOD_ROW = {"done": True, "iscomplete": "已完成", "crate": 81, "learntime": "00:00:41"}
GOOD_CMI = {"completion": "completed", "progress": "1", "interactions": 0, "scaled": "81"}

class LightSess:
    def __init__(self, responder):
        self.responder = responder
        self.posts = []

    def post(self, url, data=None, headers=None, timeout=None):
        act = (data or {}).get("action")
        self.posts.append(act)
        rep = self.responder(act, data or {})
        if isinstance(rep, Exception):
            raise rep
        return rep


def ok_writes(act, data):
    if act == "setscoinfo":
        return Resp('{"ret":0}')
    if act == "savescoinfo160928":
        return Resp('{"ret":0,"isAutoCommit":"false"}')
    return Resp('{"ret":0}')


def run_light(responder, *, dwell=0.0, relogin_cb=None, req_fn=None, row_fn=None,
              cmi_fn=None, hb_fn=None):
    ft = FakeTime()
    calls = {"req": 0, "hb": 0, "row": 0, "cmi": 0, "ends": 0, "write": []}
    def default_req(s, *a, **k):
        G._clear_last_issue(s, "startsco")
        return {"ok": True, "timelitsec": 0, "use_seconds": 0, "isscored": True}
    def default_row(s, *a, **k):
        G._clear_last_issue(s, "lessons")
        return dict(GOOD_ROW)
    def default_cmi(s, *a, **k):
        G._clear_last_issue(s, "cmi")
        return dict(GOOD_CMI)
    def default_hb(s, *a, **k):
        G._clear_last_issue(s, "heartbeat")
        return True
    def counting_writes(act, data):
        calls["write"].append(act)
        return responder(act, data)
    sess = LightSess(counting_writes)
    def req_wrap(*a, **k):
        calls["req"] += 1
        return (req_fn or default_req)(*a, **k)
    def row_wrap(*a, **k):
        calls["row"] += 1
        return (row_fn or default_row)(*a, **k)
    def cmi_wrap(*a, **k):
        calls["cmi"] += 1
        return (cmi_fn or default_cmi)(*a, **k)
    def hb_wrap(*a, **k):
        calls["hb"] += 1
        r = (hb_fn or default_hb)(*a, **k)
        return r
    def end(s, uid):
        calls["ends"] += 1
    mapping = {
        "time": ft,
        "welearn_sco_requirements": req_wrap,
        "welearn_time_heartbeat": hb_wrap,
        "welearn_read_lesson_state": row_wrap,
        "welearn_read_cmi": cmi_wrap,
        "welearn_end_sco": end,
    }
    with patched(mapping):
        r = G.welearn_light_submit(sess, 4395, 13353306, 808153, "sco-1", 81,
                                   unitidx=4, dwell=dwell, stop_check=None,
                                   relogin_cb=relogin_cb)
    return r, sess, calls


def clear_all(s):
    for src in ("startsco", "heartbeat", "lessons", "cmi", "light_save"):
        G._clear_last_issue(s, src)


# F1 startsco 登录失效 → 重登一次 → 重试成功
state = {"relogin": 0}
def req_f1(s, *a, **k):
    state["req"] = state.get("req", 0) + 1
    if state["req"] == 1:
        G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "startsco")
        return {"ok": False, "error": "startsco 请求失败（login）", "issue_kind": "login"}
    G._clear_last_issue(s, "startsco")
    return {"ok": True, "timelitsec": 0, "use_seconds": 0, "isscored": True}
def relog_f1(gen):
    state["relogin"] += 1
    state["relogin_arg"] = gen
    return True
r, sess, c = run_light(ok_writes, relogin_cb=relog_f1, req_fn=req_f1)
check("F1 startsco 登录失效 → 重登一次并成功，最终 ok/light_ok",
      r.get("ok") is True and r.get("note") == "light_ok" and state["relogin"] == 1
      and c["req"] == 2 and c["write"] == ["setscoinfo", "savescoinfo160928"],
      (r, state, c))

# F2 startsco 登录失效但无重登能力 → light_failed + transport login
def req_f2(s, *a, **k):
    G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "startsco")
    return {"ok": False, "error": "startsco 请求失败（login）", "issue_kind": "login"}
r, sess, c = run_light(ok_writes, req_fn=req_f2)
check("F2 无法重登 → light_failed/transport login，且绝不写包",
      r.get("ok") is False and r.get("note") == "light_failed"
      and r.get("transport_error") is True and r.get("transport_kind") == "login"
      and "startsco 失败" in r.get("light_detail", "") and c["write"] == [], (r, c))

# F3 写包时登录失效 → 只发 setscoinfo，不发 savescoinfo，保留 login
def write_login(act, data):
    if act == "setscoinfo":
        return PREL
    raise AssertionError("setscoinfo 被拒后不应再 savescoinfo")
r, sess, c = run_light(write_login)
check("F3 setscoinfo 返回登录页 → transport login，不后续保存",
      r.get("ok") is False and r.get("transport_error") is True
      and r.get("transport_kind") == "login"
      and "setscoinfo 未返回 ret=0" in r.get("light_detail", "")
      and c["write"] == ["setscoinfo"] and c["row"] == 0, (r, c))

# F4 平台明确业务拒绝（合法 JSON ret!=0）→ 不是传输错误
def write_ret(act, data):
    if act == "setscoinfo":
        return J({"ret": 5, "mess": "业务拒绝"})
    return J({"ret": 0})
r, sess, c = run_light(write_ret)
check("F4 setscoinfo 业务 ret=5 → 普通失败，不标 transport",
      r.get("ok") is False and r.get("note") == "light_failed"
      and not r.get("transport_error") and "ret=5" in r.get("light_detail", "")
      and c["write"] == ["setscoinfo"], r)

# F5 写包已被接受，回读登录失效 → 只重登重读，不重发写请求
f5 = {"relogin": 0, "logged": False}
def row_f5(s, *a, **k):
    if not f5["logged"]:
        G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "lessons")
        return None
    G._clear_last_issue(s, "lessons")
    return dict(GOOD_ROW)
def cmi_f5(s, *a, **k):
    if not f5["logged"]:
        G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "cmi")
        return None
    G._clear_last_issue(s, "cmi")
    return dict(GOOD_CMI)
def relog_f5(gen):
    f5["relogin"] += 1
    f5["logged"] = True
    return True
r, sess, c = run_light(ok_writes, relogin_cb=relog_f5, row_fn=row_f5, cmi_fn=cmi_f5)
check("F5 写包后回读登录失效 → 重登重读成功，写包仍只有一次",
      r.get("ok") is True and r.get("note") == "light_ok" and f5["relogin"] == 1
      and c["write"] == ["setscoinfo", "savescoinfo160928"]
      and c["row"] == 5 and c["cmi"] == 5, (r, f5, c))

# F6 写包后回读登录失效且重登失败 → 保留「回读未确认」+ 原因 + transport login
f6 = {"relogin": 0}
def row_f6(s, *a, **k):
    G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "lessons")
    return None
def cmi_f6(s, *a, **k):
    G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "cmi")
    return None
def relog_f6(gen):
    f6["relogin"] += 1
    return False
r, sess, c = run_light(ok_writes, relogin_cb=relog_f6, row_fn=row_f6, cmi_fn=cmi_f6)
ld = r.get("light_detail", "")
check("F6 回读登录失效且无法重登 → light_failed/transport login",
      r.get("ok") is False and r.get("transport_error") is True
      and r.get("transport_kind") == "login" and f6["relogin"] == 1
      and ld.startswith("回读未确认（列表未读到；cmi未读到）")
      and "列表回读失败" in ld and "CMI回读失败" in ld
      and c["write"] == ["setscoinfo", "savescoinfo160928"], (r, f6, c))

# F7 回读普通未确认（未done，无 issue）→ 不标传输错误
def row_f7(s, *a, **k):
    return {"done": False, "iscomplete": "未完成", "crate": "", "learntime": "00:00:41"}
def cmi_f7(s, *a, **k):
    return {"completion": "not_attempted", "progress": "0", "interactions": 0, "scaled": ""}
r, sess, c = run_light(ok_writes, row_fn=row_f7, cmi_fn=cmi_f7)
check("F7 平台只返回未完成（非传输错误）→ 保持普通失败",
      r.get("ok") is False and r.get("note") == "light_failed"
      and not r.get("transport_error")
      and r.get("light_detail", "").startswith("回读未确认（列表=未完成"), r)

# F8 等时长途中连续 3 次心跳登录失效 → 重登补一次心跳，成功继续
f8 = {"relogin": 0, "logged": False, "hb": 0}
def hb_f8(s, *a, **k):
    f8["hb"] += 1
    if not f8["logged"]:
        G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "heartbeat")
        return False
    G._clear_last_issue(s, "heartbeat")
    return True
def relog_f8(gen):
    f8["relogin"] += 1
    f8["logged"] = True
    return True
r, sess, c = run_light(ok_writes, dwell=35.0, relogin_cb=relog_f8, hb_fn=hb_f8)
check("F8 心跳登录失效 → 重登补心跳后成功，最终 ok",
      r.get("ok") is True and r.get("note") == "light_ok" and f8["relogin"] == 1
      and f8["hb"] == 5 and c["write"] == ["setscoinfo", "savescoinfo160928"],
      (r, f8, c))

# F9 心跳登录失效且无法重登 → transport login，不写包
def hb_f9(s, *a, **k):
    G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "heartbeat")
    return False
r, sess, c = run_light(ok_writes, dwell=35.0, hb_fn=hb_f9)
check("F9 心跳登录失效且无法重登 → light_failed/transport login，不写包",
      r.get("ok") is False and r.get("transport_error") is True
      and r.get("transport_kind") == "login"
      and "心跳连续 3 次失败" in r.get("light_detail", "")
      and c["write"] == [], (r, c))


# ── G. worker ───────────────────────────────────────────────────────
print_title("[G] _curriculum_worker 会话恢复 / 传输错误停手")
class Q:
    def __init__(self):
        self.items = []
        self.lk = threading.Lock()
    def put(self, x):
        with self.lk:
            self.items.append(x)

def mk_worker_app():
    lesson = {"id": "sco-1", "location": "Unit1 Writing", "iscomplete": "未完成", "crate": ""}
    app = types.SimpleNamespace(
        selected_cid=4395, uid=13353306, classid=808153,
        session=types.SimpleNamespace(cookies={}, headers={}),
        curriculum_duration=120, curriculum_rate=81, curriculum_random=False,
        curriculum_max_threads=1, lesson_cap=0, daily_lesson_cap=0,
        cooldown_every=0, cooldown_range=(1, 2), big_break_every=0,
        big_break_range=(1, 2), allow_redo_done=False, lesson_only=False,
        stop_requested=False, _config={}, _selected_scids={"sco-1"}, units=[],
        message_queue=Q(), login_username="tester", login_password="pw",
        login_mode="phone")
    return app, [(4, lesson)]


def old_success():
    return {"note": "", "way1": True, "way2": True, "stopped": False,
            "elapsed": 120, "target": 120, "verified": 120, "base": 0, "capped": False,
            "selfcheck": True, "selfcheck_detail": "ok", "sco_type": "objective",
            "elements": 1, "timelitsec": 0, "learned_total": 120}


def run_worker(mode, login_ok=True):
    app, lessons = mk_worker_app()
    st = {"gate": 0, "old": 0, "light": 0, "logins": 0, "relogin_cb_ok": False}

    def fake_gate(s, uid, cid):
        st["gate"] += 1
        if mode == "gate_login_once" and st["gate"] == 1:
            G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "gate")
            return True, "无法确认平台登录状态（登录状态已失效）"
        if mode == "gate_login_always":
            G._set_last_issue(s, "login", "登录状态已失效，请重新登录", "gate")
            return True, "无法确认平台登录状态（登录状态已失效）"
        if mode == "gate_network":
            G._set_last_issue(s, "network", "平台门控检查请求失败（ConnectionError: 断网）", "gate")
            return True, "平台门控检查请求失败；无法确认账号状态，已停止本节。"
        G._clear_last_issue(s, "gate")
        return False, ""

    def fake_old(s, cid, uid, classid, scoid, cr, **kw):
        st["old"] += 1
        if mode == "old_login_once" and st["old"] == 1:
            G._set_last_issue(s, "scoAddr", "登录状态已失效，请重新登录", "scoAddr")
            return {"note": "transport_error", "transport_error": True,
                    "transport_kind": "login",
                    "transport_detail": "scoAddr 请求失败（login：登录状态已失效）",
                    "way1": False, "way2": False, "stopped": False, "selfcheck": None,
                    "selfcheck_detail": "未提交：登录失效", "parse_err": "未提交：登录失效",
                    "elapsed": 0, "target": 0}
        if mode == "old_login_always":
            G._set_last_issue(s, "scoAddr", "登录状态已失效，请重新登录", "scoAddr")
            return {"note": "transport_error", "transport_error": True,
                    "transport_kind": "login",
                    "transport_detail": "scoAddr 请求失败（login：登录状态已失效）",
                    "way1": False, "way2": False, "stopped": False, "selfcheck": None,
                    "selfcheck_detail": "未提交：登录失效", "parse_err": "未提交：登录失效",
                    "elapsed": 0, "target": 0}
        if mode == "old_verify":
            return {"note": "transport_error", "transport_error": True,
                    "transport_kind": "verify",
                    "transport_detail": "scoAddr 请求失败（verify：平台要求滑块验证）",
                    "way1": False, "way2": False, "stopped": False, "selfcheck": None,
                    "selfcheck_detail": "未提交：滑块验证", "parse_err": "未提交：滑块验证",
                    "elapsed": 0, "target": 0}
        if mode in ("manual_light_login", "manual_light_network") or mode == "manual_light_ok":
            return {"note": "manual", "way1": False, "way2": False, "stopped": False,
                    "elapsed": 0, "target": 0, "verified": None, "base": 0, "capped": False,
                    "selfcheck": False, "selfcheck_detail": "需人工", "parse_err": "录音题",
                    "manual_types": ["录音"], "timelitsec": 0, "learned_total": 0}
        return old_success()

    def fake_light(s, cid, uid, classid, scoid, cr, **kw):
        st["light"] += 1
        st["relogin_cb_ok"] = callable(kw.get("relogin_cb"))
        detail = "回读未确认（列表未读到；cmi未读到）｜列表回读失败：登录已失效；CMI回读失败：登录已失效"
        if mode == "manual_light_login":
            return {"ok": False, "note": "light_failed", "light_submit": True,
                    "light_detail": detail, "transport_error": True,
                    "transport_kind": "login", "transport_detail": detail,
                    "way1": False, "way2": False, "stopped": False, "selfcheck": False,
                    "selfcheck_detail": detail, "crate": cr}
        if mode == "manual_light_network":
            return {"ok": False, "note": "light_failed", "light_submit": True,
                    "light_detail": "回读未确认（cmi未读到）｜CMI回读失败：断网",
                    "transport_error": True, "transport_kind": "network",
                    "transport_detail": "回读未确认（cmi未读到）｜CMI回读失败：断网",
                    "way1": False, "way2": False, "stopped": False, "selfcheck": False,
                    "selfcheck_detail": "回读未确认", "crate": cr}
        return {"ok": True, "note": "light_ok", "light_submit": True,
                "light_detail": "已完成｜正确率 81%（平台回读 81）｜学时 41s｜无作答占位",
                "crate": cr, "isscored": True, "elapsed": 40, "target": 40,
                "verified": 41, "base": 0, "capped": False, "timelitsec": 0,
                "way1": True, "way2": True, "stopped": False, "selfcheck": True,
                "selfcheck_detail": "ok", "sco_type": "light", "elements": 0}

    def fake_login(sess, user, pwd):
        st["logins"] += 1
        if not login_ok:
            return False, "密码错误"
        sess.cookies.update({"auth": "fresh"})
        return True, []

    lane_objs = []
    def fake_clone(s):
        o = types.SimpleNamespace(cookies=dict(getattr(s, "cookies", {})), headers={})
        lane_objs.append(o)
        return o

    mapping = {
        "in_active_window": lambda ts=None: (True, ""),
        "_collect_lessons": lambda a, **k: (lessons, ""),
        "_lesson_done": lambda c: False,
        "_clone_session": fake_clone,
        "welearn_check_gates": fake_gate,
        "_quota_today": lambda cfg: {"lessons": 0, "seconds": 0},
        "_quota_add": lambda cfg, **k: {"lessons": 1, "seconds": 120},
        "welearn_curriculum_submit": fake_old,
        "welearn_light_submit": fake_light,
        "welearn_password_login": fake_login,
        "_reset_ua_profile": lambda s: None,
    }
    with patched(mapping):
        G._curriculum_worker(app)
    return st, app, lane_objs


def msgs_of(app, t):
    return [m for m in app.message_queue.items if m.get("type") == t]


def text_of(app):
    return "\n".join(str(m.get("text") or "") for m in app.message_queue.items)


# G1 门控登录失效 → 自动重登 → 重查门控 → 正常完成
st, app, lanes = run_worker("gate_login_once")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
check("G1 门控登录失效 → 重登1次并重查门控，随后正常成功",
      st["logins"] == 1 and st["gate"] == 2 and st["old"] == 1 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("way1") is True and dones[0].get("way2") is True
      and comp.get("way1_ok") == 1 and comp.get("way1_fail") == 0
      and app.stop_requested is False and lanes and lanes[0].cookies.get("auth") == "fresh",
      (st, lanes, dones, comp))

# G2 门控登录失效且重登失败 → 不再重查，立即停手，记失败
st, app, lanes = run_worker("gate_login_always", login_ok=False)
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
check("G2 门控登录失效且重登失败 → 只查一次门控、不提交、停手记失败",
      st["logins"] == 1 and st["gate"] == 1 and st["old"] == 0 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("unsupported") is False and dones[0].get("manual") is False
      and comp.get("way1_fail") == 1 and comp.get("stopped") is True
      and app.stop_requested is True and "登录状态" in text_of(app), (st, dones, comp, text_of(app)))

# G3 门控网络异常 → 不试图重登、不提交、停手、明确提示不是题型问题
st, app, lanes = run_worker("gate_network")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
t = text_of(app)
check("G3 门控网络异常 → 不重登、不提交、不兜底，停手记失败",
      st["logins"] == 0 and st["old"] == 0 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("unsupported") is False and comp.get("way1_fail") == 1
      and app.stop_requested is True and "这不是课程题型不支持" in t
      and "已停止后续小节" in t and "请求失败" in t, (st, dones, comp, t))

# G4 提交前登录失效 → 重登重试一次 → 成功
st, app, lanes = run_worker("old_login_once")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
check("G4 旧流程传输错误 login → 重登一次并重试，最终成功",
      st["logins"] == 1 and st["old"] == 2 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("way1") is True and dones[0].get("way2") is True
      and comp.get("way1_ok") == 1 and comp.get("way1_fail") == 0
      and app.stop_requested is False, (st, dones, comp, text_of(app)))

# G5 提交前登录失效且重登失败 → transport 分支停手，不进入轻提
st, app, lanes = run_worker("old_login_always", login_ok=False)
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
t = text_of(app)
check("G5 旧流程 login 重登失败 → 停手，不把传输错误当 unsupported/manual",
      st["logins"] == 1 and st["old"] == 1 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("way1") is False and dones[0].get("way2") is False
      and dones[0].get("unsupported") is False and dones[0].get("manual") is False
      and comp.get("way1_fail") == 1 and comp.get("stopped") is True
      and app.stop_requested is True and "未确认完成" in t
      and "登录状态失效" in t and "自动重新登录失败" in t, (st, dones, comp, t))

# G6 提交前滑块验证 → 不尝试重登，transport 停手
st, app, lanes = run_worker("old_verify")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
t = text_of(app)
check("G6 旧流程 verify → 不重登、不进入轻提、停手记失败",
      st["logins"] == 0 and st["old"] == 1 and st["light"] == 0
      and len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("unsupported") is False and comp.get("way1_fail") == 1
      and app.stop_requested is True and "滑块验证" in t
      and "已停止后续小节" in t, (st, dones, comp, t))

# G7 轻提回读登录失效 → worker 停手并明确不是题型问题
st, app, lanes = run_worker("manual_light_login")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
t = text_of(app)
check("G7 轻提传输错误 login → 停手、记失败、不标 skip，且已把重登回调传入",
      st["light"] == 1 and st["old"] == 1 and st["logins"] == 0
      and st["relogin_cb_ok"] is True and len(dones) == 1
      and dones[0].get("stopped") is True and dones[0].get("way1") is False
      and dones[0].get("way2") is False and dones[0].get("unsupported") is False
      and dones[0].get("manual") is False and comp.get("way1_fail") == 1
      and comp.get("way1_ok") == 0 and app.stop_requested is True
      and "轻量直提时登录状态失效" in t and "不是课程题型不支持" in t
      and "按失败记录" not in t and "跳过" not in t.split("这不是课程题型不支持")[0],
      (st, dones, comp, t))

# G8 轻提回读网络异常 → 同样停手、不继续下一节
st, app, lanes = run_worker("manual_light_network")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
t = text_of(app)
check("G8 轻提传输错误 network → 停手、记失败、不继续",
      st["light"] == 1 and len(dones) == 1 and dones[0].get("stopped") is True
      and dones[0].get("unsupported") is False and comp.get("way1_fail") == 1
      and app.stop_requested is True and "轻量直提时出现网络/服务异常" in t
      and "已停止后续小节" in t, (st, dones, comp, t))

# G9 轻提正常成功 → 仍按成功记
st, app, lanes = run_worker("manual_light_ok")
dones = msgs_of(app, "lane_done")
comp = msgs_of(app, "curriculum_complete")[-1]
check("G9 轻提正常成功 → 恰好1条成功 lane_done，失败0，未误停手",
      st["light"] == 1 and len(dones) == 1
      and dones[0].get("way1") is True and dones[0].get("way2") is True
      and dones[0].get("stopped") is False and comp.get("way1_ok") == 1
      and comp.get("way1_fail") == 0 and app.stop_requested is False,
      (st, dones, comp, text_of(app)))


# ── H. 并发行注册表 ────────────────────────────────────────────────
print_title("[H] _ensure_lane_row 带 row 引用")
import inspect
src = inspect.getsource(G.WelearnApp._ensure_lane_row)
check("H1 _ensure_lane_row 字典包含 row: row，start_task 可按旧行清理",
      '"row": row' in src or "'row': row" in src, src)
src_start = inspect.getsource(G.WelearnApp._on_start_task)
check("H2 _on_start_task 清理旧并发行仍使用 d['row']", '["row"]' in src_start or "['row']" in src_start, "")


print(f"\nv4.8.3 自检：{PASS} 通过 / {FAIL} 失败")
if FAIL:
    sys.exit(1)
