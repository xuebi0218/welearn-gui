# -*- coding: utf-8 -*-
"""
Welearn 刷课工具 GUI（CustomTkinter 桌面应用）。

当前版本 v4.8.3 —— 登录态失效 / 传输错误与“题型不支持”分离：
  1. 会话过期或被顶掉时，平台会把接口重定向到 prelogin / FileNotFound 的 HTML。
     旧版把 scoAddr 的 JSONDecodeError 当成 unsupported，再去走轻量直提，
     结果写请求与列表/CMI 回读也拿不到 JSON，整批显示“回读未确认”。
  2. 现在每个接口记录失败类别（login / verify / rate_limit / server / network /
     empty / html / non_json 等）；门控、scoAddr、startsco 失败不再被静默放行，
     传输失败在进入轻量直提前截断并停止后续小节，不再批量记成失败。
  3. 账号密码登录模式下，遇到明确的登录失效会用内存中的账号密码自动重登一次：
     多路并发只允许一路真正登录，新 Cookie 同步到所有 lane；等待心跳、轻量写包
     前与写包后的回读可恢复；已进入写包阶段后只重登重读，绝不重发写包。
     Cookie 登录模式（内存中不保存密码）或滑块/限流/网络异常不会自动重试，
     会给出明确原因并停止。
  4. 修复并发运行时旧进度行残留叠加（_ensure_lane_row 缺少 row 引用）。
  5. 保留 v4.8.2 行为：轻量直提严格回读、写作失败不兜底、唯一 lane_done、
     并发与正确率设置生效、成功数不重复、完成/停止后不假显示进行中。

主要结构：
  · Cookie / 密码登录、课程与小节读取、平台门控检查；
  · 旧答题流程 welearn_curriculum_submit + 新轻量兜底 welearn_light_submit；
  · 日语课 pagecontrol 引擎（src/jp_engine.py）；
  · 多路并行 worker、GUI 消息队列与运行状态面板；
  · 离线回归在 tools/selftest_*.py（不依赖真实账号或网络）。
"""

import re
import sys

# ═══ 单实例锁：同机只允许一个窗口，否则两个进程同账号会互相顶掉 studyTicket ═══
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


# ═══ 版本号：全项目唯一来源 ═══
# 改版本只改这一行；界面、关于页、检查更新、打包脚本全部读它。
APP_VERSION = "4.8.3"
VERSION_TAG = "v" + APP_VERSION
APP_NAME_ZH = "Welearn 刷课工具"
APP_NAME_EN = "Welearn Tool"
import json
import time
import queue
import random
import hashlib
import base64
import threading
import secrets
from html import unescape
from urllib.parse import urlparse, parse_qs, unquote

import requests
import customtkinter as ctk
import tkinter as tk
import tkinter.ttk as ttk
from PIL import Image, ImageDraw, ImageTk
from tkinter import messagebox

# ── 渐变进度条组件 ────────────────────────────────────

def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _mix(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def _gradient_stops(colors, n):
    """把若干色标均匀插值成 n 段 RGB 列表。"""
    cols = [_hex_rgb(c) for c in colors]
    out = []
    seg = len(cols) - 1
    for i in range(n):
        t = i / max(1, n - 1) * seg
        k = min(seg - 1, int(t))
        out.append(_mix(cols[k], cols[k + 1], t - k))
    return out


class GradientBar(tk.Canvas):
    """圆角渐变进度条：轨道 + 渐变填充 + 高光 + 末端光点。"""

    TRACK = {"dark": "#1a2942", "light": "#e6edf7"}
    EDGE = {"dark": "#2a3f63", "light": "#d2dcec"}
    BG = {"dark": "#0d1626", "light": "#ffffff"}

    def __init__(self, master, width=380, height=12, radius=None,
                 colors=("#4cc9d6", "#5b8def", "#8b7cf0"), value=0.0,
                 ticks=None, animate=True, bg=None, **kw):
        self._bh = int(height)
        self._bw = int(width)
        self._br = int(radius if radius else height / 2)
        self._bcolors = colors
        self._banimate = animate
        self._btarget = max(0.0, min(1.0, float(value)))
        self._bcur = self._btarget
        self._bticks = ticks
        self._bimg = None
        self._banim_job = None
        mode = ctk.get_appearance_mode().lower()
        bgc = bg or self.BG.get(mode, "#0d1626")
        super().__init__(master, width=self._bw, height=self._bh,
                         bg=bgc, highlightthickness=0, bd=0, **kw)
        self._bbg = bgc
        self.bind("<Configure>", self._on_conf)
        self.after(30, self._render)

    # ── 对外接口，与 CTkProgressBar 保持一致 ──
    def set(self, value, animate=None):
        value = max(0.0, min(1.0, float(value)))
        self._btarget = value
        if animate is None:
            animate = self._banimate
        if not animate or abs(value - self._bcur) < 0.001:
            self._bcur = value
            self._render()
            return
        self._animate_to(value)

    def get(self):
        return self._bcur

    def set_ticks(self, n):
        """按节数在条上画刻度（n<=48 才画，太密就不画了）。"""
        self._bticks = n if (n and 1 < n <= 48) else None
        self._render()

    def set_colors(self, colors):
        """切换渐变配色（例如某一路卡住时换成琥珀色）。"""
        if colors == self._bcolors:
            return
        self._bcolors = colors
        self._render()

    def set_bg(self, color):
        self._bbg = color
        self.configure(bg=color)
        self._render()

    # ── 动画 ──
    def _animate_to(self, target):
        if self._banim_job:
            try:
                self.after_cancel(self._banim_job)
            except Exception:
                pass
        start = self._bcur
        steps = 14
        i = [0]

        def _step():
            i[0] += 1
            t = i[0] / steps
            ease = 1 - (1 - t) ** 3          # ease-out cubic
            self._bcur = start + (target - start) * ease
            self._render()
            if i[0] < steps:
                self._banim_job = self.after(16, _step)
            else:
                self._bcur = target
                self._banim_job = None
                self._render()

        self._banim_job = self.after(16, _step)

    # ── 绘制 ──
    def _on_conf(self, event):
        if event.width > 8 and abs(event.width - self._bw) > 2:
            self._bw = event.width
            self._render()

    def _render(self):
        try:
            w, h, r = max(8, self._bw), max(4, self._bh), self._br
            mode = ctk.get_appearance_mode().lower()
            base = Image.new("RGB", (w, h), _hex_rgb(self._bbg))
            canvas = base.convert("RGBA")

            # 轨道
            track = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(track).rounded_rectangle(
                (0, 0, w - 1, h - 1), radius=r,
                fill=_hex_rgb(self.TRACK.get(mode, "#16233c")) + (255,),
                outline=_hex_rgb(self.EDGE.get(mode, "#22355a")) + (255,), width=1)
            canvas = Image.alpha_composite(canvas, track)

            # 填充：青 → 靛 → 紫
            fw = int(round(w * self._bcur))
            if fw >= 2:
                fw = min(w, max(fw, h))
                stops = _gradient_stops(self._bcolors, fw)
                fill = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                mask = Image.new("L", (w, h), 0)
                ImageDraw.Draw(mask).rounded_rectangle(
                    (1, 1, fw - 1, h - 2), radius=max(1, r - 1), fill=255)
                tint = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                td = ImageDraw.Draw(tint)
                for x in range(fw):
                    td.line([(x, 1), (x, h - 2)], fill=stops[min(x, fw - 1)] + (255,))
                fill.paste(tint, (0, 0), mask)

                # 上半高光（圆柱感）
                hl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ImageDraw.Draw(hl).rounded_rectangle(
                    (1, 1, fw - 1, max(2, 1 + int((h - 2) * 0.45))),
                    radius=max(1, r - 2), fill=(255, 255, 255, 52))
                fill = Image.alpha_composite(fill, Image.composite(
                    hl, Image.new("RGBA", (w, h), (0, 0, 0, 0)), mask))
                canvas = Image.alpha_composite(canvas, fill)

                # 末端光点
                if self._bcur < 0.995 and fw > h:
                    dot = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                    dd = ImageDraw.Draw(dot)
                    rr = max(1.5, (h - 5) / 2.0)
                    cx, cy = fw - 1, h / 2.0
                    dd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr),
                               fill=(240, 252, 255, 235))
                    canvas = Image.alpha_composite(canvas, dot)

            # 节数刻度
            if self._bticks:
                tick = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                tk_d = ImageDraw.Draw(tick)
                for i in range(1, self._bticks):
                    x = 1 + int((w - 2) * i / self._bticks)
                    inside = x <= int(w * self._bcur)
                    tk_d.line([(x, 2), (x, h - 3)],
                              fill=(255, 255, 255, 96) if inside else (150, 172, 205, 70))
                canvas = Image.alpha_composite(canvas, tick)

            self._bimg = ImageTk.PhotoImage(canvas.convert("RGB"))
            self.delete("all")
            self.create_image(0, 0, anchor="nw", image=self._bimg)
        except Exception:
            pass


# ── 常量 ──────────────────────────────────────────────

def _rand_delay(base_sec, jitter_pct=0.3):
    """在 base ± jitter_pct% 范围内随机延迟（秒）"""
    lo = base_sec * (1 - jitter_pct)
    hi = base_sec * (1 + jitter_pct)
    return lo + (hi - lo) * random.random()


# 客户端提示与 UA 必须是同一套身份，否则 sec-ch-ua 与 UA 自相矛盾
# （旧版 Safari UA 配 Windows 的 sec-ch-ua，是明显的脚本指纹）
_UA_PROFILES = [
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
     '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"', '"Windows"'),
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
     '"Google Chrome";v="130", "Chromium";v="130", "Not_A Brand";v="24"', '"Windows"'),
    ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 Edg/129.0.0.0',
     '"Microsoft Edge";v="129", "Chromium";v="129", "Not_A Brand";v="24"', '"Windows"'),
]


def _random_ua():
    """随机返回一个 User-Agent"""
    return random.choice(_UA_PROFILES)[0]


# 一次运行 = 一个浏览器身份：UA 必须会话级固定。
# 逐请求换 UA 是同一 Cookie 会话里最容易被识别的异常信号。
_SESSION_PROFILE = random.choice(_UA_PROFILES)


def _reset_ua_profile(session=None):
    """换账号/重新登录时换一个浏览器身份（同一个 session 内保持不变）。"""
    global _SESSION_PROFILE
    _SESSION_PROFILE = random.choice(_UA_PROFILES)
    try:
        if session is not None:
            session.headers['User-Agent'] = _SESSION_PROFILE[0]
    except Exception:
        pass


def _build_headers(referer=None, extra=None, ajax=False):
    """构建与当前会话 UA 完全一致的请求头（含 CH 客户端提示）"""
    ua, ch_ua, ch_plat = _SESSION_PROFILE
    chrome_like = 'Firefox' not in ua
    h = {
        'User-Agent': ua,
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Accept-Encoding': 'gzip, deflate',
        'Cache-Control': 'max-age=0',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'cross-site',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1',
        'Connection': 'keep-alive',
    }
    if ajax:
        h.update({
            'Accept': 'application/json, text/javascript, */*; q=0.01',
            'X-Requested-With': 'XMLHttpRequest',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
        })
    else:
        h['Accept'] = ('text/html,application/xhtml+xml,application/xml;q=0.9,'
                       'image/avif,image/webp,image/apng,*/*;q=0.8')
    if chrome_like:
        h['sec-ch-ua'] = ch_ua
        h['sec-ch-ua-mobile'] = '?0'
        h['sec-ch-ua-platform'] = ch_plat
    if referer:
        h['Referer'] = referer
        h['Sec-Fetch-Site'] = 'same-origin'
    if extra:
        h.update(extra)
    return h


def _text(resp):
    """统一按 UTF-8 解码：welearn 多数响应没有 charset，requests 会退回 ISO-8859-1
    导致 '我的主页' / '错误' / '"clist":[]}' 这类判定全部失效。"""
    try:
        if not resp.encoding or resp.encoding.lower() in ('iso-8859-1', 'latin-1'):
            resp.encoding = 'utf-8'
        return resp.text
    except Exception:
        return ''


AJAX_SCO_URL = "https://welearn.sflep.com/Ajax/SCO.aspx"
AJAX_STUDYSTAT_URL = "https://welearn.sflep.com/ajax/StudyStat.aspx"
AJAX_AUTHCOURSE_URL = "https://welearn.sflep.com/ajax/authCourse.aspx"
COURSE_INFO_URL = "https://welearn.sflep.com/student/course_info.aspx"

# 图片资源路径（打包后从 exe 内部读取，源码运行从同目录读取）
import os as _os
_SRC_DIR = _os.path.dirname(_os.path.abspath(__file__))
if getattr(sys, 'frozen', False):
    _DONATE_QR_PATH = _os.path.join(sys._MEIPASS, 'src', 'donate_qr.jpg')
    _MASCOT_PATH = _os.path.join(sys._MEIPASS, 'src', 'mascot.png')
else:
    _DONATE_QR_PATH = _os.path.join(_SRC_DIR, 'donate_qr.jpg')
    _MASCOT_PATH = _os.path.join(_SRC_DIR, 'mascot.png')

_ANIM_FRAMES = [f"anim_{i}.png" for i in range(6)]


def _asset(name):
    """打包后从 _MEIPASS 取，开发时从 src/ 取。"""
    base = getattr(sys, '_MEIPASS', None)
    if base:
        return _os.path.join(base, 'src', name)
    return _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), name)

# 用户配置（主题/语言/免责声明跳过等）
CONFIG_PATH = _os.path.join(_os.path.expanduser("~"), ".welearn_config.json")


# ── API 函数 ──────────────────────────────────────────
def parse_cookie_string(cookie_str):
    """
    解析 Cookie 字符串为字典。
    支持两种格式:
    1. 浏览器复制格式: name1=value1; name2=value2; ...
    2. JSON 数组格式 (EditThisCookie/Chrome导出): [{"name":..., "value":...}, ...]
    """
    s = cookie_str.strip()
    cookie = {}

    # ── 格式1: JSON 数组 ──
    if s.startswith('['):
        try:
            arr = json.loads(s)
            for c in arr:
                name = c.get('name', '')
                value = c.get('value', '')
                if name:
                    cookie[name] = value
            if cookie:
                return cookie
        except (json.JSONDecodeError, TypeError):
            pass  # 不是合法 JSON，继续按旧格式解析

    # ── 格式2: name=value; name=value ──
    for item in s.split(";"):
        item = item.strip()
        if item and '=' in item:
            k, v = item.split('=', 1)
            cookie[k.strip()] = v.strip()

    if not cookie:
        raise ValueError("空Cookie或格式不识别")
    return cookie


def welearn_validate_session(session, cookie_str):
    """
    设置 Cookie 到 session 并验证是否有效。
    返回 (success: bool, courses_or_error: list | str)
    """
    cookie = parse_cookie_string(cookie_str)
    for k, v in cookie.items():
        session.cookies[k] = v

    try:
        resp = session.get(AJAX_AUTHCOURSE_URL + "?action=gmc",
                          headers=_build_headers('https://welearn.sflep.com/student/index.aspx'),
                          timeout=15)
    except requests.exceptions.RequestException as e:
        return False, f"网络连接失败: {e}"

    body = _text(resp)
    if '"clist":[]}' in body or '错误' in body:
        return False, "Cookie 无效或已过期（请重新从浏览器复制一次）"

    try:
        courses = resp.json()["clist"]
    except ValueError as e:
        return False, f"服务器返回格式异常: {e}"

    return True, courses


def welearn_password_login(session, username, password):
    """
    使用账号密码登录 — 模拟真实浏览器 SSO 流程。
    IdentityServer4 + PKCE + SPA，全程 Follow 重定向 + 加载静态资源。
    返回 (success: bool, courses_or_error: list | str)
    """
    try:
        # ═══ 第1步：从 welearn 首页开始（模拟用户打开浏览器访问） ═══
        home_headers = _build_headers()
        home_headers['Sec-Fetch-Site'] = 'none'
        session.get('https://welearn.sflep.com/', headers=home_headers, timeout=15)

        # ═══ 第2步：点击登录按钮 → prelogin → 跟随完整 SSO 重定向链 ═══
        prelogin_url = ('https://welearn.sflep.com/user/prelogin.aspx'
                        '?loginret=http%3a%2f%2fwelearn.sflep.com%2fuser%2floginredirect.aspx')
        resp = session.get(prelogin_url,
                          headers=_build_headers('https://welearn.sflep.com/'),
                          allow_redirects=True, timeout=30)

        # 从重定向历史中提取 ReturnUrl 和 Account/Login 地址
        return_url = None
        login_page_url = None
        authorize_url = None
        for h in resp.history:
            loc = h.headers.get('Location', '')
            if 'ReturnUrl=' in loc:
                parsed = parse_qs(urlparse(loc).query)
                return_url = parsed.get('ReturnUrl', [None])[0]
            if '/Account/Login' in loc:
                login_page_url = loc if loc.startswith('http') else f'https://sso.sflep.com{loc}'
            if '/connect/authorize' in loc:
                authorize_url = loc if loc.startswith('http') else f'https://sso.sflep.com{loc}'

        if not return_url or not login_page_url:
            return False, "SSO登录流程已变更，请改用Cookie登录"

        # ═══ 第3步：加载 SSO 登录页面 + 静态资源（模拟浏览器渲染） ═══
        sso_origin = 'https://sso.sflep.com'
        sso_headers = _build_headers(authorize_url or prelogin_url)
        sso_headers['Sec-Fetch-Site'] = 'cross-site'  # welearn → sso 是跨站
        session.get(login_page_url, headers=sso_headers, timeout=15)

        # 拉取 SSO 页面引用的 JS 资源（像浏览器一样加载）
        for js_path in ['/idsvr/assets/js/baseurl.js',
                        '/idsvr/assets/js/browser.min.js']:
            try:
                js_headers = _build_headers(login_page_url)
                js_headers.update({
                    'Accept': '*/*',
                    'Sec-Fetch-Dest': 'script',
                    'Sec-Fetch-Mode': 'no-cors',
                    'Sec-Fetch-Site': 'same-origin',
                })
                session.get(f'{sso_origin}{js_path}', headers=js_headers, timeout=10)
            except Exception:
                pass  # 资源加载失败不影响登录

        # ═══ 第4步：模拟用户输入延迟（真实人类不会瞬间填表） ═══
        time.sleep(_rand_delay(2.0, 0.5))  # 2秒 ± 50%

        # ═══ 第5步：提交登录表单 ═══
        data = {
            'ReturnUrl': return_url,
            'Account': username,
            'pwd': password,
            'RememberMe': 'false',
        }
        post_headers = _build_headers(login_page_url)
        post_headers.update({
            'Content-Type': 'application/x-www-form-urlencoded',
            'Origin': sso_origin,
            'Sec-Fetch-Site': 'same-origin',
        })
        resp = session.post(login_page_url, data=data,
                          headers=post_headers,
                          allow_redirects=True, timeout=30)

        # ═══ 第6步：验证登录结果 ═══
        if "我的主页" in _text(resp) or '/student/' in resp.url:
            return _verify_login(session)

        # 检查是否登录失败还留在 SSO
        if 'sso.sflep.com' in resp.url and 'Account/Login' in resp.url:
            return False, "账号或密码错误，请重试"

        # 兜底验证
        resp = session.get('https://welearn.sflep.com/student/index.aspx',
                          headers=_build_headers(sso_origin), timeout=15)
        if "我的主页" in _text(resp):
            return _verify_login(session)

        return False, "登录失败，请检查账号密码或改用Cookie登录"

    except requests.exceptions.RequestException as e:
        return False, f"网络连接失败: {e}"
    except (ValueError, KeyError) as e:
        return False, f"服务器返回格式异常: {e}"


def _verify_login(session):
    """验证登录状态并返回课程列表"""
    resp = session.get(AJAX_AUTHCOURSE_URL + "?action=gmc",
                      headers=_build_headers('https://welearn.sflep.com/student/index.aspx'),
                      timeout=15)
    body = _text(resp)
    if '"clist":[]}' in body or '错误' in body:
        return False, "登录成功，但该账号下没有课程"
    try:
        courses = resp.json()["clist"]
    except ValueError:
        return False, "课程列表解析失败，请重新登录"
    return True, courses


def welearn_get_course_info(session, cid):
    """
    从课程详情页提取 uid 和 classid。
    返回 (uid: str, classid: str)，失败抛出 ValueError。
    """
    resp = session.get(COURSE_INFO_URL + f"?cid={cid}",
                      headers=_build_headers('https://welearn.sflep.com/student/index.aspx'),
                      timeout=15)

    page = _text(resp)
    uid_match = re.search(r'"uid":\s*(\d+)', page)
    classid_match = re.search(r'"classid":"(.*?)"', page)
    if not uid_match or not classid_match:
        raise ValueError(f"无法从课程页面提取 uid/classid（可能未选课或会话已失效）。\n页面: {page[:300]}")
    return uid_match.group(1), classid_match.group(1)


def welearn_get_units(session, cid, uid):
    """
    获取课程的单元列表。
    返回 [{"unitname":..., "name":..., "visible":...}, ...]
    """
    resp = session.get(AJAX_STUDYSTAT_URL,
                       params={'action': 'courseunits', 'cid': cid, 'uid': uid},
                       headers=_build_headers('https://welearn.sflep.com/student/course_info.aspx',
                                              ajax=True),
                       timeout=20)
    try:
        return resp.json().get('info') or []
    except ValueError:
        raise ValueError(f"单元列表解析失败：{_text(resp)[:120]}")


_LAST_LESSONS_ERROR = ""   # 最近一次 scoLeaves 失败原因（排查用）


def welearn_get_lessons(session, cid, uid, unitidx, classid):
    """
    获取某单元下的小节列表（scoLeaves）。
    返回 [{"id":..., "location":..., "isvisible":..., "iscomplete":..., "learntime":...}, ...]

    ★ v4.6.2：以前只捕 ValueError，其它异常（属性缺失、JSON 结构不对、网络异常）
      会被外层 try 吞掉并当成"没读到"，于是自检拿不到列表页数据却仍报通过。
      现在所有异常都收敛成 None，并保留最后一次失败原因便于排查。
    """
    global _LAST_LESSONS_ERROR
    _clear_last_issue(session, "lessons")
    try:
        resp = session.get(AJAX_STUDYSTAT_URL,
                           params={'action': 'scoLeaves', 'cid': cid, 'uid': uid,
                                   'unitidx': unitidx, 'classid': classid},
                           headers=_build_headers(COURSE_INFO_URL + f"?cid={cid}", ajax=True),
                           timeout=20)
        body = _text(resp)
        if "异常" in body or "出错了" in body:
            _kind, _msg = _classify_response_issue(resp, body)
            _set_last_issue(session, _kind, _msg, "lessons")
            _LAST_LESSONS_ERROR = f"平台返回错误页（{_msg}）：{body[:120]}"
            return None
        data = _last_json(body)
        if not data:
            _kind, _msg = _classify_response_issue(resp, body)
            _set_last_issue(session, _kind, _msg, "lessons")
            _LAST_LESSONS_ERROR = _msg
            return None
        _perm = _json_permission_issue(data)
        if _perm:
            _set_last_issue(session, _perm[0], _perm[1], "lessons")
            _LAST_LESSONS_ERROR = _perm[1]
            return None
        info = data.get('info') if isinstance(data, dict) else None
        if not isinstance(info, list):
            _msg = f"info 不是列表：{str(data)[:120]}"
            _set_last_issue(session, "schema", _msg, "lessons")
            _LAST_LESSONS_ERROR = f"info 不是列表：{str(data)[:120]}"
            return None
        _clear_last_issue(session, "lessons")
        _LAST_LESSONS_ERROR = ""
        return info
    except Exception as e:
        _kind = "network" if isinstance(e, requests.exceptions.RequestException) else "parse"
        _msg = f"读取课时列表失败（{type(e).__name__}: {e}）"
        _set_last_issue(session, _kind, _msg, "lessons")
        _LAST_LESSONS_ERROR = f"{type(e).__name__}: {e}"
        return None



# ── 时长策略 ─────────────────────────────────────────
# ★ v4.6 更正：`timelitsec` 是**上限**，不是"必须达标的下限"。
#   官方 studycourse.html:1737 `useSeconds >= timelitsec → endcaltime=true` 是**封顶停表**；
#   真实账号 199 行快照里 132 节「已完成」的学时中位仅 134 秒、82 节不足 300 秒，全部没被清。
#   所以"学时不够"不是打回原因——打回原因是交上去的记录本身自相矛盾
#   （progress=1 + scaled=900 + interactions=[]），见 docs/ROOTCAUSE_rollback.md。
#   v4.5 曾据此把默认时长拉到 1800s，产量砍 2/3 却没解决问题，现已改回真实做题量级。
#
# 心跳节奏（v4.6 实测重定）：
#   实测（测试账号 cid=2415）每 1 秒连发 8 次心跳，服务端每次都正常回 `ret:0` 并给 1~2 秒，
#   **没有任何限流、没有 ret:1、ticket 恒为空**。也就是说"心跳失败/要等待"不是平台造成的。
#   真正的原因有两个，都在我们自己这边：
#     ① 间隔定在 48~58s（贴着平台 60s 上限），而 UI 把"32s 无心跳"就画成等待、
#        45s 画成"心跳超时"——正常节奏必然一直在告警；
#     ② 每节开头那次心跳的等待时间跟"本节剩余目标"走，单节目标 180~420s 时，
#        第一节就要干等 48~58 秒才开始算，进度条一秒不动，看着就像卡住。
#   现在：间隔回到 12~18s（平台侧完全接受，实测 1s 间隔都收），UI 阈值同步放宽，
#   并且每节开头立刻发一次心跳（间隔 0 → 服务端给 1 秒），不再有开头空窗。
HEARTBEAT_MIN = 12      # 常态心跳间隔下限（秒）
HEARTBEAT_MAX = 18      # 常态心跳间隔上限（秒）
HEARTBEAT_LONG = 26     # 长尾心跳间隔（秒），偶发一次，模拟短暂走神
HEARTBEAT_LONG_EVERY = (7, 11)
# UI 告警阈值（必须大于最长心跳间隔，否则正常节奏会一直报"等待/超时"）
UI_HB_WAIT = 30         # 超过这么久没心跳 → 显示"等待心跳"
UI_HB_SLOW = 75         # → 显示"心跳偏慢"
UI_HB_STALL = 180       # → 显示"疑似中断"
# v4.7.6：本常量仅为兼容旧调用方保留；默认不再用它截断目标时长。
# 只有调用方显式传入正数 duration_cap 时才生效；平台 timelitsec 到点停表的行为不变。
DURATION_CAP = 600


def _next_hb_gap(hb_count=0):
    """下一次心跳间隔（秒）。常态抖动 + 稀疏长尾，避免「精准 N 秒一次」的机器特征。"""
    if hb_count > 0:
        lo, hi = HEARTBEAT_LONG_EVERY
        if hb_count % random.randint(lo, hi) == 0:
            return HEARTBEAT_LONG + random.uniform(-3.0, 3.0)
    return random.uniform(HEARTBEAT_MIN, HEARTBEAT_MAX)


def _last_json(body):
    """响应可能形如 {"ret":-1}{"ret":0,"timelitsec":1800,...}（两段拼接），
    取最后一段可解析的 JSON 对象；解析失败返回 {}。"""
    body = (body or "").strip()
    idx = body.rfind('{"ret"')
    if idx < 0:
        idx = body.find("{")
    if idx < 0:
        return {}
    try:
        return json.loads(body[idx:])
    except ValueError:
        return {}


# ═══════════════════════════════════════════════════════════════════
# v4.8.3：区分「登录态失效 / 人机验证 / 平台故障」与「课件解析失败」
# ═══════════════════════════════════════════════════════════════════
# 旧版把 scoAddr 的 HTML 响应当成 JSONDecodeError，然后归入 unsupported 去走
# 轻量直提；会话已失效时轻提的写请求和回读同样拿不到 JSON，于是整批节失败。
# 现在每次请求都把失败类别记录到 session 上，上层据此决定：重登重试 / 停止，
# 绝不能把登录失效当成「这节课件做不了」。
_ISSUE_LOGIN_MSG = ("登录状态已失效（平台返回未登录/权限校验失败，"
                    "可能在其他地方登录或登录态过期）。")
_ISSUE_VERIFY_MSG = "平台要求完成人机验证（滑块/验证码），本工具不会自动绕过。"
_ISSUE_RATE_MSG = "平台请求过于频繁（HTTP 429），请稍后再试。"
_ISSUE_SERVER_MSG = "平台服务暂时异常（HTTP 5xx），请稍后再试。"
_ISSUE_EMPTY_MSG = "平台返回了空响应，没有拿到有效 JSON。"
_ISSUE_HTML_MSG = "平台返回了网页而不是 JSON（可能是登录页、验证页或错误页）。"
_ISSUE_NONJSON_MSG = "平台返回了无法解析的响应（不是有效 JSON）。"
# 这些类别说明请求没拿到可用的业务响应，上层应停止/重登；
# ret（平台明确拒绝业务参数）、cmi_empty/cmi_data（写入后数据尚未就绪）不算传输中断。
_TRANSPORT_ISSUE_KINDS = frozenset({
    "login", "verify", "rate_limit", "server", "http",
    "empty", "html", "non_json", "network", "parse",
})


def _issue_box(session):
    """session 上的诊断记录（按来源分开，避免一次成功回读清掉另一路的错误）。"""
    try:
        box = getattr(session, "_welearn_issues", None)
        if not isinstance(box, dict):
            box = {}
            setattr(session, "_welearn_issues", box)
        return box
    except Exception:
        return {}


def _set_last_issue(session, kind, message, source=""):
    box = _issue_box(session)
    if box is None:
        return
    try:
        box[str(source or "general")] = {
            "kind": str(kind or "unknown"),
            "message": str(message or ""),
            "source": str(source or "general"),
            "at": time.time(),
        }
    except Exception:
        pass


def _clear_last_issue(session, source=None):
    box = _issue_box(session)
    if not box:
        return
    try:
        if source is None:
            box.clear()
        else:
            box.pop(str(source), None)
    except Exception:
        pass


def _get_last_issue(session, source=None):
    """取最近一条诊断；指定 source 时取该来源的一条（没有则 None）。"""
    box = _issue_box(session)
    if not box:
        return None
    try:
        if source is not None:
            item = box.get(str(source))
            return dict(item) if isinstance(item, dict) else None
        items = [v for v in box.values() if isinstance(v, dict)]
        if not items:
            return None
        return dict(max(items, key=lambda x: x.get("at") or 0))
    except Exception:
        return None


def _json_permission_issue(js):
    """平台用合法 JSON 表达的「未登录 / 权限失效」。返回 (kind, message) 或 None。"""
    if not isinstance(js, dict):
        return None
    ret = js.get("ret")
    mess = str(js.get("mess") or js.get("msg") or js.get("message") or "")
    login_words = ("未获得进行此项操作的权限", "未登录", "登录已过期", "登录已失效",
                   "请重新登录", "会话已过期", "会话失效", "请先登录")
    if str(ret) == "1002" or any(w in mess for w in login_words):
        msg = _ISSUE_LOGIN_MSG + (f"平台提示：{mess}" if mess else "")
        return "login", msg
    return None


def _classify_response_issue(resp, body=""):
    """把非 JSON / 非预期响应分类。返回 (kind, 用户可读中文说明)。"""
    try:
        body = body if body is not None else _text(resp)
    except Exception:
        body = str(body or "")
    raw = str(body or "")
    low = raw.lower()
    status = getattr(resp, "status_code", None)
    url = str(getattr(resp, "url", "") or "")
    url_low = url.lower()
    try:
        headers = getattr(resp, "headers", {}) or {}
        ctype = str(headers.get("Content-Type", headers.get("content-type", "")) or "").lower()
    except Exception:
        ctype = ""
    # 1) 登录态失效：prelogin 跳转脚本、SSO 登录页、错误重定向页、401
    if ("prelogin.aspx" in low or "prelogin.aspx".replace(".", "%2e") in low
            or "loginret=" in low or "account/login" in low or "aspxerrorpath=" in low
            or "filenotfound.aspx" in low or "filenotfound.aspx" in url_low
            or "sso.sflep.com" in url_low or status == 401):
        return "login", _ISSUE_LOGIN_MSG
    # 2) 人机验证 / 拒绝访问
    if ("captcha" in low or "滑块" in raw or "人机验证" in raw
            or "验证码" in raw or "checknocaptcha" in low):
        return "verify", _ISSUE_VERIFY_MSG
    if status == 429:
        return "rate_limit", _ISSUE_RATE_MSG
    if status == 403:
        return "verify", "平台拒绝访问（HTTP 403），可能需要人机验证或账号被限制。"
    if isinstance(status, int) and status >= 500:
        return "server", _ISSUE_SERVER_MSG
    if isinstance(status, int) and status >= 400:
        return "http", f"平台返回 HTTP {status}，请求未成功。"
    # 3) 空响应 / HTML / 非 JSON
    if not raw.strip():
        return "empty", _ISSUE_EMPTY_MSG
    if "text/html" in ctype or raw.lstrip().startswith("<"):
        return "html", _ISSUE_HTML_MSG
    return "non_json", _ISSUE_NONJSON_MSG


def _as_bool(v):
    """服务端布尔值可能是 true / "true" / 1 / "1" / "false" 字符串。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v == 1
    return str(v).strip().lower() in ("true", "1", "yes")


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))

def _cap_rate_text(raw):
    """把正确率输入框的文本规范成 0~100 的整数字符串。

    返回 (规范化文本, 是否因超限被截断)。平台照单全收分数，
    历史上有人把随机上限填成 900，结果被记成 900%。
    """
    txt = str(raw or "").strip()
    if not txt:
        return "", False
    digits = "".join(ch for ch in txt if ch.isdigit())
    val = int(digits[:3]) if digits else 0
    capped = val > 100
    if capped:
        val = 100
    return str(val), capped


def _parse_hms(txt):
    """'00:08:37' -> 517；无法解析返回 None"""
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})\s*$", str(txt or ""))
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def _lesson_done(c):
    """平台 iscomplete 是中文：'已完成' 才算完成，'未完成' 不算。"""
    txt = str((c or {}).get("iscomplete", "") or "")
    return ("已" in txt) and ("未" not in txt)


def _lesson_visible(c):
    return str((c or {}).get("isvisible", "true")).lower() != "false"


def _fmt_sec_short(sec):
    """秒 -> 'mm:ss' 或 'h:mm:ss'，给表格里的已学时长用。"""
    sec = max(0, int(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ── 时段窗口（v4.6）─────────────────────────────────
# 依据：客户两次被判定学习异常都发生在 02:58 / 02:19；多所学校成文规定把
# 「突击学习」「深夜集中完成」列为不良学习记录（见 docs/ROOTCAUSE_rollback.md §4）。
# 夜里连轴跑是最容易被按天聚合的复核挑出来的形态。
# v4.7.6：这里只做提示，不再在入口拦截任务。
DAY_START_HOUR = 8      # 08:00
DAY_END_HOUR = 23       # 23:00


def in_active_window(ts=None):
    """当前是否落在 08:00–23:00。返回 (ok, 说明)。"""
    t = ts or time.localtime()
    h = t.tm_hour
    if DAY_START_HOUR <= h < DAY_END_HOUR:
        return True, ""
    return False, (f"现在是 {h:02d}:{t.tm_min:02d}，不在建议学习时段"
                   f"（{DAY_START_HOUR:02d}:00–{DAY_END_HOUR:02d}:00）。")


def _quota_advice_text(used, cap, planned):
    """单日节数仅作建议，返回 (日志级别, 提醒文案)。

    v4.7.6：不再返回“剩余额度”用于拦截或切片；调用方只把文案显示给用户。
    没有任何提醒（cap<=0）时返回 ("log", "")。
    """
    try:
        used = max(0, int(used or 0))
        planned = max(0, int(planned or 0))
        cap = int(cap or 0)
    except (TypeError, ValueError):
        return "log", ""
    if cap <= 0:
        return "log", ""
    projected = used + planned
    if used >= cap:
        return ("log_warning",
                f"📒 今日已跑 {used} 节，达到建议单日 {cap} 节；"
                f"这仅是提醒，本次仍按你的选择继续。")
    if projected > cap:
        return ("log_warning",
                f"📒 按建议单日 {cap} 节估算：今日已跑 {used} 节，本次 {planned} 节"
                f"将超过建议（共 {projected} 节）；仅提醒，不会截断或拦截。")
    return ("log",
            f"📒 今日已跑 {used} 节 / 建议单日 {cap} 节，本次计划 {planned} 节；"
            f"单日节数仅作提醒，不拦截。")


def fetch_course_lessons(session, cid, uid, classid, units):
    """拉取整门课所有单元的小节（平台 scoLeaves 本来就是小节粒度）。

    返回 (lessons, failed_units)。每个 lesson 是扁平 dict，带原始响应 raw，
    下游刷课逻辑直接复用 raw（要 id / location）。
    """
    out = []
    failed = []
    for i, u in enumerate(units or []):
        row = welearn_get_lessons(session, cid, uid, i, classid)
        if row is None:
            failed.append(i)
            continue
        unit_label = " ".join(str((u or {}).get(k, "") or "").strip()
                              for k in ("unitname", "name")).strip() or f"单元 {i + 1}"
        for c in row:
            lt = _parse_hms(c.get("learntime"))
            out.append({
                "unit_idx": i,
                "unit": unit_label,
                "scoid": str(c.get("id", "") or ""),
                "name": str(c.get("name", "") or "").strip() or "（未命名）",
                "location": str(c.get("location", "") or ""),
                "done": _lesson_done(c),
                "visible": _lesson_visible(c),
                "learntime": lt if lt is not None else 0,
                "completetime": str(c.get("completetime", "") or ""),
                "raw": c,
            })
    return out, failed


def welearn_sco_requirements(session, cid, uid, classid, scoid, referer=None):
    """startsco160928 的响应会给出该课时的要求时长、已累计时长与是否计分。
    返回 {"ok","timelitsec","use_seconds","review","isscored","error"}
    """
    referer = referer or (f"https://welearn.sflep.com/Student/StudyCourse.aspx"
                          f"?cid={cid}&classid={classid}&sco={scoid}")
    out = {"ok": False, "timelitsec": 0, "use_seconds": 0, "review": False,
           "isscored": True, "error": ""}
    _clear_last_issue(session, "startsco")
    try:
        resp = session.post(AJAX_SCO_URL,
                            data={"action": "startsco160928", "cid": cid, "scoid": scoid,
                                  "uid": uid, "classid": classid, "tid": -1,
                                  "nocache": random.random()},
                            headers=_build_headers(referer), timeout=20)
        body = _text(resp)
        js = _last_json(body)
        if not js:
            _kind, _msg = _classify_response_issue(resp, body)
            _set_last_issue(session, _kind, _msg, "startsco")
            out["error"] = _msg
            out["issue_kind"] = _kind
            return out
        _perm = _json_permission_issue(js)
        if _perm:
            _set_last_issue(session, _perm[0], _perm[1], "startsco")
            out["error"] = _perm[1]
            out["issue_kind"] = _perm[0]
            return out
        out["ok"] = js.get("ret") == 0
        out["timelitsec"] = int(js.get("timelitsec") or 0)
        out["use_seconds"] = int(js.get("useSeconds") or 0)
        out["review"] = (js.get("enableview") == "true")
        # configs.isscored 决定该 SCO 是否计分（官方 isScoredSco = configs.isscored=="true"）
        cfg = js.get("configs") or {}
        if isinstance(cfg, dict) and "isscored" in cfg:
            out["isscored"] = _as_bool(cfg.get("isscored"))
        if not out["ok"]:
            _ret = js.get("ret")
            _mess = str(js.get("mess") or js.get("msg") or "")
            out["error"] = f"ret={_ret}" + (f"，{_mess}" if _mess else "")
            _set_last_issue(session, "ret", f"startsco160928 返回 ret={_ret}"
                            + (f"（{_mess}）" if _mess else ""), "startsco")
        else:
            _clear_last_issue(session, "startsco")
    except Exception as e:
        _set_last_issue(session, "network",
                        f"startsco160928 请求失败（{type(e).__name__}: {e}）", "startsco")
        out["error"] = str(e)
        out["issue_kind"] = "network"
    return out


def welearn_verify_learntime(session, cid, uid, classid, unitidx, scoid):
    """提交后回读服务端真值：返回该课时累计学习秒数（失败返回 None）。

    以 startsco160928 的 useSeconds 为准——课时列表里的 learntime 有明显延迟，
    实测刚提交完仍是旧值，用它判断会误报。
    """
    try:
        req = welearn_sco_requirements(session, cid, uid, classid, scoid)
        if req.get("ok"):
            return req["use_seconds"]
    except Exception:
        pass
    try:
        lessons = welearn_get_lessons(session, cid, uid, unitidx, classid) or []
        for c in lessons:
            if str(c.get("id")) == str(scoid):
                return _parse_hms(c.get("learntime"))
    except Exception:
        pass
    return None


def welearn_curriculum_submit(session, cid, uid, classid, scoid, crate, learntime=0,
                              stop_check=None, unitidx=0, adaptive=True,
                              duration_cap=0, lesson_cap=0, progress_cb=None,
                              writing_essay=None):
    """
    刷课模式：完成一个小节。
    流程：解析题目 → startsco160928（读 timelitsec/useSeconds）→ 边等边心跳 → setscoinfo
          → savescoinfo160928 → 回读 learntime 校验

    learntime: 用户设定的课时时长下限（秒）；adaptive=True 时按 timelitsec 缺口自动补齐。
    返回 dict：
      {"way1":bool,"way2":bool,"questions":int,"target":int,"timelitsec":int,
       "verified":int|None,"stopped":bool,"note":str}
    """
    referer = (f"https://welearn.sflep.com/Student/StudyCourse.aspx"
               f"?cid={cid}&classid={classid}&sco={scoid}")
    result = {"way1": False, "way2": False, "questions": 0, "target": int(learntime or 0),
              "timelitsec": 0, "verified": None, "stopped": False, "note": "",
              "reached": False, "elapsed": 0, "learned_total": 0, "capped": False,
              "base": 0, "lesson_cap_advisory": False, "platform_capped": False,
              "platform_cap": 0, "transport_error": False,
              "transport_kind": "", "transport_detail": ""}

    # ── 0. 解析课件题目 ──
    # ★ v4.6.5：解析失败**不能再静默继续**。
    #   以前 catch 掉异常后 questions=[]，照样往下走，最后 interactions 为空却
    #   提交 completed —— 平台侧就记成 crate=0（"全错/没作答"）。
    #   日语课（大学日语 4，cid=2722）就是这么刷出 14 个 0 分的。
    questions = []
    sco_info = {'elements': [], 'item_isscored': None, 'has_checking': False}
    parse_err = ""
    try:
        template_url, _err = welearn_get_sco_addr(session, cid, scoid)
        if not template_url:
            parse_err = f"拿不到课件地址（{_err or '未知'}）"
            _issue = _get_last_issue(session, "scoAddr") or {}
            if _issue and _issue.get("kind") not in ("", "ret", None):
                # v4.8.3：scoAddr 拿到 HTML/空响应/权限异常是传输层失败，
                # 不是「这节课件类型不支持」，不能据此走轻量直提。
                result["transport_error"] = True
                result["transport_kind"] = _issue.get("kind") or "network"
                result["transport_detail"] = (_issue.get("message") or parse_err)
        else:
            # v4.7.2：用带原因的版本，能区分「平台资源 404」与「网络问题」
            html, fetch_err = _fetch_sco_template_detail(session, template_url)
            if not html:
                parse_err = fetch_err or "课件页面抓取失败"
                if "不存在" in parse_err or "404" in parse_err:
                    # 平台侧资源缺失：这节我们根本拿不到题目，记录下来
                    result["courseware_missing"] = True
                else:
                    # 网络异常 / 401/403 / 5xx / 空页面：属于传输或会话问题
                    result["transport_error"] = True
                    if "网络异常" in parse_err:
                        result["transport_kind"] = "network"
                    elif "401" in parse_err or "403" in parse_err:
                        result["transport_kind"] = "login" if "401" in parse_err else "verify"
                    elif not fetch_err:
                        result["transport_kind"] = "empty"
                    elif "HTTP 5" in parse_err:
                        result["transport_kind"] = "server"
                    else:
                        result["transport_kind"] = "http"
                    result["transport_detail"] = parse_err
            else:
                sco_info = parse_sco(html)
                questions = sco_info['elements']
                # ★ v4.6.5：区分「真没题」和「不是这套框架」
                #   et-* 框架的课件一定有 <et-item>（哪怕只是纯阅读）。
                sco_info['is_et_framework'] = ('<et-item' in html)

                # ★ v4.7.4：解析后立刻按题型分流，不再等拿到 req 之后才拦。
                #   旧版这里要么把 element 全塞进 questions（无答案后面补 ' '），
                #   要么只筛出有答案的客观题却让整节继续提交，两种情况都会 0 分。
                if sco_info['is_et_framework'] or sco_info.get('has_checking'):
                    _prep = classify_submission_elements(sco_info['elements'])
                    questions = _prep['questions']
                    sco_info['elements'] = questions
                    result['manual_elements'] = _prep['manual']
                    result['missing_answer_elements'] = _prep['missing_answer']
                    result['passive_elements'] = _prep['skipped']
                    if _prep['manual']:
                        result['manual_required'] = True
                        result['manual_types'] = _prep['manual_labels'] or sorted(set(_prep['manual']))
                        parse_err = ("本节含需人工完成的题型："
                                     + "、".join(result['manual_types'])
                                     + "（无自动可提交答案）")
                    elif _prep['missing_answer']:
                        result['missing_answer'] = True
                        parse_err = ("客观题缺少可提交答案："
                                     + "、".join(sorted(set(_prep['missing_answer']))))
                    # 无作答元素的 et 页（纯阅读/纯媒体/自检）保持 no_interaction 语义：
                    # et-* 框架存在本身就说明页面可识别，不生成任何占位 interaction。
                else:
                    # pagecontrol 课件（app 包 / 英语综合教程 / 日语课）：
                    # 复用 jp_engine.parse_questions，并单独识别 writing 控件。
                    # ★ v4.7.5：纯 writing 单控件走「submitessay → 官方 AI 批阅 →
                    #   writing_marking/交互记录 → 回读」，不再一律当人工题拒绝。
                    #   混合题型（写作+客观/录音等）仍整节拒绝，避免只交部分答案。
                    try:
                        import jp_engine as _JP
                        _qs = _JP.parse_questions(html)
                        sco_info['is_pagecontrol'] = True
                        result["pagecontrol"] = True
                        _norm = (_normalize_pagecontrol_questions(_qs) if _qs else
                                 {'questions': [], 'manual': [], 'missing_answer': [],
                                  'skipped': [], 'manual_labels': []})
                        _wctrls = parse_pagecontrol_writing(html)
                        if _wctrls:
                            _other_manual = [t for t in _norm['manual']
                                             if str(t) != 'writing']
                            if (len(_wctrls) == 1 and not _other_manual
                                    and not _norm['questions']
                                    and not _norm['missing_answer']):
                                # 纯写作单控件：交给下面的写作 AI 批阅链路
                                sco_info['writing_controls'] = _wctrls
                                sco_info['elements'] = []
                                questions = []
                                result['writing_controls'] = 1
                                result['writing_control'] = {
                                    'id': _wctrls[0].get('id'),
                                    'agent': _wctrls[0].get('agent'),
                                    'marking_count': _wctrls[0].get('marking_count'),
                                    'question_len': len(_wctrls[0].get('question') or ''),
                                }
                            else:
                                questions = []
                                result['unsupported_sco'] = True
                                if len(_wctrls) > 1:
                                    parse_err = ("本节含多个写作控件（%d 个），当前仅支持"
                                                 "单写作控件（未写入）" % len(_wctrls))
                                else:
                                    parse_err = ("本节同时含写作与其他题型，"
                                                 "暂不支持自动混合提交（未写入）")
                        elif _qs:
                            questions = _norm['questions']
                            sco_info['elements'] = questions
                            result['manual_elements'] = _norm['manual']
                            result['missing_answer_elements'] = _norm['missing_answer']
                            if _norm['manual']:
                                result['manual_required'] = True
                                result['manual_types'] = _norm['manual_labels'] or sorted(set(_norm['manual']))
                                parse_err = ("本节含需人工完成的题型："
                                             + "、".join(result['manual_types'])
                                             + "（无自动可提交答案）")
                            elif _norm['missing_answer']:
                                result['missing_answer'] = True
                                parse_err = ("客观题缺少可提交答案："
                                             + "、".join(sorted(set(_norm['missing_answer']))))
                            elif not questions:
                                parse_err = ("这节用的是 pagecontrol 课件，"
                                             "但页面上没有可解析的答案（可能是录音类）")
                                result["unsupported_sco"] = True
                        else:
                            parse_err = ("这节用的是 pagecontrol 课件，"
                                         "但页面上没有可解析的答案（可能是录音类）")
                            result["unsupported_sco"] = True
                    except Exception:
                        questions = []
                        parse_err = "pagecontrol 课件解析异常"
                        result["unsupported_sco"] = True
    except Exception as e:
        parse_err = f"解析异常：{type(e).__name__}: {e}"
    result["sco_info"] = sco_info
    result["questions"] = len(questions)
    result["parse_err"] = parse_err

    # v4.8.3：传输/会话失败必须在「题型分流 → 轻量直提」之前截断。
    # 旧版把 JSONDecodeError 归成 unsupported，会话失效后每节都被送去轻提，
    # 轻提的回读又全是 HTML，最终刷出一整屏「回读未确认（列表未读到；cmi未读到）」。
    if result.get("transport_error"):
        _td = result.get("transport_detail") or parse_err or "请求未拿到有效响应"
        result["note"] = "transport_error"
        result["way1"] = result["way2"] = False
        result["selfcheck"] = None
        result["selfcheck_detail"] = f"未提交：{_td}"
        result["parse_err"] = _td
        return result

    # ── 0b. 提交闸门：在发任何 SCO 写请求之前拦截 ──
    #   旧版把这段判断放到读时长之后、setscoinfo 之前；期间已经发过
    #   startsco / setscoinfo / 心跳，平台可能已经落了 0 分或异常记录。
    #   现在：需人工（录音/写作）→ note=manual；缺答案/解析失败/缺资源 → note=unsupported；
    #   两者都直接返回，全程零写请求。
    _block_note = ""
    if result.get("manual_required"):
        _block_note = "manual"
    elif result.get("missing_answer"):
        _block_note = "unsupported"
    elif result.get("unsupported_sco") or parse_err:
        _block_note = "unsupported"
    elif (not questions and not sco_info.get('has_checking')
          and not result.get("passive_elements")
          and not sco_info.get('is_et_framework')
          and not sco_info.get('writing_controls')):
        _block_note = "unsupported"
        result["parse_err"] = "这节没有可识别的内容元素，拒绝自动提交"
        parse_err = result["parse_err"]
    if _block_note:
        result["unsupported_sco"] = True
        result["way1"] = result["way2"] = False
        result["selfcheck"] = False
        _reason = result.get("parse_err") or "这节无法自动完成"
        if _block_note == "manual":
            result["selfcheck_detail"] = (
                f"未提交：{_reason}。这类题需要人工在网页完成；"
                f"自动提交只会生成 0 分占位记录")
        else:
            result["selfcheck_detail"] = (
                f"未提交：{_reason}。"
                f"解析失败/缺少答案的节硬刷只会得到 crate=0（反而更显眼）")
        result["note"] = _block_note
        return result

    try:
        crate_int = _clamp(int(str(crate).strip()), 0, 100)
    except (TypeError, ValueError):
        crate_int = 88

    # interactions 统一在第 3 步按最终 crate 生成（这里只先解析，不重复生成）
    interactions_json, interactions_info = [], ""

    # ── 1. 读取平台要求时长 ──
    # ★ v4.6.1 重要修正：`timelitsec` 是**封顶**，不是"要补满的目标"。
    #   旧逻辑 `if deficit > target: target = deficit` 是 v3.6「学时必须补满」时代的遗留，
    #   v4.6 已证明学时不影响完成、也不是打回原因，但这段一直没删，后果是：
    #   用户预设 180s，因为 deficit(1800-602=1198) 恒大于预设，target 每次都被抬到
    #   单节上限 420s —— **用户设的时长从来没有生效过**，每节都白跑 7 分钟。
    #   这就是"明明设了 3 分钟却要等很久"的真正原因。
    #   现在：用户设定的时长就是目标，`timelitsec` 只用来封顶（到点停表）。
    req = welearn_sco_requirements(session, cid, uid, classid, scoid, referer)
    if not req.get("ok"):
        # v4.8.3：startsco 都没成功就绝不能继续计时/提交。
        _issue = _get_last_issue(session, "startsco") or {}
        _td = f"startsco160928 未成功（{req.get('error') or '平台未返回 ret=0'}）"
        if _issue.get("message") and _issue.get("message") not in _td:
            _td += f"；{_issue.get('message')}"
        result["transport_error"] = True
        result["transport_kind"] = (_issue.get("kind") if _issue.get("kind") not in ("ret", None)
                                    else (req.get("issue_kind") or "ret"))
        result["transport_detail"] = _td
        result["note"] = "transport_error"
        result["selfcheck"] = None
        result["selfcheck_detail"] = f"未提交：{_td}"
        result["parse_err"] = _td
        return result
    result["timelitsec"] = req["timelitsec"]
    result["isscored"] = bool(req.get("isscored", True))
    result["use_seconds"] = req["use_seconds"]
    target = max(int(learntime or 0), 0)
    # 自适应只在用户**没设**时长时兜底：给一个合理默认，而不是把 deficit 全部补满
    if adaptive and target <= 0 and req["timelitsec"] > 0:
        target = max(60, min(req["timelitsec"], 300))
    # v4.7.6：单节提醒线只做提醒，不再截断目标时长；0 表示不提醒。
    try:
        _lesson_cap_int = int(lesson_cap or 0)
    except (TypeError, ValueError):
        _lesson_cap_int = 0
    if _lesson_cap_int > 0 and target > _lesson_cap_int:
        result["lesson_cap_advisory"] = True
        result["suggested_lesson_cap"] = _lesson_cap_int
    # timelitsec 封顶：这段计时到点就停，多等也不会再计
    platform_clipped = False
    if req["timelitsec"] > 0:
        remaining_to_cap = max(0, req["timelitsec"] - req["use_seconds"])
        if target > remaining_to_cap:
            target = remaining_to_cap
            platform_clipped = True
    _capped_out = (req["timelitsec"] > 0 and req["use_seconds"] >= req["timelitsec"])
    # ★ v4.6.4：重刷一个"学时已满"的节时，上面会把 target 压成 0 →
    #   循环直接跳过、一次心跳都不发就提交，服务端极易判「学习数据不正确」。
    #   这里给一个保底等待：确保 startsco→setscoinfo 之间至少有一小段真实墙钟。
    #   实测 35 秒可通过（v3.3 记录），这里取 40 秒留余量。
    MIN_DWELL_WHEN_CAPPED = 40
    if _capped_out and target < MIN_DWELL_WHEN_CAPPED:
        target = MIN_DWELL_WHEN_CAPPED
        result["dwell_floor"] = True
    # v4.7.6：duration_cap 默认 0 = 不设工具侧截断；只有调用方显式传正数才生效。
    try:
        _duration_cap_int = int(duration_cap or 0)
    except (TypeError, ValueError):
        _duration_cap_int = 0
    if _duration_cap_int > 0 and target > _duration_cap_int:
        target = _duration_cap_int
        result["capped"] = True
    # 平台封顶与工具截断分开标记，方便日志/测试区分责任来源。
    result["platform_capped"] = bool(req["timelitsec"] > 0 and
                                     (_capped_out or platform_clipped))
    result["platform_cap"] = int(req["timelitsec"] or 0)
    result["target"] = target

    # ── 2. 等时长 + 心跳 ──
    # v4.6：开头先发一次心跳（间隔≈0，实测服务端照样给 1 秒）。
    # 旧版第一次心跳要等 48~58 秒才发，进度条那段完全不涨，看起来就像"卡住了/在等待"。
    base_total = req["use_seconds"]
    timer_target = req["timelitsec"] or 0
    elapsed = 0.0
    hb_count = 0
    hb_fail_streak = [0]      # 连续心跳失败计数（v4.6：失败不再静默）
    reached = timer_target > 0 and base_total >= timer_target
    # v4.6.4：学满的节重刷时，不让 reached 提前把循环掐掉——要留出保底真实停留，
    # 否则 startsco→setscoinfo 之间墙钟≈0，会被判「学习数据不正确」。
    if _capped_out and target > 0:
        reached = False
    if not reached:
        welearn_time_heartbeat(session, cid, uid, scoid, "0", str(base_total),
                               timelitsec=timer_target, endcaltime="false")
        hb_count += 1
        if progress_cb:
            try:
                progress_cb({"elapsed": 0, "target": int(target),
                             "timelitsec": timer_target, "base": base_total,
                             "reached": False})
            except Exception:
                pass
    next_hb = elapsed + _next_hb_gap(hb_count)

    while elapsed < target and not reached:
        if stop_check and stop_check():
            result["stopped"] = True
            result["note"] = "用户停止"
            break
        step = min(1.0, target - elapsed)
        time.sleep(step * random.uniform(0.92, 1.08))
        elapsed += step
        if timer_target and base_total + elapsed >= timer_target:
            # v4.6.4：已学满的节重刷时，不要把 reached 置真——
            # 否则会立刻跳出循环，保底停留形同虚设。
            if not _capped_out:
                reached = True
        if elapsed >= next_hb or reached:
            hb_ok = welearn_time_heartbeat(session, cid, uid, scoid,
                                           str(int(elapsed)), str(base_total + int(elapsed)),
                                           timelitsec=timer_target,
                                           endcaltime="true" if reached else "false")
            hb_count += 1
            if hb_ok:
                hb_fail_streak[0] = 0
            else:
                # v4.6：心跳失败不再静默。连续失败说明会话真的掉了（票据被顶/登录失效），
                # 这时继续空等只是白耗时间，应当立刻停下并告诉用户重新登录。
                hb_fail_streak[0] += 1
                if hb_fail_streak[0] >= 3:
                    result["note"] = (f"连续 {hb_fail_streak[0]} 次心跳无响应"
                                      f"（会话可能已被顶掉或过期），已停止本小节的等待")
                    result["hb_failed"] = True
                    break
            next_hb = elapsed + _next_hb_gap(hb_count)
            if progress_cb:
                try:
                    progress_cb({"elapsed": int(elapsed), "target": int(target),
                                 "timelitsec": timer_target, "base": base_total,
                                 "reached": reached})
                except Exception:
                    pass

    if stop_check and stop_check():
        result["stopped"] = True
        result["note"] = "用户停止"

    # 结束时补一次心跳，把最后一段时长落库（停止时也要落库，已学的时间不能白等）
    final_reached = bool(timer_target) and (base_total + elapsed) >= timer_target * 0.99
    welearn_time_heartbeat(session, cid, uid, scoid,
                           str(int(elapsed)), str(base_total + int(elapsed)),
                           timelitsec=timer_target,
                           endcaltime="true" if final_reached else "false")

    # ── 3. 提交 SCORM 数据 ──
    # ★ v4.6 重写：完成状态/进度/正确率**全部由 interactions 派生**，
    #   不再写死 progress="1.00" + completed + scaled=crate。
    #   官方公式见 sco_main.js（progressMeasure = 完成数/总数，scaled = 得分/权重和*100），
    #   旧写法会交出「progress=1 + scaled=900 + interactions=[]」这种算不出来的账，
    #   平台侧任何一次重算都会判为异常 → 这正是"隔天打回"的根因。
    learned_total = base_total + int(elapsed)
    # 学时是否接近平台要求（仅用于心跳 endcaltime 与日志，不决定完成状态）
    if timer_target:
        reached_final = learned_total >= timer_target * 0.95
    else:
        reached_final = target == 0 or elapsed >= target * 0.95
    result["reached"] = reached_final
    result["base"] = base_total
    result["elapsed"] = int(elapsed)
    result["learned_total"] = learned_total

    # ── 2b. 纯写作题：真实提交 → 等官方 AI 批阅 → 拿真实分数 ──
    #   这是本节唯一的作答记录来源；任何一步失败都直接返回、绝不落库 0 分占位。
    _writing_fields = None
    if sco_info.get('writing_controls'):
        if result.get("stopped"):
            result["note"] = "用户停止"
            result["way1"] = result["way2"] = False
            return result
        try:
            _wctrl = sco_info['writing_controls'][0]
            _essay = (writing_essay if isinstance(writing_essay, str)
                      and writing_essay.strip() else
                      generate_writing_essay(_wctrl.get('question') or '', _wctrl))
            _wsub = welearn_writing_submit_essay(
                session, cid, scoid, _wctrl, _essay, index=0, referer=referer)
            if not _wsub.get("ok"):
                result["writing_failed"] = True
                result["writing_error"] = _wsub.get("error") or "submitessay 失败"
                result["note"] = "writing_failed"
                result["way1"] = result["way2"] = False
                return result
            _wres = welearn_writing_wait_result(
                session, _wsub["emp_eid"], _wsub["agent"], referer=referer,
                timeout=120, stop_check=stop_check)
            result["writing_emp_eid"] = _wsub["emp_eid"]
            if not _wres.get("ok"):
                result["writing_failed"] = True
                result["writing_error"] = _wres.get("error") or "AI 批阅失败"
                result["note"] = "writing_failed"
                result["way1"] = result["way2"] = False
                return result
            _wscore = int(_wres["score"])
            _writing_fields = build_writing_submission_fields(
                _wctrl, _essay, _wsub["emp_eid"], _wscore,
                _wres.get("remark") or "", scoid)
            result["writing"] = {
                "ok": True, "score": _wscore,
                "score_float": _wres.get("score_float"),
                "emp_eid": _wsub["emp_eid"], "agent": _wsub["agent"],
                "control_id": _wctrl.get("id"),
                "wait": _wres.get("elapsed"),
            }
            result["writing_score"] = _wscore
        except Exception as e:
            result["writing_failed"] = True
            result["writing_error"] = "%s: %s" % (type(e).__name__, e)
            result["note"] = "writing_failed"
            result["way1"] = result["way2"] = False
            return result

    # ── 按官方 type 名分派（判定依据见下方 v4.6.3 更正）──
    #   有可计分元素 → "objective"（progress 与 scaled 由元素统计派生）
    #   没有任何作答元素 → "no_interaction"（纯阅读/视频）
    #   有元素但一个都不计分 → "subjective"（如录音、跟读）
    # 官方对这三类的完成语义不同：
    #   · no_interaction：**平台自己**在 3 秒后调 C(!0)，强制 progress=1 + completed
    #     （`"no_interaction"!==R.type||...||(j=setTimeout(function(){C(!0),n.commit()},3e3))`）
    #     所以这类课时报 completed 是平台的原生行为，不是我们编的。
    #   · et-checking 存在时 100ms 后同样 C(!0)。
    # ── 按官方 type 分派 ──
    # ★ v4.6.3 更正：以前用 `<et-item isscored>` 判 objective，但**真实课件里根本没有这个属性**
    #   （实测 cid=2415 全 139 节，et-item 开标签一律是裸 <et-item>）。
    #   官方 `b = isDefined(e.attr("isscored"))` 取到的是 false，于是真人在网页里做这些题时
    #   也全部走 "subjective" 分支 —— 而 subjective 分支里 `scaled` **从不写入**。
    #   证据：平台上真人早就完成的 40 节 crate 列是空的，另 32 节是 100（多为 Goal Checking）。
    #   所以：
    #     · 元素自身有 key/g → 元素 isScored=true（et-blank 的 `y.isScored = p.hasKey && !notscored`）
    #     · 整节是否计分，看**元素层面**有没有可计分的，而不是看 et-item 属性
    #     · 有可计分元素就按 objective 派生 scaled；没有就保持 0（不虚报）
    sco_info = result.get("sco_info") or {}
    has_elements = len(questions) > 0
    item_isscored = sco_info.get("item_isscored")
    has_checking = bool(sco_info.get("has_checking"))

    # ★ v4.6.5：这一节是「该计分、但我们一道题都没解析出来」→ 绝不能提交。
    #   以前这种情况会走 no_interaction 分支报 completed，平台侧记成 crate=0。
    #   日语课 14 个 0 分就是这么来的。现在直接判失败，让用户知道这节刷不了。
    if (not has_elements) and (not has_checking) and result.get("isscored") is not False \
            and result.get("parse_err"):
        result["unsupported_sco"] = True
        result["way1"] = result["way2"] = False
        result["selfcheck"] = False
        result["selfcheck_detail"] = (
            f"未提交：{result['parse_err']}。"
            f"这节需要人工在网页上完成，硬刷只会得到 crate=0（反而更显眼）")
        result["note"] = "unsupported"
        return result

    if has_elements:
        interactions_json, interactions_info, istats = generate_interactions(questions, crate_int)
    else:
        interactions_json, interactions_info = [], ""
        istats = {"total": 0, "progress_total": 0, "scored": 0, "correct": 0,
                  "progress": "0", "completion": "not_attempted",
                  "scaled": "0", "raw": "0"}

    # ★ v4.7.5：纯写作题的作答记录/分数来自官方 AI 批阅的真实返回
    if _writing_fields:
        has_elements = True
        interactions_json = [_writing_fields["interaction"]]
        interactions_info = _writing_fields["interaction_info"]
        istats = {
            "total": 1, "progress_total": 1, "scored": 1, "correct": 1,
            "progress": "1", "completion": "completed",
            "scaled": str(_writing_fields["score"]),
            "raw": str(_writing_fields["score"]),
        }

    # 整节计分与否：以"元素里有多少可计分"为准（对齐元素级 isScored）
    has_scorable = istats["scored"] > 0
    if has_elements and (item_isscored or has_scorable):
        sco_type = 'objective'
    elif not has_elements:
        sco_type = 'no_interaction'
    else:
        sco_type = 'subjective'
    result["sco_type"] = sco_type

    # ★ v4.6.6（改动 3）：非 objective 分支的 scaled/raw 改为空串。
    #   官方 sco_main.js 的 C(e) 里，两行写入都被 `"objective"===R.type &&` 短路：
    #       "objective"===R.type && (n.set("cmi.score.raw",...),
    #                                n.set("cmi.score.scaled",...))
    #   （逐字见 docs/AUDIT_crate_result.md:52-62，Q1 证据 1）
    #   所以 no_interaction / subjective 节，官方 `GetValue('cmi.score.scaled')`
    #   拿到的是空串 → savescoinfo 的 crate= 是空参（AUDIT Q2，:103-196）；
    #   lms.js 的 defaultData 里 score.scaled/raw 初值也是 ""（AUDIT :326-332）。
    #   我们以前显式传 "0"，那是平台不会产生的值。
    #   ⚠️ 这一步**不改变用户在列表页看到的东西**：isscored=false 的节，L1 恒显示"无"，
    #      传 "0" 与传 "" 在 L1 完全一样（AUDIT :336-377 的 L1/L2 分层；实测见
    #      docs/AUDIT_crate_ab_test.md:19-26 与 tools/_exp_l2_scaled.py）。
    #      改的是 L2（getscoinfo_v7 的 cmi 数据体）字段值与官方的对齐。
    #   ★ objective 分支一个字都没动。
    if sco_type == 'objective':
        cstatus_val = istats["completion"]
        progress_str = istats["progress"]
        scaled_val = istats["scaled"]
        raw_val = istats["raw"]
    elif sco_type == 'no_interaction' or has_checking:
        # 对齐官方 C(!0)：这类课时平台自己就标 completed + progress=1
        cstatus_val = "completed"
        progress_str = "1"
        scaled_val = ""           # 官方对非 objective 节从不写 scaled → 值为空
        raw_val = ""              # raw 与 scaled 同一处短路，同样为空（AUDIT Q5 :406）
    else:
        # subjective（有元素但一个都不计分，如纯阅读/录音跟读）：如实反映
        cstatus_val = istats["completion"]
        progress_str = istats["progress"]
        scaled_val = ""
        raw_val = ""

    result["elements"] = istats["total"]
    result["scored_elements"] = istats["scored"]
    result["cmi_progress"] = progress_str
    result["cmi_status"] = cstatus_val
    result["cmi_scaled"] = scaled_val
    # savescoinfo 的 progress 参数是 0~100 的百分比整数（不是 0~1）
    progress_pct = str(int(round(float(progress_str) * 100))) if progress_str not in ('', None) else "0"

    # ★ v4.6.6（改动 4）：cci.submit_time 改为毫秒 epoch 字符串。
    #   官方 sco_main.js 的 C(e)：`var t=Date.now().toString()` … `n.set("cci.submit_time",t)`
    #   （逐字见 docs/AUDIT_crate_result.md:52-62 / Q5 :412）。
    #   我们以前写的是 ISO 时间 "2026-12-25T05:07:27"，键对、**值格式错**。
    _success_status_val = "unknown"
    if _writing_fields:
        _success_status_val = _writing_fields["success_status"]
    data_obj = {
        "cmi": {
            "completion_status": cstatus_val,
            "interactions": interactions_json,
            "launch_data": "",
            "location": "",
            "exit": "",
            "progress_measure": progress_str,
            # 改动 3：raw 用派生得到的 raw_val（objective 取自 istats，其余为空串）
            # 改动 5：删掉 "min"/"max"。官方 sco_main.js 全文 0 次出现 score.min/score.max，
            #        lms.js 的 defaultData 里也没有这两个键（AUDIT Q5 :407）——纯自造字段。
            "score": {"scaled": scaled_val, "raw": raw_val},
            "session_time": str(int(elapsed)),
            "success_status": _success_status_val,
            "total_time": str(learned_total),
            "mode": "normal",
            # 改动 5：删掉 "timestamp"。官方 0 次出现 cmi.timestamp，defaultData 无此键
            #        （AUDIT Q5 :411）。
        },
        "adl": {"data": []},
        "cci": {
            "data": [],
            "service": {
                "dictionary": {"headword": "", "short_cuts": ""},
                "new_words": [],
                "notes": [],
                "writing_marking": (_writing_fields["cci_service_writing_marking"]
                                    if _writing_fields else []),
                "record": {"files": []},
                "play": {"offline_media_id": ""},
            },
            "retry_count": "0",
            "submit_time": str(int(time.time() * 1000)),
        },
    }
    if _writing_fields:
        # 官方 shape：cci.submit={info:...}, cci.other={info:...}（lms.js SetValue）
        data_obj["cci"]["submit"] = _writing_fields["cci_submit"]
        data_obj["cci"]["other"] = _writing_fields["cci_other"]
    full_data = json.dumps(data_obj, ensure_ascii=False)
    if interactions_info:
        full_data += '[INTERACTIONINFO]' + interactions_info

    # 官方 setscoinfo：tid=-1、isend 是 JS boolean（studycourse.html:2677/2683）
    # 旧版发的是字符串 "False" 且缺 tid —— 类型与字段都对不上。
    resp1 = session.post(AJAX_SCO_URL,
                         data={"action": "setscoinfo", "cid": cid, "scoid": scoid,
                               "uid": uid, "tid": "-1",
                               "data": full_data, "isend": "false"},
                         headers=_build_headers(referer), timeout=20)
    result["way1"] = '"ret":0' in _text(resp1)
    result["way1_raw"] = _text(resp1)[:200]

    time.sleep(_rand_delay(0.3, 0.5))

    resp2 = session.post(AJAX_SCO_URL,
                         data={"action": "savescoinfo160928", "cid": cid, "scoid": scoid,
                               "uid": uid, "tid": "-1",
                               "progress": progress_pct,
                               "crate": scaled_val,
                               "status": "unknown", "cstatus": cstatus_val, "trycount": "0",
                               "session_time": str(int(elapsed)),
                               "total_time": str(learned_total),
                               "endcaltime": "true" if reached_final else "false",
                               "nocache": random.random()},
                         headers=_build_headers(referer), timeout=20)
    _r2 = _text(resp2)
    result["way2"] = '"ret":0' in _r2
    result["way2_raw"] = _r2[:200]

    # ── 3b. isAutoCommit 二段式（官方 EndSCO 的关键分支，我们以前完全没实现）──
    # 官方 studycourse.html:1865：
    #   if (reData.isAutoCommit == "true") { UpdateTotalTime_Client(seconds);
    #                                        isEndCommit = true; API_1484_11.Commit(""); }
    # 服务端回 isAutoCommit=true 表示它**没有**直接接受这次完成状态，
    # 而是等客户端带 isend=true 再提交一次。我们以前永远只发 isend=false，
    # 于是服务端停在「等下一次提交」——这正是"本地显示已完成、平台侧还是未完成"。
    _auto = False
    try:
        _auto = str(_last_json(_r2).get("isAutoCommit", "")).lower() == "true"
    except Exception:
        pass
    if _auto:
        result["auto_commit"] = True
        try:
            _extra = int(_last_json(_r2).get("seconds") or 0)
        except Exception:
            _extra = 0
        if _extra > 0:
            learned_total += _extra
        resp3 = session.post(AJAX_SCO_URL,
                             data={"action": "setscoinfo", "cid": cid, "scoid": scoid,
                                   "uid": uid, "tid": "-1",
                                   "data": full_data, "isend": "true"},
                             headers=_build_headers(referer), timeout=20)
        _r3 = _text(resp3)
        result["way3"] = '"ret":0' in _r3
        result["way3_raw"] = _r3[:200]
        # 带 isend=true 补交后，再落一次完成状态
        resp4 = session.post(AJAX_SCO_URL,
                             data={"action": "savescoinfo160928", "cid": cid, "scoid": scoid,
                                   "uid": uid, "tid": "-1",
                                   "progress": progress_pct,
                                   "crate": scaled_val,
                                   "status": "unknown", "cstatus": cstatus_val,
                                   "trycount": "0",
                                   "session_time": str(int(elapsed)),
                                   "total_time": str(learned_total),
                                   "endcaltime": "true" if reached_final else "false",
                                   "nocache": random.random()},
                             headers=_build_headers(referer), timeout=20)
        result["way4"] = '"ret":0' in _text(resp4)

    # ── 4. 回读校验：平台是否真的把时长记上了（入账有几秒延迟，补一次）──
    result["verified"] = welearn_verify_learntime(session, cid, uid, classid, unitidx, scoid)
    if timer_target and (result["verified"] or 0) < min(timer_target, base_total + int(elapsed)):
        time.sleep(3)
        again = welearn_verify_learntime(session, cid, uid, classid, unitidx, scoid)
        if again is not None and again > (result["verified"] or 0):
            result["verified"] = again

    # ── 5. 交账自检：平台**列表页**上这一节到底勾上没有 ──
    # ★ v4.6.2：旧版只读 cmi，与列表页不同源，导致「cmi 完成、列表未完成」也报 ✓。
    #   现在把 classid/unitidx 传进去，直接读 scoLeaves 的 iscomplete。
    try:
        ok, detail = welearn_selfcheck(session, cid, uid, scoid,
                                       elements=istats["total"],
                                       expect_interactions=len(interactions_json),
                                       sco_type=sco_type,
                                       classid=classid, unitidx=unitidx)
        result["selfcheck"] = ok
        result["selfcheck_detail"] = detail
    except Exception as e:
        result["selfcheck"] = None
        result["selfcheck_detail"] = str(e)

    # 离开 SCO：清掉"待人工验证"标记（官方 EndSCO(true) 的行为）
    welearn_end_sco(session, uid)
    return result


def welearn_light_submit(session, cid, uid, classid, scoid, crate, unitidx=0,
                         dwell=None, progress_cb=None, stop_check=None,
                         relogin_cb=None):
    """轻量直提兜底（v4.8.0；v4.8.2 起只用于旧流程确认“没有提交”的节）。

    真机验证过的最小链路（见 docs/recon/v48_probe_*.json）：
      1.COMMIT("")：startsco160928 开启本轮学习，等够真实墙钟时间并正常心跳；
      2.setscoinfo：completion=completed、progress=1、interactions=[]、score.scaled=目标分；
      3.savescoinfo160928：把列表页标成「已完成」并把正确率列写成目标分；
      4.回读 scoLeaves 和 cmi，确认平台真的收下了。

    适用边界：manual / unsupported 是旧流程在提交前就停下的情况。
    writing_failed 可能已经把作文交给平台批阅，不能再覆盖成空作答，因此不走这里。
    不伪造选择题作答，也不生成空格占位 interaction。
    如果本节本身不计分（isscored=false），平台列表的正确率列会显示「无/不显示」，
    这是平台规则，不是提交失败。

    worker 不传 dwell：实际保底等待固定 40s，不跟随用户的单节长时长设置。
    """
    # 服务端要求 startsco 和 setscoinfo 之间有真实间隔；35s 左右可过，取 40s 留余量。
    # 只有旧流程跑不通时才走这里，所以固定用保底时长，不跟着用户的长时长设置空等。
    wait_target = 40.0 if dwell is None else max(0.0, float(dwell))
    try:
        crate = _clamp(int(crate), 0, 100)
    except (TypeError, ValueError):
        crate = 85
    referer = ("https://welearn.sflep.com/Student/StudyCourse.aspx"
               f"?cid={cid}&classid={classid}&sco={scoid}")

    def _make_result(ok, note, detail, **extra):
        """统一返回结构，字段和 welearn_curriculum_submit 的返回值对齐。"""
        item = {
            "ok": bool(ok),
            "note": note,
            "light_submit": True,
            "light_detail": detail,
            "crate": crate,
            "isscored": bool(extra.pop("isscored", False)),
            "elapsed": int(extra.pop("elapsed", 0)),
            "target": int(extra.pop("target", 0)),
            "verified": extra.pop("verified", None),
            "base": int(extra.pop("base", 0)),
            "capped": False,
            "platform_capped": False,
            "timelitsec": int(extra.pop("timelitsec", 0)),
            "way1": bool(ok) and not extra.get("stopped", False),
            "way2": bool(ok) and not extra.get("stopped", False),
            "stopped": bool(extra.pop("stopped", False)),
            "auto_commit": bool(extra.pop("auto_commit", False)),
            "way3": bool(extra.pop("way3", False)),
            "selfcheck": (True if ok else (None if extra.get("_stopped_soft") else False)),
            "selfcheck_detail": detail,
            "sco_type": "light",
            "elements": 0,
            "learned_total": int(extra.pop("learned_total", 0)),
            "score_row": extra.pop("score_row", None),
            "cmi": extra.pop("cmi", None),
            "transport_error": bool(extra.pop("transport_error", False)),
            "transport_kind": str(extra.pop("transport_kind", "") or ""),
            "transport_detail": str(extra.pop("transport_detail", "") or ""),
        }
        item.pop("_stopped_soft", None)
        return item

    def _issue_info(kind, message, prefix):
        """把底层 issue 变成「是否传输类 + 给用户看的详情」。"""
        kind = str(kind or "")
        message = str(message or "")
        transport = kind in _TRANSPORT_ISSUE_KINDS
        detail = prefix
        if message and message not in detail:
            detail += f"（{message}）"
        return transport, kind if transport else "", detail

    _relogin_used = False

    def _try_relogin_once():
        nonlocal _relogin_used
        if _relogin_used or not relogin_cb:
            return False
        _relogin_used = True
        try:
            return bool(relogin_cb(getattr(session, "_welearn_session_gen", 0)))
        except Exception:
            return False

    # 用户可能在进入这里之前刚点了停止：startsco 之前先检查一遍，避免白开一轮学习会话。
    if stop_check and stop_check():
        return _make_result(False, "light_stopped", "已停止，未开始轻量直提",
                            stopped=True, _stopped_soft=True, base=0,
                            timelitsec=0, isscored=False)

    # ── 1. 开启本轮学习会话（必须由服务端先认一次 startsco）──
    try:
        req = welearn_sco_requirements(session, cid, uid, classid, scoid)
    except Exception as exc:
        return _make_result(False, "light_failed", f"startsco 异常：{exc}",
                            transport_error=True, transport_kind="network",
                            transport_detail=f"startsco 异常：{exc}")
    if not req.get("ok"):
        _issue = _get_last_issue(session, "startsco") or {}
        _kind = _issue.get("kind") or req.get("issue_kind") or ""
        if _kind == "login" and _try_relogin_once():
            # 会话失效：重新登录后只重试尚未写入的 startsco，安全。
            try:
                req = welearn_sco_requirements(session, cid, uid, classid, scoid)
            except Exception as exc:
                req = {"ok": False, "error": str(exc), "issue_kind": "network"}
            _issue = _get_last_issue(session, "startsco") or {}
            _kind = _issue.get("kind") or req.get("issue_kind") or ""
        if not req.get("ok"):
            _te, _tk, _td = _issue_info(
                _kind, _issue.get("message") or "",
                f"startsco 失败：{req.get('error') or '平台未返回 ok'}")
            return _make_result(False, "light_failed", _td,
                                transport_error=_te, transport_kind=_tk,
                                transport_detail=_td if _te else "")

    timelitsec = int(req.get("timelitsec") or 0)
    base_total = int(req.get("use_seconds") or 0)
    isscored = bool(req.get("isscored"))
    started = time.time()
    elapsed = 0.0
    last_hb = -1.0
    hb_fail = 0

    # ── 2. 等够真实墙钟时间，并按正常节奏发心跳（每 15 秒一次）──
    while elapsed < wait_target:
        if stop_check and stop_check():
            try:
                welearn_end_sco(session, uid)
            except Exception:
                pass
            return _make_result(False, "light_stopped", "已停止，未提交轻量直提",
                                stopped=True, _stopped_soft=True, elapsed=elapsed,
                                base=base_total, timelitsec=timelitsec,
                                isscored=isscored)
        time.sleep(min(1.0, max(0.05, wait_target - elapsed)))
        elapsed = time.time() - started
        if progress_cb:
            try:
                progress_cb({"elapsed": int(elapsed), "target": int(wait_target),
                             "timelitsec": timelitsec})
            except Exception:
                pass
        if last_hb < 0 or elapsed - last_hb >= 15.0 or elapsed >= wait_target:
            try:
                hb_ok = welearn_time_heartbeat(
                    session, cid, uid, scoid, str(int(elapsed)),
                    str(base_total + int(elapsed)), timelitsec=timelitsec,
                    endcaltime="false")
            except Exception:
                hb_ok = False
            hb_fail = 0 if hb_ok else hb_fail + 1
            last_hb = elapsed
            if hb_fail >= 3:
                _issue = _get_last_issue(session, "heartbeat") or {}
                if _issue.get("kind") == "login" and _try_relogin_once():
                    # 等时长途中登录态失效：重新登录后只在同一 SCO 上补心跳；
                    # 若补不通就交给上层终止，绝不把失败归成「不支持」。
                    try:
                        hb_ok = welearn_time_heartbeat(
                            session, cid, uid, scoid, str(int(elapsed)),
                            str(base_total + int(elapsed)), timelitsec=timelitsec,
                            endcaltime="false")
                    except Exception:
                        hb_ok = False
                    if hb_ok:
                        hb_fail = 0
                        continue
                    _issue = _get_last_issue(session, "heartbeat") or _issue
                try:
                    welearn_end_sco(session, uid)
                except Exception:
                    pass
                _te, _tk, _td = _issue_info(
                    _issue.get("kind") or "", _issue.get("message") or "",
                    "心跳连续 3 次失败，已放弃本节")
                return _make_result(False, "light_failed",
                                    _td,
                                    elapsed=elapsed, base=base_total,
                                    timelitsec=timelitsec, isscored=isscored,
                                    transport_error=_te, transport_kind=_tk,
                                    transport_detail=_td if _te else "")

    elapsed = max(0.0, time.time() - started)
    total = base_total + int(elapsed)

    # 等待结束后、写包之前再查一次停止。过了这个检查点就进入持久化阶段：
    # 一旦 setscoinfo 被平台接受，_save_packet 必须继续完成 savescoinfo，
    # 不能因为中途点了停止而留下“CMI 已改、列表未保存”的半写状态。
    if stop_check and stop_check():
        try:
            welearn_end_sco(session, uid)
        except Exception:
            pass
        return _make_result(False, "light_stopped", "已停止，未提交轻量直提",
                            stopped=True, _stopped_soft=True, elapsed=elapsed,
                            base=base_total, total=total,
                            timelitsec=timelitsec, isscored=isscored)

    # ── 3. 组成轻量数据包：没有作答明细，只有完成状态与目标正确率 ──
    data_obj = {
        "cmi": {
            "completion_status": "completed",
            "interactions": [],
            "launch_data": "",
            "location": "",
            "exit": "",
            "progress_measure": "1",
            "score": {"scaled": str(crate), "raw": str(crate)},
            "session_time": str(int(elapsed)),
            "success_status": "unknown",
            "total_time": str(total),
            "mode": "normal",
        },
        "adl": {"data": []},
        "cci": {
            "data": [],
            "service": {
                "dictionary": {"headword": "", "short_cuts": ""},
                "new_words": [], "notes": [], "writing_marking": [],
                "record": {"files": []}, "play": {"offline_media_id": ""},
            },
            "retry_count": "0",
            "submit_time": str(int(time.time() * 1000)),
        },
    }
    # 旧版/官方包都会带这个标记；没有作答信息时后面为空即可。
    full_data = json.dumps(data_obj, ensure_ascii=False) + "[INTERACTIONINFO]"

    def _save_packet(isend, save_total, save_endcaltime):
        """发 setscoinfo + savescoinfo160928，返回 (way1, way2, auto, raw2)。"""
        _clear_last_issue(session, "light_save")

        def _classify_save(resp, raw, action):
            js = _last_json(raw)
            _pm = _json_permission_issue(js)
            if _pm:
                _set_last_issue(session, _pm[0],
                                f"{action}：{_pm[1]}", "light_save")
                return
            _kind, _msg = _classify_response_issue(resp, raw)
            if _kind == "non_json" and js:
                # 合法 JSON 但 ret!=0：平台明确拒绝本次写入，不是登录失效。
                _kind = "ret"
                _msg = f"{action} 返回 ret={js.get('ret')}"
                _mess = str(js.get("mess") or js.get("msg") or "")
                if _mess:
                    _msg += f"（{_mess}）"
            _set_last_issue(session, _kind, f"{action}：{_msg}", "light_save")

        resp1 = session.post(
            AJAX_SCO_URL,
            data={"action": "setscoinfo", "cid": cid, "scoid": scoid,
                  "uid": uid, "tid": "-1", "data": full_data, "isend": isend},
            headers=_build_headers(referer), timeout=20)
        raw1 = _text(resp1)
        way1 = '"ret":0' in raw1
        if not way1:
            # setscoinfo 都没被接受时，绝不能再发 savescoinfo——
            # 那样会把列表标成已完成，但 cmi 里没有这次提交的数据。
            _classify_save(resp1, raw1, "setscoinfo")
            return False, False, False, ""
        time.sleep(0.4)
        resp2 = session.post(
            AJAX_SCO_URL,
            data={"action": "savescoinfo160928", "cid": cid, "scoid": scoid,
                  "uid": uid, "tid": "-1", "progress": "100", "crate": str(crate),
                  "status": "unknown", "cstatus": "completed", "trycount": "0",
                  "session_time": str(int(elapsed)), "total_time": str(int(save_total)),
                  "endcaltime": save_endcaltime, "nocache": random.random()},
            headers=_build_headers(referer), timeout=20)
        raw2 = _text(resp2)
        way2 = '"ret":0' in raw2
        if not way2:
            _classify_save(resp2, raw2, "savescoinfo160928")
        auto = False
        try:
            auto = str(_last_json(raw2).get("isAutoCommit", "")).lower() == "true"
        except Exception:
            pass
        return way1, way2, auto, raw2

    def _save_failed(msg, **kw):
        _issue = _get_last_issue(session, "light_save") or {}
        _te, _tk, _td = _issue_info(_issue.get("kind") or "",
                                    _issue.get("message") or "", msg)
        return _make_result(False, "light_failed", _td,
                            transport_error=_te, transport_kind=_tk,
                            transport_detail=_td if _te else "", **kw)

    try:
        reached = bool(timelitsec) and total >= timelitsec
        way1, way2, auto, raw2 = _save_packet(
            "false", total, "true" if reached else "false")
        way3 = False
        auto_commit = auto
        if auto:
            # 服务端说“等客户端 isend=true 再交一次”，照官方 EndSCO 的二段式补交。
            try:
                extra = int(_last_json(raw2).get("seconds") or 0)
            except Exception:
                extra = 0
            total += max(0, extra)
            way1b, way2b, _auto2, _raw2b = _save_packet(
                "true", total, "true" if (timelitsec and total >= timelitsec) else "false")
            way3 = way1b
            way1 = way1 and way1b
            way2 = way2 and way2b
        if not way1:
            return _save_failed(
                "setscoinfo 未返回 ret=0",
                elapsed=elapsed, base=base_total, total=total,
                timelitsec=timelitsec, isscored=isscored,
                learned_total=total, auto_commit=auto_commit, way3=way3)
        if not way2:
            return _save_failed(
                "savescoinfo160928 未返回 ret=0",
                elapsed=elapsed, base=base_total, total=total,
                timelitsec=timelitsec, isscored=isscored,
                learned_total=total, auto_commit=auto_commit, way3=way3)

        # ── 4. 回读平台真实状态（列表页为准，cmi 辅助核对分数）──
        row = None
        cmi = None
        ok = False
        for _pass in range(2):
            for _attempt in range(4):
                time.sleep(0.8)
                row = welearn_read_lesson_state(
                    session, cid, uid, classid, unitidx, scoid)
                cmi = welearn_read_cmi(session, cid, uid, scoid)
                row_done = bool(row and row.get("done"))
                row_crate = str((row or {}).get("crate", "") or "").strip()
                score_ok = (not isscored) or (row_crate == str(crate))
                # v4.8.2：列表页和 CMI 必须同时确认。CMI 读不到时重试，
                # 重试完仍读不到就判失败，不能只凭列表的“已完成”报成功。
                cmi_ok = False
                if cmi is not None:
                    _cmi_done = str(cmi.get("completion", "")).lower() == "completed"
                    try:
                        _cmi_progress = float(str(cmi.get("progress", "")).strip()) == 1.0
                    except (TypeError, ValueError):
                        _cmi_progress = False
                    _cmi_empty = cmi.get("interactions") == 0
                    cmi_ok = _cmi_done and _cmi_progress and _cmi_empty
                    if isscored:
                        cmi_ok = cmi_ok and (str(cmi.get("scaled", "")).strip() == str(crate))
                if row_done and score_ok and cmi_ok:
                    ok = True
                    break
            if ok:
                break
            # v4.8.3：写包已被平台接受后，若回读发现登录态失效，
            # 只重新登录再读（绝不重发写包，避免重复写入）。
            _ri = _get_last_issue(session, "lessons") or {}
            _ci = _get_last_issue(session, "cmi") or {}
            if ("login" in (_ri.get("kind"), _ci.get("kind"))
                    and _try_relogin_once()):
                continue
            break

        learned = None
        if row:
            learned = _parse_hms(row.get("learntime"))
        if not ok:
            _row_txt = (f"列表={row.get('iscomplete')} crate={row.get('crate')}"
                        if row else "列表未读到")
            _cmi_txt = (f"cmi={cmi.get('completion')}/scaled={cmi.get('scaled')}"
                        if cmi else "cmi未读到")
            _reasons = []
            _te = False
            _tk = ""
            for _src, _label in (("lessons", "列表"), ("cmi", "CMI")):
                _is = _get_last_issue(session, _src) or {}
                if not _is.get("message"):
                    continue
                if _is.get("kind") in _TRANSPORT_ISSUE_KINDS:
                    _te = True
                    _tk = _tk or str(_is.get("kind") or "")
                    _reasons.append(f"{_label}回读失败：{_is.get('message')}")
                else:
                    _reasons.append(f"{_label}：{_is.get('message')}")
            _detail = f"回读未确认（{_row_txt}；{_cmi_txt}）"
            if _reasons:
                _detail += "｜" + "；".join(_reasons)
            return _make_result(False, "light_failed",
                                _detail,
                                elapsed=elapsed, base=base_total, total=total,
                                timelitsec=timelitsec, isscored=isscored,
                                verified=learned, learned_total=total,
                                auto_commit=auto_commit, way3=way3,
                                score_row=row, cmi=cmi,
                                transport_error=_te, transport_kind=_tk,
                                transport_detail=_detail if _te else "")

        _inter_txt = ""
        if cmi is not None and cmi.get("interactions") == 0:
            _inter_txt = "｜无作答占位"
        if isscored:
            _detail = (f"已完成｜正确率 {crate}%（平台回读 {row.get('crate')}）"
                       f"｜学时 {row.get('learntime') or '?'}{_inter_txt}")
        else:
            _detail = (f"已完成｜本节不计分（平台正确率列：{row.get('crate') or '无'}）"
                       f"｜学时 {row.get('learntime') or '?'}{_inter_txt}")
        return _make_result(
            True, "light_ok", _detail, elapsed=elapsed, base=base_total,
            total=total, timelitsec=timelitsec, isscored=isscored,
            verified=learned, learned_total=total, auto_commit=auto_commit,
            way3=way3, score_row=row, cmi=cmi)
    except Exception as exc:
        _issue = _get_last_issue(session, "light_save") or {}
        _kind = _issue.get("kind") or (
            "network" if isinstance(exc, requests.exceptions.RequestException) else "")
        _te, _tk, _td = _issue_info(
            _kind, _issue.get("message") or f"{type(exc).__name__}: {exc}",
            f"请求异常：{exc}")
        return _make_result(False, "light_failed", _td,
                            elapsed=elapsed, base=base_total, timelitsec=timelitsec,
                            isscored=isscored, learned_total=base_total + int(elapsed),
                            transport_error=_te, transport_kind=_tk,
                            transport_detail=_td if _te else "")
    finally:
        try:
            welearn_end_sco(session, uid)
        except Exception:
            pass


def welearn_time_init(session, cid, uid, scoid):
    """
    刷时长模式：初始化学习数据（获取当前 CMi 状态）。
    返回 {"cstatus":..., "progress":..., "session_time":..., "total_time":..., "crate":...}
    """
    ref = 'https://welearn.sflep.com/student/StudyCourse.aspx'

    resp = session.post(AJAX_SCO_URL,
                        data={'action': 'getscoinfo_v7', 'uid': uid, 'cid': cid, 'scoid': scoid},
                        headers=_build_headers(ref), timeout=15)

    if '学习数据不正确' in _text(resp):
        session.post(AJAX_SCO_URL,
                     data={'action': 'startsco160928', 'uid': uid, 'cid': cid, 'scoid': scoid},
                     headers=_build_headers(ref), timeout=15)
        resp = session.post(AJAX_SCO_URL,
                            data={'action': 'getscoinfo_v7', 'uid': uid, 'cid': cid, 'scoid': scoid},
                            headers=_build_headers(ref), timeout=15)
        if '学习数据不正确' in _text(resp):
            return None

    back = json.loads(_text(resp))['comment']
    if 'cmi' in back:
        cmi = json.loads(back)['cmi']
        return {
            'cstatus': cmi.get('completion_status', 'not_attempted'),
            'progress': cmi.get('progress_measure', '0'),
            'session_time': cmi.get('session_time', '0'),
            'total_time': cmi.get('total_time', '0'),
            'crate': cmi.get('score', {}).get('scaled', ''),
        }
    return {'cstatus': 'not_attempted', 'progress': '0',
            'session_time': '0', 'total_time': '0', 'crate': ''}



def welearn_check_gates(session, uid, cid=None):
    """平台的两道显式闸门（都是服务端判定，绕过不了）：
      isPausing       —— 判定"刷课行为"后锁定 N 分钟 / 今日锁定
      checkNoCaptcha  —— status==0 时强制滑块验证
    返回 (blocked: bool, message: str)
    """
    ref = 'https://welearn.sflep.com/student/StudyCourse.aspx'
    _clear_last_issue(session, "gate")

    def _gate_fail(kind, msg):
        _set_last_issue(session, kind, msg, "gate")
        return True, msg

    def _gate_post(action):
        return session.post(AJAX_SCO_URL,
                            data={"action": action, "uid": uid,
                                  "nocache": random.random()},
                            headers=_build_headers(ref), timeout=15)

    try:
        r = _gate_post("isPausing")
        body = _text(r)
        js = _last_json(body)
        if not js:
            _kind, _msg = _classify_response_issue(r, body)
            return _gate_fail(_kind, f"未能完成平台门控检查：{_msg}已停止本节，避免继续提交。")
        _perm = _json_permission_issue(js)
        if _perm:
            return _gate_fail(_perm[0], _perm[1])
        if js.get("ret") not in (0, None):
            _mess = str(js.get("mess") or js.get("msg") or "")
            return _gate_fail("ret", f"平台门控检查 isPausing 返回异常（ret={js.get('ret')}"
                              + (f"，{_mess}" if _mess else "") + "），已停止本节。")
        if _as_bool(js.get("isPausing")):
            mins = js.get("pausingMinute") or 0
            if mins:
                return _gate_fail("paused", (f"平台判定存在刷课行为，已锁定 {mins} 分钟。"
                                             f"请先停下，过 ${mins} 分钟后再继续，否则有清空记录的风险。").replace("$", ""))
            return _gate_fail("paused", "平台已锁定今日刷课（pausingMinute=0），请明天再试。")
    except Exception as e:
        _msg = f"平台门控检查请求失败（{type(e).__name__}: {e}）"
        return _gate_fail("network", f"{_msg}；无法确认账号状态，已停止本节。")

    try:
        r = _gate_post("checkNoCaptcha")
        body = _text(r)
        js = _last_json(body)
        if not js:
            _kind, _msg = _classify_response_issue(r, body)
            return _gate_fail(_kind, f"未能完成平台门控检查：{_msg}已停止本节，避免继续提交。")
        _perm = _json_permission_issue(js)
        if _perm:
            return _gate_fail(_perm[0], _perm[1])
        if js.get("ret") not in (0, None):
            _mess = str(js.get("mess") or js.get("msg") or "")
            return _gate_fail("ret", f"平台门控检查 checkNoCaptcha 返回异常（ret={js.get('ret')}"
                              + (f"，{_mess}" if _mess else "") + "），已停止本节。")
        if js.get("status") == 0:
            return _gate_fail("verify", ("平台要求滑块验证（checkNoCaptcha）。脚本无法自动通过："
                                         "请用浏览器打开 welearn 手动拖一次滑块，再回来继续。"))
    except Exception as e:
        _msg = f"平台门控检查请求失败（{type(e).__name__}: {e}）"
        return _gate_fail("network", f"{_msg}；无法确认账号状态，已停止本节。")

    _clear_last_issue(session, "gate")
    return False, ""


def welearn_heartbeat_full(session, cid, uid, scoid, session_time, total_time,
                           timelitsec=0, endcaltime="false"):
    """心跳详情版：返回 {"ok","reset","seconds","ticket","endcaltime"}。

    · ok    = 拿到了 ret==0（服务端承认这段计时）
    · reset = ret==1（计时被复位，本段白等，需要重新 startsco）
    · seconds = 服务端授予的权威增量（自己按墙钟算，客户端填什么都不认）
    实测（v4.6）：ticket 恒为空串，服务端并不要求回带；隔 1s 连发也照常给秒，无限流。
    """
    out = {"ok": False, "reset": False, "seconds": 0, "ticket": "", "endcaltime": False}
    _clear_last_issue(session, "heartbeat")
    try:
        resp = session.post(AJAX_SCO_URL,
                            data={'action': 'keepsco_with_getticket_with_updatecmitime',
                                  'uid': uid, 'cid': cid, 'scoid': scoid,
                                  'session_time': session_time, 'total_time': total_time,
                                  'timelitsec': timelitsec, 'timelimitsec': timelitsec,
                                  'endcaltime': endcaltime,
                                  'nocache': random.random()},
                            headers=_build_headers('https://welearn.sflep.com/student/StudyCourse.aspx'),
                            timeout=20)
        body = _text(resp)
        js = _last_json(body)
        if not js:
            _kind, _msg = _classify_response_issue(resp, body)
            _set_last_issue(session, _kind, _msg, "heartbeat")
            return out
        _perm = _json_permission_issue(js)
        if _perm:
            _set_last_issue(session, _perm[0], _perm[1], "heartbeat")
            return out
        ret = js.get("ret")
        out["ok"] = (ret == 0)
        out["reset"] = (ret == 1)
        out["seconds"] = int(js.get("seconds") or 0)
        out["ticket"] = js.get("ticket") or ""
        out["endcaltime"] = _as_bool(js.get("endcaltime"))
        if ret == 0:
            _clear_last_issue(session, "heartbeat")
        else:
            _mess = str(js.get("mess") or js.get("msg") or "")
            _set_last_issue(session, "ret", f"心跳返回 ret={ret}"
                            + (f"（{_mess}）" if _mess else ""), "heartbeat")
    except Exception as e:
        _set_last_issue(session, "network",
                        f"心跳请求失败（{type(e).__name__}: {e}）", "heartbeat")
    return out


def welearn_time_heartbeat(session, cid, uid, scoid, session_time, total_time,
                           timelitsec=0, endcaltime="false"):
    """刷时长模式：发送心跳包保持在线，返回是否成功。

    v4.6：
      · 返回值改为**真实成败**（以前恒返回 ok，失败也当成功，导致界面看不到问题）；
      · `ret==1`（计时被复位）也算失败——它不是"正常响应"，而是本段计时被服务端丢掉，
        继续按原目标等下去会白等；
      · 心跳之后再补一条官方 `updatecmitime`（studycourse.html:2009-2065 官方是两条一起发）。
    """
    detail = welearn_heartbeat_full(session, cid, uid, scoid, session_time, total_time,
                                    timelitsec=timelitsec, endcaltime=endcaltime)
    welearn_update_cmi_time(session, cid, uid, scoid, session_time, total_time)
    # ret==0 才算真正计时成功；ret==1 表示计时被复位，需重新 startsco
    return bool(detail.get("ok")) and not detail.get("reset")


def welearn_update_cmi_time(session, cid, uid, scoid, session_time, total_time):
    """官方 action=updatecmitime（studycourse.html:2045-2063）。失败静默，不阻塞主流程。"""
    try:
        session.post(AJAX_SCO_URL,
                     data={'action': 'updatecmitime', 'uid': uid, 'cid': cid, 'scoid': scoid,
                           'total_time': total_time, 'session_time': session_time,
                           'nocache': random.random()},
                     headers=_build_headers('https://welearn.sflep.com/student/StudyCourse.aspx'),
                     timeout=20)
    except Exception:
        pass


def welearn_end_sco(session, uid):
    """离开 SCO 时清"待人工验证"标记，对应官方 EndSCO(true) 里的 removeNoCaptcha。

    ★ 旧版一次都没发过这个请求（grep removeNoCaptcha = 0）。
      平台侧那个标记只增不减，闸门会越攒越多——这是"越刷越容易被拦"的一个结构性原因。
    """
    try:
        session.post(AJAX_SCO_URL,
                     data={'action': 'removeNoCaptcha', 'uid': uid,
                           'nocache': random.random()},
                     headers=_build_headers('https://welearn.sflep.com/student/StudyCourse.aspx'),
                     timeout=15)
    except Exception:
        pass


def welearn_read_cmi(session, cid, uid, scoid):
    """回读服务端存的 cmi（getscoinfo_v7），用于"交账自检"。

    返回 dict|None：{"completion":str,"progress":str,"scaled":str,"interactions":int,"total_time":str}
    """
    _clear_last_issue(session, "cmi")
    try:
        resp = session.post(AJAX_SCO_URL,
                            data={'action': 'getscoinfo_v7', 'uid': uid, 'cid': cid,
                                  'scoid': scoid},
                            headers=_build_headers('https://welearn.sflep.com/student/StudyCourse.aspx'),
                            timeout=15)
        body = _text(resp)
        if '学习数据不正确' in body:
            _set_last_issue(session, "cmi_data", "平台返回「学习数据不正确」，CMI 尚未可用。", "cmi")
            return None
        js = _last_json(body)
        if not js:
            _kind, _msg = _classify_response_issue(resp, body)
            _set_last_issue(session, _kind, _msg, "cmi")
            return None
        _perm = _json_permission_issue(js)
        if _perm:
            _set_last_issue(session, _perm[0], _perm[1], "cmi")
            return None
        raw = js.get('comment') or ''
        if not raw:
            _set_last_issue(session, "cmi_empty",
                            "平台拿到了 JSON 但 comment 为空（CMI 可能尚未写入或会话异常）。", "cmi")
            return None
        try:
            cmi = json.loads(raw).get('cmi') or {}
        except Exception as e:
            _set_last_issue(session, "parse",
                            f"平台 CMI 内的 comment 不是有效 JSON（{type(e).__name__}）。", "cmi")
            return None
        inters = cmi.get('interactions') or []
        out = {
            'completion': cmi.get('completion_status', ''),
            'progress': str(cmi.get('progress_measure', '')),
            'scaled': str((cmi.get('score') or {}).get('scaled', '')),
            'interactions': len(inters) if isinstance(inters, list) else 0,
            'total_time': str(cmi.get('total_time', '')),
        }
        _clear_last_issue(session, "cmi")
        return out
    except Exception as e:
        _set_last_issue(session, "network",
                        f"读取 CMI 请求失败（{type(e).__name__}: {e}）", "cmi")
        return None


def welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid):
    """从**课时列表**（scoLeaves）读这一节的真实状态——平台页面显示的就是它。

    ★ v4.6.2：以前自检只读 getscoinfo_v7 的 cmi，那是 SCO 内部的数据模型，
      和列表页的「已完成/未完成」不是同一个数据源。结果就是 cmi 说 completed、
      列表还写着「未完成」——自检却报 ✓，用户看到的是"本地成功、平台没勾上"。
      现在两个源都读，列表说了算。

    返回 dict|None：{"done":bool,"iscomplete":str,"learntime":str,"completetime":str,
                    "crate":str,"learncount":str}
    """
    try:
        row = welearn_get_lessons(session, cid, uid, unitidx, classid)
        if not row:
            return None
        for c in row:
            if str(c.get("id")) == str(scoid):
                return {
                    "done": _lesson_done(c),
                    "iscomplete": str(c.get("iscomplete", "") or ""),
                    "learntime": str(c.get("learntime", "") or ""),
                    "completetime": str(c.get("completetime", "") or ""),
                    # ★ v4.6.4：把正确率与学习次数也读回来。上一轮只看了 iscomplete，
                    #   所以"已完成但 crate=0"这种坏数据一直没被自检发现。
                    "crate": str(c.get("crate", "") or ""),
                    "learncount": str(c.get("learncount", "") or ""),
                }
    except Exception:
        pass
    return None


def welearn_selfcheck(session, cid, uid, scoid, elements, expect_interactions,
                      sco_type='objective', classid=None, unitidx=0):
    """交账自检：平台**列表页**上这一节到底有没有勾上。

    ★ v4.6.2 重写判据。旧版只读 getscoinfo_v7 的 cmi，与列表页不同源，
      导致「cmi 说完成、列表说未完成」时自检仍然报 ✓（假通过）。

    现在的判据优先级：
      ① **列表页的 iscomplete 必须变成「已完成」** —— 这是平台对用户显示的最终状态，
         它没变绿就说明这节没真的落库，cmi 再漂亮也没用。
      ② cmi 的 interactions 条数与解析到的元素数要一致（客观题）。
      ③ scaled 必须在 0~100。
    返回 (ok:bool|None, detail:str)
    """
    cmi = welearn_read_cmi(session, cid, uid, scoid)
    lst = None
    if classid is not None:
        lst = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)

    # ① 列表页说了算
    if lst is not None:
        if not lst["done"]:
            return False, (f"列表页仍是「{lst['iscomplete'] or '未完成'}」——这一节没有真正落库"
                           f"（cmi 说 {cmi['completion'] if cmi else '?'}，"
                           f"学时长 {lst['learntime'] or '0'}）")

    # ② 正确率列（v4.6.4 新增）：有可计分元素，却留下 crate=0，是明显的坏数据
    #    真人的 crate 是 80~100 或空；"0" 是旧版判型错时不写 scaled 造成的。
    if lst is not None and sco_type == 'objective' and expect_interactions > 0:
        _crate = str(lst.get("crate", "") or "").strip()
        if _crate in ("0", "0.0"):
            return False, ("平台侧正确率是 0（crate=0）—— 这一节虽然算完成了，"
                           "但看起来像“全错/没作答”，是旧版本判型错误留下的痕迹，建议重刷")

    if cmi is None:
        return (True if (lst and lst["done"]) else None,
                "cmi 无法回读，以列表页为准：" + (lst["iscomplete"] if lst else "?"))

    try:
        progress = float(cmi['progress'] or 0)
    except (TypeError, ValueError):
        progress = 0.0
    try:
        scaled = int(float(cmi['scaled'] or 0))
    except (TypeError, ValueError):
        scaled = 0

    # ③ 不可能值
    if scaled < 0 or scaled > 100:
        return False, f"正确率越界：scaled={cmi['scaled']}（官方值域 0~100）"

    # ② 作答记录与元素数
    if sco_type == 'objective':
        if progress >= 0.999 and elements > 0 and cmi['interactions'] == 0:
            return False, (f"矛盾账：progress={cmi['progress']} 但 interactions=0"
                           f"（本节解析到 {elements} 个作答元素）")
        if elements > 0 and cmi['interactions'] < expect_interactions:
            return False, (f"作答记录不全：平台存了 {cmi['interactions']} 条，"
                           f"本节元素 {elements} 个")
    else:
        if cmi['interactions'] > elements:
            return False, (f"作答条数多于元素数：平台 {cmi['interactions']} 条，"
                           f"元素 {elements} 个")

    _lst_txt = f"列表={lst['iscomplete']}" if lst else "列表未读到"
    return True, (f"{sco_type} · {_lst_txt} · progress={cmi['progress']} "
                  f"interactions={cmi['interactions']} scaled={cmi['scaled']}")


def welearn_time_finalize(session, cid, uid, scoid, progress, crate, cstatus,
                          session_time, total_time, endcaltime="true"):
    """刷时长模式：保存最终学习数据（含累加后的学习时间）"""
    resp = session.post(AJAX_SCO_URL,
                        data={'action': 'savescoinfo160928', 'cid': cid, 'scoid': scoid,
                              'uid': uid, 'tid': '-1', 'progress': progress, 'crate': crate,
                              'status': 'unknown', 'cstatus': cstatus, 'trycount': '0',
                              'session_time': session_time, 'total_time': total_time,
                              'endcaltime': endcaltime, 'nocache': random.random()},
                        headers=_build_headers('https://welearn.sflep.com/student/StudyCourse.aspx'),
                        timeout=15)
    return '"ret":0' in _text(resp)


# ── 题目解析 & Interactions 生成 ─────────────────────

def _js_escape(s):
    """模拟 JavaScript 的 escape() 函数（用于 interactionsInfo 编码）"""
    result = []
    for ch in s:
        code = ord(ch)
        if (48 <= code <= 57) or (65 <= code <= 90) or (97 <= code <= 122) or \
           ch in '@*-_+./':
            result.append(ch)
        elif code < 256:
            result.append(f'%{code:02X}')
        else:
            result.append(f'%u{code:04X}')
    return ''.join(result)


def welearn_get_sco_addr(session, cid, scoid, force_type=None):
    """获取 SCO 内容的模板 URL。
    返回 (template_url: str|None, error: str|None)

    ★ v4.6.5：平台上有**两套完全不同的课件系统**，以前只支持第一套。

    A. SCORM/et-* 课件（英语课等）
       addr = //centercourseware.sflep.com/xxx/index.html#/2/4-3
       → 实际题目在 {base}/data/{unit}/{file}.html，用 <et-item>/<et-blank> 等自定义标签

    B. 新版「pagecontrol」课件（大学日语等，实测 cid=2722）
       addr = //centercourseware.sflep.com/xinshidaidaxueriyu4/unit_01/main8.html?m-4-1-8
       → 本题就是 addr 本身指向的那个 html（题目由 pagecontrol/exam.js 在父框架里渲染）
       → **没有 et-* 标签**，解析器必然拿到 0 个元素

    ★ v4.7.2（关键发现，cid=2482 实测）：
       `scoAddr` 支持一个 **type 参数**，不同取值指向**不同的存储**：

         type 省略/"web" → //centercourseware.sflep.com/<英文课程名>/...  ← 可能 404
         type="app"      → https://appcourse.sflep.com/<32位哈希>/...      ← 真实课件

       cid=2482《实用综合教程(第三版)1》的 web 包**整个缺失**（247 节全部 404），
       但 app 包 **247/247 全部 200**，其中 161 节带完整答案。
       原因是 web 目录名带空格（`an integrated skills course 1 for ...`），
       平台打包时目录名非法，OSS 上没有这个 key；而 app 包用的是纯哈希目录，没这个问题。

       ⚠️ 不能无条件加 type=app：英文三课（cid 2415/2416/2417）传 app 会返回 `ret:-1`
          （它们只有 web 包）。所以必须是**先 web、404 才回退 app** 的两段式。

    force_type: 可强制指定 "web" / "app"（None = 两段式自动）
    """
    ref = f"https://welearn.sflep.com/Student/StudyCourse.aspx?cid={cid}&sco={scoid}"

    def _query(ctype):
        """取一次 scoAddr。返回 (url|None, err|None)；ret!=0 时 url=None 且 err 带原因"""
        data = {'action': 'scoAddr', 'cid': cid, 'scoid': scoid}
        if ctype:
            data['type'] = ctype
        _clear_last_issue(session, "scoAddr")
        try:
            resp = session.post(AJAX_SCO_URL, data=data,
                                headers=_build_headers(ref), timeout=15)
        except Exception as e:
            _msg = f"scoAddr 请求失败（{type(e).__name__}: {e}）"
            _set_last_issue(session, "network", _msg, "scoAddr")
            return None, _msg
        # v4.8.3：不再用 resp.json() 裸解析。会话被顶掉/过期时平台返回
        # prelogin 跳转脚本或 FileNotFound.aspx 错误页（HTTP 200 HTML），
        # 旧版只留下一个 JSONDecodeError，上层误判成“课件不支持→轻量直提”。
        try:
            body = _text(resp)
        except Exception as e:
            _msg = f"scoAddr 请求失败（读取响应失败：{type(e).__name__}: {e}）"
            _set_last_issue(session, "network", _msg, "scoAddr")
            return None, _msg
        js = _last_json(body)
        if not js:
            _kind, _cmsg = _classify_response_issue(resp, body)
            _msg = f"scoAddr 请求失败（{_kind}：{_cmsg}）"
            _set_last_issue(session, _kind, _cmsg, "scoAddr")
            return None, _msg
        _perm = _json_permission_issue(js)
        if _perm:
            _set_last_issue(session, _perm[0], _perm[1], "scoAddr")
            return None, f"scoAddr 请求失败（{_perm[1]}）"
        if js.get('ret') != 0 or 'addr' not in js:
            _mess = str(js.get('mess') or js.get('msg') or "")
            _set_last_issue(session, "ret",
                            f"scoAddr 返回 ret={js.get('ret')}"
                            + (f"（{_mess}）" if _mess else ""), "scoAddr")
            return None, f"scoAddr 返回 ret={js.get('ret')}"
        raw_path = js['addr'].split('|')[0]
        url = 'https:' + raw_path if raw_path.startswith('//') else raw_path

        # A. SCORM：hash 路由 #/2/4-3 → data/2/4-3.html
        m = re.search(r'#/(\d+)/([\d\-]+)', url)
        if m:
            base_path = url.split('#')[0].rsplit('/', 1)[0]
            _clear_last_issue(session, "scoAddr")
            return f"{base_path}/data/{m.group(1)}/{m.group(2)}.html", None
        # B. pagecontrol：addr 本身就是一个 html（带 query）
        if re.search(r'\.html(\?|$)', url):
            _clear_last_issue(session, "scoAddr")
            return url, None
        _set_last_issue(session, "parse", f"无法解析 SCO URL: {url[:120]}", "scoAddr")
        return None, f"无法解析 SCO URL: {url[:120]}"

    if force_type:
        return _query(force_type)

    url, err = _query(None)

    # ── v4.7.2 两段式回退：web 地址 404 时改问 app 包 ──
    # 只在**确认是平台侧资源缺失**时才回退，避免对网络抖动也去试 app
    if url:
        missing = False
        try:
            probe = session.get(url, headers=_build_headers(ref), timeout=20)
            body = probe.text or ""
            code = getattr(probe, "status_code", None)
            missing = (code == 404 or
                       (len(body) < 1000 and ("NoSuchKey" in body or "<Error>" in body)))
        except Exception:
            missing = False        # 网络异常不回退，交给上层重试
        if missing:
            url2, _err2 = _query("app")
            if url2:
                try:
                    p2 = session.get(url2, headers=_build_headers(ref), timeout=20)
                    c2 = getattr(p2, "status_code", None)
                    # app 包判定：拿到 200 且内容够大；若对象没有 status_code（测试替身），
                    # 只看内容长度，避免因属性缺失被误判为不可用
                    if (c2 == 200 or c2 is None) and len(p2.text or "") > 1000:
                        return url2, None      # app 包可用
                except Exception:
                    pass
            # app 也不行 → 保留原始 web 地址，让上层报 404
    return url, err


def _fetch_sco_template(session, template_url):
    """抓取 SCO HTML 模板（使用已认证 session）"""
    try:
        resp = session.get(template_url,
                           headers=_build_headers(),
                           timeout=15)
        if resp.status_code != 200:
            return None
        # 课件模板是 UTF-8，requests 常按 ISO-8859-1 猜，会把撇号/引号解成乱码
        if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "ascii"):
            resp.encoding = resp.apparent_encoding or "utf-8"
            if (resp.encoding or "").lower() in ("iso-8859-1", "ascii"):
                resp.encoding = "utf-8"
        return resp.text
    except Exception:
        return None


def _fetch_sco_template_detail(session, template_url):
    """抓 SCO 模板，**带失败原因**。返回 (html|None, reason:str)

    ★ v4.7.2：以前 `_fetch_sco_template` 把所有失败都吞成 None，
      上层只能报"课件页面抓取失败"，分不清是：
        · 平台资源不存在（HTTP 404 / OSS NoSuchKey）—— 不是我们能修的
        · 网络超时 / 连接重置 —— 可以重试
        · 权限不足（401/403）—— 会话过期
      这个问题在 cid=2482 上暴露得很明显：52 节的课件全部 404
      （目录名带空格，平台打包时就不对），但日志只说"抓取失败"，
      用户以为是网络问题。
    """
    try:
        resp = session.get(template_url, headers=_build_headers(), timeout=15)
    except Exception as e:
        return None, f"网络异常（{type(e).__name__}）"
    if resp.status_code == 404:
        return None, "平台课件资源不存在（HTTP 404）"
    if resp.status_code in (401, 403):
        return None, f"无权限访问课件（HTTP {resp.status_code}），会话可能已过期"
    if resp.status_code != 200:
        return None, f"课件返回 HTTP {resp.status_code}"
    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "ascii"):
        resp.encoding = resp.apparent_encoding or "utf-8"
        if (resp.encoding or "").lower() in ("iso-8859-1", "ascii"):
            resp.encoding = "utf-8"
    body = resp.text or ""
    # OSS 的 NoSuchKey 会返回一段 XML 报错，长度很短
    if len(body) < 1000 and ("NoSuchKey" in body or "<Error>" in body):
        return None, "平台课件资源不存在（OSS NoSuchKey）"
    return body, ""


# ── 官方作答元素清单 ──────────────────────────────────
# 逐字来自 sco_main.js 的 etItem 组件：
#   w = "et-blank:not(et-multi-blank et-blank,et-tick-blank et-blank),et-multi-blank,
#        et-choice,et-select,et-tof,et-recorder:not(et-media et-recorder),et-follow-me,
#        et-talk,et-score-table,et-crossword:not([static]),et-tick-list,et-matching,
#        et-sort,et-mindmap:not([static]),et-writing,et-translate,et-tick-list,
#        et-tick-blank,et-checking,et-camera:not(et-media et-camera),et-media,
#        et-multi-noinput"
# 旧版只认 4 种（blank/tof/choice/select），视听说课里的 recorder / follow-me /
# talk / writing / translate 全部漏掉 → interactions 交空数组，
# 而 progress 却写 1.00、scaled 写 100/900，服务端一重算就是矛盾的账。
#
# 每种元素的标签名、是否参与进度、是否有正确答案、题型映射：
#   kind    : 用于 SCORM type
#   needs   : 是否需要正确答案才能作答（没有 key/g 的元素算"非计分/无键"）
#   progress: 是否计入 progressTotal（[noprogress] 的不计）
_SCO_ELEMENTS = [
    # (正则标签,          scorm类型,      进度, 说明)
    ('et-blank',         'fill-in',      True),   # 填空（含 notscored 变体）
    ('et-multi-blank',   'fill-in',      True),   # 多空填空
    ('et-choice',        'choice',       True),   # 单选/多选
    ('et-select',        'choice',       True),   # 下拉选择
    ('et-tof',           'true-false',   True),   # 判断
    ('et-recorder',      'performance',  True),   # 录音
    ('et-follow-me',     'performance',  True),   # 跟读
    ('et-talk',          'performance',  True),   # 口语表达
    ('et-score-table',   'performance',  True),   # 评分表
    ('et-crossword',     'performance',  True),   # 填字
    ('et-tick-list',     'choice',       True),   # 勾选列表
    ('et-tick-blank',    'fill-in',      True),   # 勾选填空
    ('et-matching',      'matching',     True),   # 匹配
    ('et-sort',          'sequencing',   True),   # 排序
    ('et-mindmap',       'performance',  True),   # 思维导图
    ('et-writing',       'essay',        True),   # 写作
    ('et-translate',     'essay',        True),   # 翻译
    ('et-checking',      'performance',  True),   # 检查项
    ('et-camera',        'performance',  True),   # 拍照
    ('et-media',         'performance',  True),   # 媒体
    ('et-multi-noinput', 'performance',  True),   # 无输入多选
]

# 这些标签会被更"具体"的标签包含，解析时要排除（对应官方 :not(...) 语义）
_ELEMENT_EXCLUDE = {
    'et-blank': ('et-multi-blank', 'et-tick-blank'),
    'et-recorder': ('et-media',),
    'et-camera': ('et-media',),
}


def _attr(attrs, name):
    """从属性串里取某个布尔属性是否存在（HTML 布尔属性写法）。"""
    return re.search(r'(?:^|\s)' + re.escape(name) + r'(?:\s|=|$|["\'])', attrs or '') is not None


def _attr_val(attrs, name):
    m = re.search(re.escape(name) + r'\s*=\s*"([^"]*)"', attrs or '')
    if m:
        return m.group(1)
    m = re.search(re.escape(name) + r"\s*=\s*'([^']*)'", attrs or '')
    return m.group(1) if m else None


def parse_sco(html):
    """解析 SCO 课件：返回 {'elements': [...], 'item_isscored': bool|None, 'has_checking': bool}。

    `item_isscored` 对齐官方 `b = angular.isDefined(e.attr("isscored"))`（et-item 上的属性）。
    `has_checking` 对应官方的 et-checking 特例分支（存在即 100ms 后自动完成）。
    """
    if not html:
        return {'elements': [], 'item_isscored': None, 'has_checking': False}

    segments = []
    item_iter = list(re.finditer(r'<et-item\b([^>]*)>', html, re.DOTALL))
    item_isscored = None
    if item_iter:
        for n, m in enumerate(item_iter):
            attrs_i = m.group(1) or ''
            # 只要有一个 et-item 标了 isscored，整个 SCO 就按计分处理（官方按 item 逐个判，
            # 但我们提交的是 SCO 级 CMIData，取"存在即计分"更保守）
            if _attr(attrs_i, 'isscored'):
                item_isscored = True
            elif item_isscored is None:
                item_isscored = False
            start = m.end()
            end = item_iter[n + 1].start() if n + 1 < len(item_iter) else len(html)
            segments.append((_attr_val(attrs_i, 'uuid'), html[start:end]))
    else:
        segments.append((None, html))

    found = []
    has_checking = False
    for uuid, seg in segments:
        for tag, _kind, _prog in _SCO_ELEMENTS:
            skip = _ELEMENT_EXCLUDE.get(tag, ())
            pat = r'<' + tag + r'\b([^>]*)>(.*?)</' + tag + r'>'
            for m in re.finditer(pat, seg, re.DOTALL):
                attrs, body = m.group(1) or '', m.group(2) or ''
                if tag == 'et-checking':
                    has_checking = True
                if skip:
                    if any(body.lstrip().startswith('<' + s) or
                           re.search(r'<(' + '|'.join(skip) + r')\b', body) for s in skip):
                        continue
                found.append((uuid, m.start(), tag, attrs, body))

    found.sort(key=lambda x: x[1])

    elements = []
    for i, (uuid, _pos, tag, attrs, body) in enumerate(found):
        kind = next(k for t, k, _p in _SCO_ELEMENTS if t == tag)
        has_key = _attr_val(attrs, 'key') is not None or _attr(attrs, 'g')
        notscored = _attr(attrs, 'notscored')
        in_progress = not _attr(attrs, 'noprogress')

        answer = _attr_val(attrs, 'key')
        if answer is None and tag == 'et-blank':
            answer = unescape(re.sub(r'<[^>]+>', '', body)).strip()
        if answer is None:
            answer = _attr_val(attrs, 'g') or ''

        elements.append({
            'tag': tag,
            'kind': kind,
            'answer': answer,
            'scored': bool(has_key and not notscored),
            'notscored': bool(notscored),
            'progress': in_progress,
            'uuid': uuid,
            'index': i,
            'has_key': bool(has_key),
        })
    return {'elements': elements, 'item_isscored': item_isscored,
            'has_checking': has_checking}


def parse_sco_questions(html):
    """兼容旧调用：只要元素列表。

    ★ 这个函数决定 interactions 条数。旧版只认 4 种标签 → 交空数组，
      是"账算不出来"的根因（见 docs/ROOTCAUSE_rollback.md §2.3）。
    """
    return parse_sco(html)['elements']


# ── 提交前题型闸门（v4.7.4）────────────────────────────────
# 旧版只要“页面里解析到元素”就会逐个生成 interaction；没答案时用 ' ' 占位。
# 录音/写作等主观题没有可自动提交的答案，占位数据会被平台算成“作答但 0 分”。
#
# 规则：
#   · 仅客观题（有真实答案）才允许生成 interaction；
#   · 录音/写作/口语/翻译等主观题 → 整节标记“需人工”，不发送任何 SCO 写请求；
#   · 客观题缺少答案 → 整节拒绝，绝不补空格；
#   · 纯媒体/检查项等被动元素不当作题目，也不为它们生成占位 interaction。
_AUTO_ANSWER_KINDS = frozenset({
    'fill-in', 'choice', 'true-false', 'matching', 'sequencing',
})
_PASSIVE_SCO_TAGS = frozenset({'et-media', 'et-checking'})
_MANUAL_SCO_TAGS = frozenset({
    'et-recorder', 'et-follow-me', 'et-talk', 'et-writing', 'et-translate',
    'et-camera', 'et-score-table', 'et-mindmap', 'et-crossword',
    'et-multi-noinput',
    # pagecontrol 归一化后的 tag
    'record', 'mmd', 'writing',
})
_MANUAL_TAG_LABELS = {
    'et-recorder': '录音',
    'et-follow-me': '跟读录音',
    'et-talk': '口语录音',
    'et-writing': '写作',
    'et-translate': '翻译/写作',
    'et-camera': '拍照',
    'et-score-table': '评分表',
    'et-mindmap': '思维导图',
    'et-crossword': '填字',
    'et-multi-noinput': '无输入交互',
    'record': '录音',
    'mmd': '人机对话',
    'writing': '写作',
}


def _element_label(q):
    """给日志/自检用的可读题型标签。"""
    tag = str((q or {}).get('tag') or (q or {}).get('kind') or '未知')
    return _MANUAL_TAG_LABELS.get(tag, tag)


def _answer_text(q):
    """取可用于提交的真实答案；纯空白不算答案（禁止再生成 ' ' 占位）。"""
    ans = (q or {}).get('answer')
    if ans is None:
        return ''
    if isinstance(ans, (list, tuple)):
        ans = ''.join(str(x) for x in ans)
    if not isinstance(ans, str):
        ans = str(ans)
    return ans if ans.strip() else ''


def classify_submission_elements(elements):
    """把 parse_sco 的元素分成可自动提交/需人工/缺答案/被动忽略四类。

    返回 dict：
      questions      : 可合法生成 interaction 的客观题（均有非空真实答案）
      manual         : 需人工完成的题型标签（如 录音/写作）
      missing_answer : 客观题但答案缺失/为空的题型标签
      skipped        : 被动元素或显式 notscored 的无答案元素
    """
    out = {'questions': [], 'manual': [], 'missing_answer': [],
           'skipped': [], 'manual_labels': []}
    for q in elements or []:
        tag = str((q or {}).get('tag') or '')
        kind = str((q or {}).get('kind') or '')
        if tag in _PASSIVE_SCO_TAGS:
            out['skipped'].append(tag or kind or 'passive')
            continue
        # 主观题/非客观 kind 一律不自动作答，即使带了奇怪的 key 也不冒险
        if tag in _MANUAL_SCO_TAGS or kind not in _AUTO_ANSWER_KINDS:
            out['manual'].append(tag or kind or 'manual')
            continue
        ans = _answer_text(q)
        if not ans:
            # 显式 notscored 的无答案元素允许忽略；未标注的客观题缺答案必须拒绝整节
            if q.get('notscored'):
                out['skipped'].append(tag or kind)
            else:
                out['missing_answer'].append(tag or kind)
            continue
        out['questions'].append(q)
    out['manual_labels'] = sorted(set(_MANUAL_TAG_LABELS.get(t, t)
                                      for t in out['manual']))
    return out


def _normalize_pagecontrol_questions(raw_questions):
    """把 jp_engine.parse_questions 的结果分成可提交/需人工/缺答案三类。"""
    out = {'questions': [], 'manual': [], 'missing_answer': [],
           'skipped': [], 'manual_labels': []}
    for q in raw_questions or []:
        ctype = str((q or {}).get('type') or '')
        qid = (q or {}).get('id') or '?'
        if ctype in _MANUAL_SCO_TAGS or ctype not in (
                'filling', 'fillinglong', 'choice', 'multichoice', 'tf'):
            if ctype in _MANUAL_SCO_TAGS:
                out['manual'].append(ctype)
            else:
                out['manual'].append(ctype or 'unknown')
            continue
        ans = _answer_text({'answer': q.get('answer')})
        if not ans:
            out['missing_answer'].append(f'{ctype}:{qid}')
            continue
        out['questions'].append({
            'tag': ctype,
            'kind': ('fill-in' if ctype in ('filling', 'fillinglong') else
                     ('true-false' if ctype == 'tf' else 'choice')),
            'answer': ans,
            'scored': True,
            'progress': True,
            'id': q.get('id'),
        })
    out['manual_labels'] = sorted(set(_MANUAL_TAG_LABELS.get(t, t)
                                      for t in out['manual']))
    return out


def _interaction_id(q):
    """官方 interaction id 格式：`u{uuid}_{et-index}`（sco_main.js）。

    没有 uuid（课件不是 et-item 结构）时，退回 `u{15位数字}_{序号}` 形状，
    但绝不使用 `interaction_0` 这类课程包里不存在的名字——那是最直接的伪造痕迹。
    """
    uuid = q.get('uuid')
    idx = int(q.get('index') or 0)
    if uuid:
        return f'u{uuid}_{idx}'
    # 用元素本身的位置信息造一个稳定、形状合法的 id
    seed = abs(hash((q.get('tag'), q.get('answer'), idx))) % (10 ** 15)
    return f'u{seed:015d}_{idx}'


def _guess_wrong_response(q, i):
    """给"答错"造一个形状合法的错误作答（不能是 wrong_answer_3 这种编译产物）。"""
    kind = q.get('kind')
    ans = (q.get('answer') or '').strip()
    if kind == 'true-false':
        return 'false' if ans.lower() in ('t', 'true', '1') else 'true'
    if kind == 'choice':
        # 课件 key 常是 "A" / "AB" / 逗号分隔，尽量换成另一个合法选项
        if ans and ans.upper() in 'ABCDE':
            return 'B' if ans.upper() == 'A' else 'A'
        return 'A' if ans != 'A' else 'B'
    if kind in ('matching', 'sequencing'):
        return ans[:1] and (ans[1:] or ans[:1]) or ''
    if kind == 'fill-in':
        # 填空答错：给一个同长度的错误串，保持形态像人写的
        return (ans[::-1] if len(ans) > 1 else (ans.lower() if ans.isupper() else ans.upper())) or ''
    return ''


def generate_interactions(questions, crate):
    """按官方公式生成 interactions + [INTERACTIONINFO]。

    ★ 返回 (interactions_json, interactions_info, stats)
      stats = {"total": 元素总数, "progress_total": 计入进度的元素数,
               "scored": 计分元素数, "correct": 答对数,
               "progress": progress_measure 字符串,
               "completion": completion_status, "scaled": "0~100 整数"}

    官方公式（sco_main.js，逐字对照）：
      progress_measure = 已完成元素数 / progressTotal
      scaled           = round(得分 / 权重和 * 100)        # 值域必然 0~100
      completion_status= (c==1) ? "completed" : (c>0 ? "incomplete" : "not_attempted")

    旧版写死 progress="1.00" + scaled=crate(可到 900) + interactions=[]，
    三者互相矛盾——这就是平台"账算不出来→判异常"的根因。
    """
    interactions_json = []
    interactions_info_parts = []

    # 只为正客观题 + 有真实答案的元素生成 interaction。
    # 任何无答案主观题/录音/写作/被动元素都不会产生占位（哪怕直接调用本函数）。
    _classified = classify_submission_elements(questions)
    items = _classified['questions']
    total = len(items)
    skipped = len(questions or []) - total
    progress_total = sum(1 for q in items if q.get('progress', True))
    if progress_total <= 0:
        progress_total = total
    if progress_total <= 0:
        progress_total = 1

    correct = 0
    scored_n = 0
    completed_n = 0
    weight_sum = 0

    for q in items:
        i = len(interactions_json)  # 输出数组下标，[INTERACTIONINFO] 必须与之一一对应
        scored = bool(q.get('scored'))
        ans = _answer_text(q)
        # 仅计分元素参与正确率；非计分元素如实提交答案、result=neutral
        if scored:
            is_correct = random.random() * 100 < crate
            if is_correct:
                learner_response = ans
                result = 'correct'
            else:
                learner_response = _guess_wrong_response(q, i)
                result = 'wrong'
        else:
            learner_response = ans
            result = 'neutral'

        # ★ 绝不允许空白占位进入 interaction（空白作答会被平台算作“答错 0 分”）
        learner_response = ('' if learner_response is None
                            else str(learner_response))
        if not learner_response.strip():
            skipped += 1
            continue

        if scored:
            scored_n += 1
            weight_sum += 1
            if result == 'correct':
                correct += 1
        if q.get('progress', True):
            completed_n += 1

        iid = _interaction_id(q)
        scorm_obj = {
            'id': iid,
            'type': q.get('kind') or 'choice',
            'learner_response': learner_response,
            'result': result,
            'weighting': '1',
        }
        if ans:
            scorm_obj['correct_responses'] = [{'pattern': ans}]
        interactions_json.append(scorm_obj)

        # [INTERACTIONINFO]：编号[]isShared[]isDifficult[]escape(答案)[]批阅结果
        interactions_info_parts.append(
            f'{i}[]false[]false[]{_js_escape(learner_response)}[]{result}'
        )

    # ── 派生三个结构性字段（不是拍脑袋填的）──
    ratio = completed_n / float(progress_total)
    if ratio >= 0.999:
        progress_str, completion = '1', 'completed'
    elif ratio > 0:
        progress_str = str(int(ratio)) if float(ratio).is_integer() else f'{ratio:.2f}'
        completion = 'incomplete'
    else:
        progress_str, completion = '0', 'not_attempted'

    scaled = int(round(correct / float(weight_sum) * 100)) if weight_sum > 0 else 0
    scaled = max(0, min(100, scaled))
    raw = scaled

    interactions_info = '$$'.join(interactions_info_parts)
    stats = {
        'total': total,
        'skipped': skipped,
        'progress_total': progress_total,
        'scored': scored_n,
        'correct': correct,
        'progress': progress_str,
        'completion': completion,
        'scaled': str(scaled),
        'raw': str(raw),
    }
    return interactions_json, interactions_info, stats


# ── 写作题（pagecontrol writing）官方 AI 批阅链路 v4.7.5 ─────────────
# 依据（已抓取真实课件与官方脚本核对）：
#   * 课件控件：<div data-controltype="writing" data-id="writing1"
#                    data-agent="qwen_cet4" data-question="..." ...>
#   * 官方 lms.js / studycourse.html：submitessay → getessayresultdetail
#   * 官方 adlcontrols_app.js 的 wm_func：
#       qwen_cet4 取 Math.round(overview.score) 写入 cmi.score.scaled/raw，
#       completion_status=completed；interaction 为 writing1 / long_fill_in。
# 只写入平台真实批阅返回的分数，不猜分、不伪造 0 分占位。
_WRITING_ESSAY_UNIVERSITY_EMAIL = """Subject: My First Weeks at University

Dear Mom and Dad,

Thank you for your email. I am sorry I have not written sooner; the first ten days here have been busy, but I am happy to tell you that I am settling in well.

I have already made some new friends. My roommate, Lin, is from Nanjing, and we get along very well. We usually have breakfast together and study in the library in the evening. I also joined the badminton club, where I met several students who share my interest in sports. Everyone has been friendly, so I do not feel lonely.

As for my courses, I have chosen Academic English, Introduction to British and American Literature, and Fundamentals of Computer Science. The teachers are patient and explain difficult points clearly. Academic English is the most challenging course for me, but I record the new words and review them every day. I have also learned to plan my time so that I can finish my assignments without staying up late.

Life at university is different from home, but I can look after myself now. The food in the dining hall is quite good, and I have learned to wash my clothes and manage my monthly budget. Please do not worry about me. I am looking forward to your visit and to seeing our aunt with you. Give my love to everyone at home, and I will write again soon.

Yours lovingly,
Li Hua"""


def parse_pagecontrol_writing(html):
    """提取 pagecontrol 课件里的 writing 控件（只读解析，不改 jp_engine）。

    真实课件样例（cid=4395 / m-1-2-27）：
      <div data-controltype="writing" data-score="10"
           data-id="writing1" data-writingmarkingcount="3"
           data-writingmarkingid="lastwritingmarking"
           data-agent="qwen_cet4" data-question="Suppose ...">
    """
    controls = []
    if not html:
        return controls
    for m in re.finditer(r'<([a-zA-Z][\w:-]*)\b([^>]*)>', html, re.DOTALL):
        attrs = m.group(2) or ''
        if (_attr_val(attrs, 'data-controltype') or '').strip().lower() != 'writing':
            continue
        q = _attr_val(attrs, 'data-question') or ''
        q = unescape(re.sub(r'<[^>]+>', ' ', q)).strip()
        if not q:
            continue
        try:
            mcount = int(_attr_val(attrs, 'data-writingmarkingcount') or 0)
        except (TypeError, ValueError):
            mcount = 0
        controls.append({
            'tag': 'writing',
            'id': _attr_val(attrs, 'data-id') or 'writing%d' % (len(controls) + 1),
            'question': q,
            'agent': _attr_val(attrs, 'data-agent') or 'quanjing',
            'marking_count': mcount,
            'marking_id': _attr_val(attrs, 'data-writingmarkingid') or 'lastwritingmarking',
            'score': _attr_val(attrs, 'data-score') or '',
        })
    return controls


def generate_writing_essay(question, control=None):
    """为写作题生成可直接交给平台 AI 批阅的原创英文正文。

    对当前实测题型（给父母回信谈大学生活）使用固定高质量范文；其他写作题
    走结构化兜底，至少提交真实英文正文，而不是空格占位。若调用方传入自定义
    正文（welearn_curriculum_submit(..., writing_essay=...) 或 repair 的 essay），
    会优先使用自定义正文。
    """
    q = str(question or '').lower()
    if (('parents' in q and 'email' in q)
            and ('university' in q or 'college' in q)
            and ('friend' in q or 'friends' in q or 'studies' in q or 'courses' in q)):
        return _WRITING_ESSAY_UNIVERSITY_EMAIL
    if ('email' in q or 'letter' in q) and ('write' in q):
        return (
            "Subject: Sharing My Recent Experience\n\n"
            "Dear Friend,\n\n"
            "I hope this message finds you well. I am writing to tell you about my recent "
            "experience and to share some thoughts that I believe are worth discussing.\n\n"
            "To begin with, I have been trying to make good use of my time every day. "
            "I have learned that clear goals and careful planning can make a difficult task "
            "much easier. When I meet a problem, I usually write down the key points first "
            "and then deal with them one by one. This habit has helped me stay calm and "
            "improve my work.\n\n"
            "In addition, I have come to understand the importance of communication. "
            "Talking with teachers and classmates has given me new ideas and encouraged me "
            "to look at things from different angles. I am also trying to be more independent, "
            "because taking responsibility for my own choices is an important part of growing up.\n\n"
            "In conclusion, this experience has taught me a lot and made me more confident. "
            "I will keep working hard and make steady progress. I look forward to hearing "
            "from you soon.\n\n"
            "Yours sincerely,\nLi Hua"
        )
    return (
        "The topic presented in this writing task deserves careful thought. In my view, "
        "it is closely connected with the choices we make in daily life and with the way "
        "we deal with challenges.\n\n"
        "First of all, a clear understanding of the situation is necessary. When we know "
        "what we want to achieve and what difficulties we may face, we can make a more "
        "reasonable plan. Patience and careful preparation are often more useful than "
        "hurried decisions, because they allow us to notice details and correct mistakes.\n\n"
        "Secondly, action matters as much as ideas. Setting small and realistic goals "
        "helps us turn a plan into practice. If we meet failure, we should learn from it "
        "instead of giving up. In this process, we can also ask teachers and friends for "
        "advice, since communication gives us new perspectives and support.\n\n"
        "In conclusion, the key lies in clear thinking, persistent effort and an open mind. "
        "By taking one step at a time, we can make real progress and become more confident "
        "in facing similar situations in the future."
    )


def _js_round_int(v):
    """模拟 JavaScript Math.round（非负数四舍五入，.5 进位）。"""
    x = float(v)
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def welearn_writing_submit_essay(session, cid, scoid, control, essay, index=0,
                                 referer=None, timeout=45):
    """官方 SubmitEssayMarking：提交正文，返回 emp_eid。"""
    if not isinstance(essay, str) or not essay.strip():
        return {'ok': False, 'error': '作文正文为空，拒绝提交', 'emp_eid': '', 'eguid': ''}
    agent = control.get('agent') or 'quanjing'
    question = control.get('question') or ''
    eguid = '%s_%s_%d' % (cid, scoid, int(index))
    ref = referer or ('https://welearn.sflep.com/Student/StudyCourse.aspx'
                      '?cid=%s&sco=%s' % (cid, scoid))
    data = {
        'action': 'submitessay',
        'essay': _js_escape(essay),
        'agent': agent,
        'question': _js_escape(question),
        'eguid': eguid,
        'nocache': random.random(),
    }
    try:
        resp = session.post(AJAX_SCO_URL, data=data, headers=_build_headers(ref),
                            timeout=timeout)
        body = _text(resp)
    except Exception as e:
        return {'ok': False, 'emp_eid': '', 'eguid': eguid, 'agent': agent,
                'error': 'submitessay 请求异常：%s: %s' % (type(e).__name__, e)}
    j = _last_json(body)
    emp = j.get('emp_eid')
    if str(j.get('ret')) == '0' and emp not in (None, ''):
        return {'ok': True, 'emp_eid': str(emp), 'eguid': eguid, 'agent': agent,
                'raw': body[:500]}
    return {'ok': False, 'emp_eid': '', 'eguid': eguid, 'agent': agent,
            'error': 'submitessay 失败：ret=%s %s' % (
                j.get('ret'), (j.get('msg') or j.get('info') or body[:160]))}


def welearn_writing_wait_result(session, emp_eid, agent, referer=None, timeout=120,
                                poll_interval=2.0, stop_check=None):
    """官方 GetEssayMarkingResultDetail：轮询 AI 批阅直到 status=2。

    实测 status=1 表示仍在批阅中（约 8~10 秒后变 2），不是终态；0/-1 也按未完成处理。
    status=3 是官方定义的批阅错误，按失败返回，绝不当成 0 分写入。
    """
    started = time.time()
    deadline = started + max(1.0, float(timeout or 120))
    last_status = ''
    last_note = ''
    ref = referer or 'https://welearn.sflep.com/student/StudyCourse.aspx'
    while True:
        if stop_check and stop_check():
            return {'ok': False, 'emp_eid': emp_eid, 'error': '用户停止'}
        try:
            resp = session.post(
                AJAX_SCO_URL,
                data={'action': 'getessayresultdetail', 'emp_eid': emp_eid,
                      'agent': agent, 'nocache': random.random()},
                headers=_build_headers(ref), timeout=30)
            j = _last_json(_text(resp))
        except Exception as e:
            last_note = '%s: %s' % (type(e).__name__, e)
            j = None
        if isinstance(j, dict):
            status = str(j.get('status', '')).strip()
            last_status = status
            if status == '2':
                raw_detail = j.get('detail') or ''
                try:
                    decoded = unquote(raw_detail) if isinstance(raw_detail, str) else str(raw_detail)
                    detail = json.loads(decoded)
                    overview = detail.get('overview') if isinstance(detail, dict) else None
                    score_raw = overview.get('score') if isinstance(overview, dict) else None
                    if score_raw is None or score_raw == '':
                        raise ValueError('overview.score 缺失')
                    score_f = float(score_raw)
                    if score_f < 0:
                        raise ValueError('overview.score 为负数')
                    score_int = _clamp(_js_round_int(score_f), 0, 100)
                    remark = str(overview.get('description') or '')
                    # 对齐 wm_func：detail 里同时有 emp_eid 与 similarity 时按雷同处理
                    if detail.get('emp_eid') is not None and detail.get('similarity') is not None:
                        score_int = 0
                        remark = '检测到作文与其他作文雷同，平台判 0 分。'
                    return {
                        'ok': True,
                        'emp_eid': str(emp_eid),
                        'agent': agent,
                        'score': score_int,
                        'score_float': score_f,
                        'remark': remark,
                        'detail': detail,
                        'status': '2',
                        'elapsed': round(time.time() - started, 1),
                    }
                except Exception as e:
                    last_note = '批阅结果解析失败：%s: %s' % (type(e).__name__, e)
            elif status == '3':
                return {'ok': False, 'emp_eid': emp_eid,
                        'error': 'AI 批阅返回批阅错误（status=3），未写入 0 分'}
            elif status in ('0', '1', '-1', ''):
                pass
            else:
                last_note = '未知批阅状态：%s' % status
        if time.time() >= deadline:
            msg = '等待 AI 批阅超时（%ss，最后状态=%s）' % (int(timeout or 120), last_status or '?')
            if last_note:
                msg += '：' + last_note
            return {'ok': False, 'emp_eid': emp_eid, 'error': msg}
        time.sleep(min(max(0.2, poll_interval), max(0.1, deadline - time.time())))


def build_writing_submission_fields(control, essay, emp_eid, score, remark, scoid):
    """构造官方形状的 writing_marking / cci.submit.info / cci.other.info。"""
    score_int = _clamp(int(score), 0, 100)
    wid = control.get('id') or 'writing1'
    agent = control.get('agent') or 'quanjing'
    marking_id = control.get('marking_id') or 'lastwritingmarking'
    wm = {
        'question': control.get('question') or '',
        'agent': agent,
        'learner_response': essay,
        'emp_eid': int(emp_eid) if str(emp_eid).isdigit() else emp_eid,
    }
    info_html = ('<div style="padding: 1rem"><b>Score: %d</b>'
                 '<div class="p">%s</div></div>' % (score_int, remark or ''))
    other_info = json.dumps({'id': marking_id, 'values': [info_html], 'index': 1},
                            ensure_ascii=False)
    submit_info = json.dumps([{
        'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime()),
        'id': '%s|%s' % (scoid, wid),
        'values': [1, 1, 0, 100, 0],
        's': True,
        'isapp': False,
    }], ensure_ascii=False)
    interaction = {
        'id': wid,
        'type': 'long_fill_in',
        'weighting': '1',
        'learner_response': essay,
        'result': 'correct',
    }
    interaction_info = '0[]false[]false[]%s[]correct' % _js_escape(essay)
    return {
        'score': score_int,
        'interaction': interaction,
        'interaction_info': interaction_info,
        'cci_service_writing_marking': [wm],
        'cci_submit': {'info': submit_info},
        'cci_other': {'info': other_info},
        'info_html': info_html,
        'success_status': 'passed' if score_int >= 60 else 'failed',
    }


def _reading_writing_marking_list(cci):
    wm = ((cci or {}).get('service') or {}).get('writing_marking')
    if isinstance(wm, list):
        return list(wm)
    if isinstance(wm, dict):
        # 服务端也可能把数字 key 对象返回成 dict
        try:
            return [wm[k] for k in sorted(wm.keys(), key=lambda x: (not str(x).isdigit(), int(x) if str(x).isdigit() else str(x)))]
        except Exception:
            return list(wm.values())
    return []


def _read_sco_cmi_full(session, cid, uid, scoid, referer=None):
    """读取完整 cmi/cci（与 getscoinfo_v7 同源），返回 (inner_dict|None, outer_json)。"""
    ref = referer or 'https://welearn.sflep.com/Student/StudyCourse.aspx'
    resp = session.post(AJAX_SCO_URL, data={
        'action': 'getscoinfo_v7', 'cid': cid, 'uid': uid, 'scoid': scoid,
        'nocache': random.random(),
    }, headers=_build_headers(ref), timeout=25)
    outer = _last_json(_text(resp))
    comment = outer.get('comment')
    inner = comment
    if isinstance(comment, str):
        try:
            inner = json.loads(comment)
        except ValueError:
            inner = None
    if not isinstance(inner, dict) or not isinstance(inner.get('cmi'), dict):
        return None, outer
    return inner, outer


def welearn_repair_writing_lesson(session, cid, uid, classid, unitidx, scoid,
                                  essay=None, result_timeout=120, log_cb=None):
    """修复已完成但写作 0 分的小节：真实提交作文 → 官方 AI 批阅 → 落库并回读验证。

    只支持纯 writing 单控件小节（当前实测的 m-1-2-27 就是这种）。
    已拿到有效分数（>=60）则跳过，避免重复消耗批阅次数；已提交过且带 emp_eid
    的未完成批阅会优先复用原批阅任务，不重复 submitessay。
    """
    def _log(msg):
        if log_cb:
            try:
                log_cb(msg)
            except Exception:
                pass

    referer = ('https://welearn.sflep.com/Student/StudyCourse.aspx'
               '?cid=%s&classid=%s&sco=%s' % (cid, classid, scoid))
    out = {'ok': False, 'scoid': scoid, 'old_score': None, 'score': None,
           'emp_eid': '', 'skipped': False, 'error': '', 'verified_cmi': False,
           'verified_list': None}
    try:
        inner, _outer = _read_sco_cmi_full(session, cid, uid, scoid, referer)
        if inner is None:
            out['error'] = '读取平台 cmi/cci 失败，无法确认当前写作状态'
            return out
        old_cmi = inner.get('cmi') or {}
        old_cci = inner.get('cci') or {}
        old_score_s = str((old_cmi.get('score') or {}).get('scaled', '') or '').strip()
        try:
            out['old_score'] = _js_round_int(float(old_score_s)) if old_score_s != '' else None
        except ValueError:
            out['old_score'] = None
        old_wm = _reading_writing_marking_list(old_cci)
        if out['old_score'] is not None and out['old_score'] >= 60 and old_wm:
            out.update({'ok': True, 'skipped': True, 'score': out['old_score'],
                        'reason': '该节写作分数已有效（%s），跳过以免重复提交' % out['old_score']})
            return out

        # 抓课件并校验是纯写作单控件
        template_url, err = welearn_get_sco_addr(session, cid, scoid)
        if not template_url:
            out['error'] = '拿不到课件地址：%s' % (err or '未知')
            return out
        html, ferr = _fetch_sco_template_detail(session, template_url)
        if not html:
            out['error'] = ferr or '课件抓取失败'
            return out
        controls = parse_pagecontrol_writing(html)
        if len(controls) != 1:
            out['error'] = '此节解析到 %d 个 writing 控件，当前仅支持单写作控件' % len(controls)
            return out
        try:
            import jp_engine as _JP
            others = [q for q in _JP.parse_questions(html)
                      if str((q or {}).get('type') or '') != 'writing']
        except Exception:
            others = []
        if others:
            out['error'] = '此节含写作以外的题型，拒绝覆盖原有作答记录'
            return out
        control = controls[0]
        out['control_id'] = control.get('id')
        out['agent'] = control.get('agent')

        essay_text = essay if isinstance(essay, str) and essay.strip() else generate_writing_essay(
            control.get('question'), control)
        emp_eid = ''
        agent = control.get('agent') or 'quanjing'
        # 已提交且拿到 emp_eid 的，复用原任务；否则新提交一次
        for wm in old_wm:
            if isinstance(wm, dict) and wm.get('emp_eid') and str(wm.get('learner_response') or '').strip():
                emp_eid = str(wm.get('emp_eid'))
                essay_text = str(wm.get('learner_response'))
                agent = str(wm.get('agent') or agent)
                _log('复用已有批阅任务 emp_eid=%s' % emp_eid)
                break
        if not emp_eid:
            _log('提交作文给官方 AI 批阅（agent=%s，%d 词）' % (agent, len(essay_text.split())))
            sub = welearn_writing_submit_essay(session, cid, scoid, control, essay_text,
                                               index=len(old_wm), referer=referer)
            if not sub.get('ok'):
                out['error'] = sub.get('error') or 'submitessay 失败'
                return out
            emp_eid = sub['emp_eid']
        out['emp_eid'] = emp_eid
        _log('等待 AI 批阅（emp_eid=%s）…' % emp_eid)
        res = welearn_writing_wait_result(session, emp_eid, agent, referer=referer,
                                          timeout=result_timeout)
        if not res.get('ok'):
            out['error'] = res.get('error') or 'AI 批阅失败'
            return out
        score = int(res['score'])
        out['score'] = score
        out['score_float'] = res.get('score_float')
        out['elapsed_wait'] = res.get('elapsed')
        _log('AI 批阅返回 %.2f → 平台取整 %d' % (float(res.get('score_float') or score), score))

        fields = build_writing_submission_fields(control, essay_text, emp_eid, score,
                                                 res.get('remark') or '', scoid)
        try:
            sess_time = int(float(old_cmi.get('session_time') or 0))
        except (TypeError, ValueError):
            sess_time = 0
        try:
            total_time = int(float(old_cmi.get('total_time') or 0))
        except (TypeError, ValueError):
            total_time = 0
        data_obj = {
            'cmi': {
                'completion_status': 'completed',
                'interactions': [fields['interaction']],
                'launch_data': '',
                'location': '',
                'exit': '',
                'progress_measure': '1',
                'score': {'scaled': str(score), 'raw': str(score)},
                'session_time': str(sess_time),
                'success_status': fields['success_status'],
                'total_time': str(total_time),
                'mode': 'normal',
            },
            'adl': {'data': []},
            'cci': {
                'data': [],
                'service': {
                    'dictionary': {'headword': '', 'short_cuts': ''},
                    'new_words': [],
                    'notes': [],
                    'writing_marking': fields['cci_service_writing_marking'],
                    'record': {'files': []},
                    'play': {'offline_media_id': ''},
                },
                'retry_count': '0',
                'submit_time': str(int(time.time() * 1000)),
                'submit': fields['cci_submit'],
                'other': fields['cci_other'],
            },
        }
        full_data = json.dumps(data_obj, ensure_ascii=False)
        full_data += '[INTERACTIONINFO]' + fields['interaction_info']
        resp1 = session.post(AJAX_SCO_URL, data={
            'action': 'setscoinfo', 'cid': cid, 'scoid': scoid, 'uid': uid,
            'tid': '-1', 'data': full_data, 'isend': 'false',
        }, headers=_build_headers(referer), timeout=30)
        if '"ret":0' not in _text(resp1):
            out['error'] = 'setscoinfo 未接受：%s' % _text(resp1)[:200]
            return out
        time.sleep(_rand_delay(0.3, 0.5))
        save_data = {
            'action': 'savescoinfo160928', 'cid': cid, 'scoid': scoid, 'uid': uid,
            'tid': '-1', 'progress': '100', 'crate': str(score),
            'status': 'unknown', 'cstatus': 'completed', 'trycount': '0',
            'session_time': str(sess_time), 'total_time': str(total_time),
            'endcaltime': 'true', 'nocache': random.random(),
        }
        resp2 = session.post(AJAX_SCO_URL, data=save_data,
                             headers=_build_headers(referer), timeout=30)
        save_text = _text(resp2)
        if '"ret":0' not in save_text:
            out['error'] = 'savescoinfo160928 未接受：%s' % save_text[:200]
            return out
        if str(_last_json(save_text).get('isAutoCommit', '')).lower() == 'true':
            resp3 = session.post(AJAX_SCO_URL, data={
                'action': 'setscoinfo', 'cid': cid, 'scoid': scoid, 'uid': uid,
                'tid': '-1', 'data': full_data, 'isend': 'true',
            }, headers=_build_headers(referer), timeout=30)
            resp4 = session.post(AJAX_SCO_URL, data=save_data,
                                 headers=_build_headers(referer), timeout=30)
            out['auto_commit'] = True
            out['way3'] = '"ret":0' in _text(resp3)
            out['way4'] = '"ret":0' in _text(resp4)
        time.sleep(1.5)
        inner2, _ = _read_sco_cmi_full(session, cid, uid, scoid, referer)
        if inner2:
            cmi2 = inner2.get('cmi') or {}
            inter2 = cmi2.get('interactions') or []
            stored_score = str((cmi2.get('score') or {}).get('scaled', '') or '').strip()
            stored_ok = (stored_score != '' and _js_round_int(float(stored_score)) == score)
            inter_ok = any(
                isinstance(x, dict) and str(x.get('learner_response') or '') == essay_text
                for x in inter2)
            out['verified_cmi'] = bool(stored_ok and inter_ok)
            out['verified_cmi_score'] = stored_score
            out['verified_interactions'] = len(inter2)
        lst = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)
        if isinstance(lst, dict):
            out['verified_list'] = lst
            out['list_crate'] = lst.get('crate')
            list_ok = (str(lst.get('crate', '') or '').strip() != ''
                       and _js_round_int(float(lst.get('crate'))) == score)
        else:
            list_ok = None
        out['ok'] = bool(out['verified_cmi'] and list_ok is not False)
        if not out['ok']:
            out['error'] = ('回读校验未通过：cmi=%s list=%s' %
                            (out['verified_cmi'], '未读到' if list_ok is None else list_ok))
        welearn_end_sco(session, uid)
        return out
    except Exception as e:
        out['error'] = '%s: %s' % (type(e).__name__, e)
        return out


# ★ v4.7.5：Phase 3 —— 已有「已完成但 0 分」的录音/空格占位节清理实验
def welearn_cleanup_placeholder_lesson(session, cid, uid, classid, unitidx, scoid,
                                        dry_run=False, log_cb=None):
    """尝试清掉旧版写入的「空格占位 interaction」造成的 0 分假象（不伪造分数）。
    ⚠️ 2026-12-27 真机实验结论（m-1-2-37）：平台接受 CMI 清除并回读
    interactions=[]/scaled=""，但列表页 crate 仍保持 "0"；按判据已自动回滚。
    本函数仅保留为诊断/回归实验工具，不接入 GUI，也不作为修复手段。

    仅处理同时满足以下条件的已完成小节：
      · 列表 crate 明确为 "0"，CMI score.scaled 为 "0"，completion_status=completed；
      · interactions 非空，且每一条的 learner_response/student_response 都是空白；
      对这些旧占位数据，用官方形状重交一次：
          interactions=[]，score.scaled/raw=""，completion 仍 completed，progress 仍 1，
          保留原 session_time / total_time（不减少学时）。
      平台列表的 crate 若不再显示 0（变成 "无"/"-"/空），且完成状态/学时未受损，才算成功。
      任何一步失败或读回不符 → 立即用原始 CMI 回滚。

    dry_run=True 只读状态并返回将提交的内容，不发任何写请求。
    """
    def _log(msg):
        if log_cb:
            try:
                log_cb(msg)
            except Exception:
                pass

    def _sec(hms):
        try:
            parts = str(hms or '0').split(':')
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            if len(parts) == 2:
                return int(parts[0]) * 60 + int(parts[1])
            return int(parts[0])
        except Exception:
            return 0

    referer = ('https://welearn.sflep.com/Student/StudyCourse.aspx'
               '?cid=%s&classid=%s&sco=%s' % (cid, classid, scoid))
    out = {'ok': False, 'scoid': scoid, 'skipped': False, 'dry_run': bool(dry_run),
           'error': '', 'verified_cmi': False, 'verified_list': False,
           'rolled_back': False, 'before_cmi': None, 'before_list': None,
           'after_cmi': None, 'after_list': None}
    try:
        inner, _ = _read_sco_cmi_full(session, cid, uid, scoid, referer)
        if not isinstance(inner, dict):
            out['error'] = '读取平台 cmi/cci 失败，无法确认当前录音状态'
            return out
        out['before_cmi'] = inner
        lst0 = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)
        out['before_list'] = lst0
        cmi = inner.get('cmi') or {}
        score = cmi.get('score') or {}
        scaled = str(score.get('scaled', '') or '').strip()
        raw = str(score.get('raw', '') or '').strip()
        cstatus = str(cmi.get('completion_status', '') or '').strip()
        interactions = cmi.get('interactions') or []

        crate0 = str((lst0 or {}).get('crate', '') or '').strip()
        if not lst0 or not lst0.get('done'):
            out['error'] = '列表未显示已完成，拒绝清理'
            return out
        if crate0 != '0' and scaled != '0':
            out.update({'ok': True, 'skipped': True,
                        'reason': '列表 crate=%r / cmi scaled=%r，不是 0 分，无需清理' % (crate0, scaled)})
            return out
        if crate0 != '0' or scaled != '0':
            out['error'] = '列表 crate=%r 与 cmi scaled=%r 不一致，拒绝清理' % (crate0, scaled)
            return out
        if cstatus != 'completed':
            out['error'] = 'cmi completion_status=%r 不是 completed，拒绝清理' % cstatus
            return out
        if not interactions:
            out['error'] = 'interactions 为空但列表仍是 0 分，不是空格占位数据，不做清理'
            return out
        for it in interactions:
            if not isinstance(it, dict) or str(it.get('learner_response') or '').strip() \
                    or str(it.get('student_response') or '').strip():
                out['error'] = 'interactions 中存在真实作答内容，拒绝清理'
                return out

        try:
            old_total = int(float(cmi.get('total_time') or 0))
        except (TypeError, ValueError):
            old_total = 0
        try:
            old_session = int(float(cmi.get('session_time') or 0))
        except (TypeError, ValueError):
            old_session = 0
        before_lt = _sec(lst0.get('learntime'))

        new_inner = json.loads(json.dumps(inner, ensure_ascii=False))
        new_cmi = new_inner.setdefault('cmi', {})
        new_cmi['completion_status'] = 'completed'
        new_cmi['interactions'] = []
        new_cmi['progress_measure'] = '1'
        new_cmi['score'] = {'scaled': '', 'raw': ''}
        new_cmi['success_status'] = 'unknown'
        new_cmi['session_time'] = str(old_session)
        new_cmi['total_time'] = str(old_total)
        new_cmi['mode'] = new_cmi.get('mode') or 'normal'
        new_cmi.pop('timestamp', None)
        new_data = json.dumps(new_inner, ensure_ascii=False)
        out['planned_data'] = new_inner
        out['planned_crate'] = ''
        out['old_interactions'] = len(interactions)
        out['old_total_time'] = old_total
        out['old_session_time'] = old_session
        out['old_learntime'] = str(lst0.get('learntime') or '')
        if dry_run:
            out['ok'] = True
            out['dry_run_summary'] = {
                'scoid': scoid, 'list_crate': crate0, 'cmi_scaled': scaled,
                'interactions': len(interactions), 'total_time': old_total,
                'session_time': old_session, 'learntime': str(lst0.get('learntime') or ''),
                'planned': 'setscoinfo interactions=[] score="" + savescoinfo crate=""',
            }
            return out

        def _post_sets(data_text, isend):
            return session.post(AJAX_SCO_URL, data={
                'action': 'setscoinfo', 'cid': cid, 'scoid': scoid, 'uid': uid,
                'tid': '-1', 'data': data_text, 'isend': isend,
            }, headers=_build_headers(referer), timeout=30)

        def _post_save(crate, total, sess_time):
            return session.post(AJAX_SCO_URL, data={
                'action': 'savescoinfo160928', 'cid': cid, 'scoid': scoid, 'uid': uid,
                'tid': '-1', 'progress': '100', 'crate': crate, 'status': 'unknown',
                'cstatus': 'completed', 'trycount': '0',
                'session_time': str(sess_time), 'total_time': str(total),
                'endcaltime': 'true', 'nocache': random.random(),
            }, headers=_build_headers(referer), timeout=30)

        def _do_writes(data_text, crate, total, sess_time):
            res = {}
            r1 = _post_sets(data_text, 'false')
            res['way1_text'] = _text(r1)[:240]
            res['way1'] = '"ret":0' in res['way1_text']
            if not res['way1']:
                res['failed'] = 'setscoinfo 未接受：%s' % res['way1_text'][:200]
                return res
            time.sleep(_rand_delay(0.3, 0.5))
            r2 = _post_save(crate, total, sess_time)
            t2 = _text(r2)
            res['way2_text'] = t2[:240]
            res['way2'] = '"ret":0' in t2
            if not res['way2']:
                res['failed'] = 'savescoinfo160928 未接受：%s' % t2[:200]
                return res
            if str(_last_json(t2).get('isAutoCommit', '')).lower() == 'true':
                r3 = _post_sets(data_text, 'true')
                res['way3'] = '"ret":0' in _text(r3)
                r4 = _post_save(crate, total, sess_time)
                res['way4'] = '"ret":0' in _text(r4)
                res['auto_commit'] = True
            return res

        wres = _do_writes(new_data, '', old_total, old_session)
        out['writes'] = {k: v for k, v in wres.items() if not k.endswith('_text')}
        write_failed = wres.get('failed') or ''
        if not write_failed:
            _log('已提交清理载荷（interactions=[]、score 空、crate 空），等待平台回读…')
        else:
            _log('清理写请求未全部成功（%s），仍需回读并回滚已生效的部分…' % write_failed)
        time.sleep(1.5)
        inner2, _ = _read_sco_cmi_full(session, cid, uid, scoid, referer)
        lst1 = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)
        out['after_cmi'] = inner2
        out['after_list'] = lst1

        cmi2 = (inner2 or {}).get('cmi') or {}
        inter2 = cmi2.get('interactions') or []
        sc2 = cmi2.get('score') or {}
        sc2s = str(sc2.get('scaled', '') or '').strip()
        sc2r = str(sc2.get('raw', '') or '').strip()
        try:
            new_total = int(float(cmi2.get('total_time') or 0))
        except (TypeError, ValueError):
            new_total = -1
        blank_ok = all(isinstance(x, dict) and not str(x.get('learner_response') or '').strip()
                       and not str(x.get('student_response') or '').strip() for x in inter2)
        cmi_ok = (len(inter2) == 0 and sc2s == '' and sc2r == ''
                  and str(cmi2.get('completion_status') or '').strip() == 'completed'
                  and str(cmi2.get('progress_measure') or '').strip() == '1'
                  and new_total >= old_total)
        out['verified_cmi'] = bool(cmi_ok)
        out['after_interactions'] = len(inter2)
        out['after_scaled'] = sc2s
        out['after_total_time'] = new_total

        crate1 = str((lst1 or {}).get('crate', '') or '').strip()
        lt1 = str((lst1 or {}).get('learntime', '') or '')
        list_ok = bool(lst1 and lst1.get('done')
                       and crate1 not in ('0', )
                       and _sec(lt1) >= before_lt)
        out['verified_list'] = list_ok
        out['after_crate'] = crate1
        out['after_learntime'] = lt1
        if not write_failed and cmi_ok and list_ok:
            out['ok'] = True
            _log('清理成功：列表 crate=%r，iscomplete=%r，learntime=%r，cmi interactions=%d，scaled=%r'
                 % (crate1, (lst1 or {}).get('iscomplete'), lt1, len(inter2), sc2s))
            welearn_end_sco(session, uid)
            return out

        out['error'] = (write_failed or (
            '回读未达标：cmi_ok=%s list_ok=%s crate=%r scaled=%r total_time=%s/%s '
            'learntime=%r/%r' % (cmi_ok, list_ok, crate1, sc2s, new_total, old_total,
                                 lt1, lst0.get('learntime'))))
        _log('清理未达标，开始回滚原始 CMI…')
        old_text = json.dumps(inner, ensure_ascii=False)
        bres = _do_writes(old_text, '0', old_total, old_session)
        out['rollback_writes'] = {k: v for k, v in bres.items() if not k.endswith('_text')}
        time.sleep(1.5)
        inner3, _ = _read_sco_cmi_full(session, cid, uid, scoid, referer)
        lst3 = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)
        out['rollback_cmi'] = inner3
        out['rollback_list'] = lst3
        rb_its = ((inner3 or {}).get('cmi') or {}).get('interactions') or []
        rb_scaled = str((((inner3 or {}).get('cmi') or {}).get('score') or {}).get('scaled', '') or '').strip()
        rb_crate = str((lst3 or {}).get('crate', '') or '').strip()
        rb_total = int(float(((inner3 or {}).get('cmi') or {}).get('total_time') or 0) or 0)
        out['rolled_back'] = bool(
            not bres.get('failed')
            and len(rb_its) == len(interactions)
            and rb_scaled == '0' and rb_crate == '0'
            and rb_total == old_total and (lst3 or {}).get('done'))
        if out['rolled_back']:
            _log('已回滚到原状态（crate=0、学时 %s 不变）' % old_total)
        else:
            _log('回滚后状态与原状态不完全一致，请人工检查：%s' %
                 json.dumps({'list': lst3, 'cmi_scaled': rb_scaled, 'total_time': rb_total}, ensure_ascii=False))
        welearn_end_sco(session, uid)
        return out
    except Exception as e:
        out['error'] = '%s: %s' % (type(e).__name__, e)
        return out


# ── 工作线程 ──────────────────────────────────────────
def thread_login(app):
    """后台线程：根据登录模式执行 Cookie 或密码登录"""
    _reset_ua_profile(app.session)
    try:
        if app.login_mode == "cookie":
            app.message_queue.put({"type": "log", "text": "正在验证Cookie..."})
            success, result = welearn_validate_session(app.session, app.login_cookie)
        else:
            app.message_queue.put({"type": "log", "text": "正在使用账号密码登录..."})
            success, result = welearn_password_login(app.session, app.login_username, app.login_password)
        if success:
            app.message_queue.put({"type": "login_success", "courses": result})
        else:
            app.message_queue.put({"type": "login_fail", "error": result})
    except Exception as e:
        app.message_queue.put({"type": "login_fail", "error": f"登录异常: {e}"})


def thread_refresh_courses(app):
    """后台线程：仅刷新课程列表（已登录状态下），不走登录流程"""
    try:
        app.message_queue.put({"type": "log", "text": "正在刷新课程列表..."})
        resp = app.session.get(AJAX_AUTHCOURSE_URL + "?action=gmc",
                               headers=_build_headers('https://welearn.sflep.com/student/index.aspx'),
                               timeout=15)
        body = _text(resp)
        if '"clist":[]}' in body or '错误' in body:
            app.message_queue.put({"type": "refresh_fail", "error": "会话已过期，请重新登录"})
            return
        courses = resp.json()["clist"]
        app.message_queue.put({"type": "login_success", "courses": courses})
    except Exception as e:
        app.message_queue.put({"type": "refresh_fail", "error": str(e)})


def thread_fetch_units(app, cid):
    """后台线程：获取课程的 uid/classid、单元列表，以及整门课的小节列表（v4.5）"""
    try:
        app.message_queue.put({"type": "log", "text": "获取单元与小节信息中..."})
        uid, classid = welearn_get_course_info(app.session, cid)
        units = welearn_get_units(app.session, cid, uid)
        lessons, failed = fetch_course_lessons(app.session, cid, uid, classid, units)
        app.message_queue.put({"type": "units_loaded", "cid": cid, "uid": uid,
                               "classid": classid, "units": units,
                               "lessons": lessons, "failed_units": failed})
    except Exception as e:
        app.message_queue.put({"type": "log_error", "text": f"获取单元失败: {e}"})


def _default_selection(lessons):
    """默认勾选：全部「已开放 且 未完成」的小节。"""
    return {it["scoid"] for it in (lessons or []) if it.get("visible") and not it.get("done")}


def _needs_repair(it):
    """这一节是否属于"蹭进去的坏数据"，需要重刷。

    ★ v4.6.4 新增。背景：v4.6.x 之前判型错，把有题小节标成 subjective，
      `scaled` 从不提交，平台上留下 `crate=0` —— 看起来是"这题全错/没作答"。
      真人做的节 crate 是 80~100，或空；`0` 这个值是程序造出来的。

    判据（任一命中即需修复）：
      · 已完成 且 crate 明确是 "0"（字符串或数字都算）
      · 已完成 且 crate 为空、但该节本来有可计分元素（由调用方补充判断）
    """
    if not it.get("done"):
        return False
    raw = it.get("raw") or {}
    c = str(raw.get("crate", "") or "").strip()
    if c in ("0", "0.0"):
        return True
    return False


def _collect_lessons(app, only_unfinished, refresh=False, include_done=False):
    """收集要处理的小节；返回 ([(unit_i, course), ...], error)

    v4.5：按「小节勾选」执行——只处理 app._selected_scids 里选中的小节。
    refresh=True 时先从服务端重拉一次小节状态（完成状态以最新为准），
    并给界面发 lessons_refreshed 让表格/汇总跟着更新。

    v4.6.4：新增 include_done。以前 only_unfinished=True 会把所有已完成节直接丢掉，
      于是"已完成但 crate=0"的坏数据在 GUI 里永远修不了（勾了也不进队列）。
      include_done=True 时不再按 done 过滤——是否真的重刷由调用方与用户确认决定。
    """
    cid, uid, classid = app.selected_cid, app.uid, app.classid
    err = None
    lessons = list(getattr(app, "_scope_lessons", None) or [])
    if refresh and cid and uid:
        try:
            fresh, failed = fetch_course_lessons(app.session, cid, uid, classid,
                                                 getattr(app, "units", []) or [])
        except Exception as e:
            fresh, failed = [], []
            err = f"小节列表刷新失败：{e}"
        if fresh:
            lessons = fresh
            app.message_queue.put({"type": "lessons_refreshed", "cid": cid,
                                   "lessons": fresh, "failed_units": failed})
            if failed:
                err = f"部分单元课时读取失败：{failed}（会话可能已过期）"
        elif not lessons:
            err = err or "小节列表为空：会话可能已过期，请重新登录后再试"

    sel = getattr(app, "_selected_scids", None)
    if lessons:
        if sel is None:
            sel = _default_selection(lessons)
        out = []
        for it in lessons:
            if not it.get("visible"):
                continue
            if it.get("scoid") not in sel:
                continue
            if only_unfinished and it.get("done") and not include_done:
                continue
            raw = it.get("raw") or {"id": it.get("scoid"), "location": it.get("location", "?")}
            out.append((int(it.get("unit_idx", 0)), raw))
        return out, err

    # 兜底：连小节列表都没有（刷新失败且无缓存）→ 按单元直读，保证还能跑
    unitidx = getattr(app, "selected_unit_idx", 0)
    unit_count = len(getattr(app, "units", []) or [])
    unit_start, unit_end = (0, (unit_count or 20)) if unitidx == 0 else (unitidx - 1, unitidx)
    out = []
    failed_units = []
    for i in range(unit_start, unit_end):
        if app.stop_requested:
            break
        row = welearn_get_lessons(app.session, cid, uid, i, classid)
        if row is None:
            failed_units.append(i)
            continue
        for c in row:
            if not _lesson_visible(c):
                continue
            if only_unfinished and _lesson_done(c) and not include_done:
                continue
            out.append((i, c))
    if failed_units:
        err = err or ("部分单元课时读取失败：%s（会话可能已过期）" % failed_units)
    return out, err


def thread_curriculum_execute(app):
    """后台线程：刷课（v3.6：单并发 + 缺口自适应 + 心跳 + 回读校验）"""
    try:
        _curriculum_worker(app)
    except Exception as e:
        app.message_queue.put({"type": "log_error", "text": f"✗ 任务异常终止：{e}"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": app.stop_requested})
    finally:
        app.message_queue.put({"type": "task_finished"})


def _curriculum_worker(app):
    cid, uid, classid = app.selected_cid, app.uid, app.classid
    mycrate = app.curriculum_rate
    randommode = app.curriculum_random
    # 正确率硬上限 100：平台照单全收分数，填 900 就会被记成 900%
    if randommode:
        _lo = _clamp(int(mycrate[0]), 0, 100)
        _hi = _clamp(int(mycrate[1]), 0, 100)
        mycrate = [min(_lo, _hi), max(_lo, _hi)]
    else:
        mycrate = _clamp(int(mycrate), 0, 100)
    duration = app.curriculum_duration
    random_duration = isinstance(duration, list)
    # v4.7.6：并发不再强制封顶，只要求至少 1 路；路数偏多时提醒，不调低用户设定。
    max_threads = max(1, int(getattr(app, 'curriculum_max_threads', 4) or 4))

    stats_lock = threading.Lock()
    counters = {"way1_ok": 0, "way1_fail": 0, "way2_ok": 0, "way2_fail": 0,
                "unsupported": 0, "manual": 0, "light_ok": 0}

    # ═══════════════════════════════════════════════════════════════
    # v4.8.3：会话失效恢复（账号密码登录模式）
    # ═══════════════════════════════════════════════════════════════
    # 多路并发共享同一账号。若登录态在其他地方被顶掉/过期：
    #   1) 只允许一路真正去重新登录，其余各路等待并复用新会话；
    #   2) 新 Cookie 同步到主会话和所有 lane session，并把代号 +1；
    #   3) 网络失败/人机验证/Cookie 登录没有密码 → 不重登，明确报错并停手。
    session_state = {"gen": 1, "sessions": [], "lock": threading.Lock(),
                     "fail_gen": None, "no_cred_warned": False}
    lane_sessions_lock = threading.Lock()
    try:
        setattr(app.session, "_welearn_session_gen", 1)
    except Exception:
        pass

    def _try_relogin(seen_gen=0):
        """线程安全地自动重登。返回 True 表示会话已刷新/别的路已刷新。"""
        with session_state["lock"]:
            cur_gen = session_state["gen"]
            try:
                seen_gen = int(seen_gen or 0)
            except Exception:
                seen_gen = 0
            if cur_gen > seen_gen:
                # 这一路失败期间，另一路已经重登成功。
                return True
            if session_state.get("fail_gen") == seen_gen:
                # 同一代会话已经尝试并失败，不再让多路反复撞登录接口。
                return False
            uname = str(getattr(app, "login_username", "") or "")
            pwd = str(getattr(app, "login_password", "") or "")
            if str(getattr(app, "login_mode", "")) == "cookie" or not uname or not pwd:
                if not session_state["no_cred_warned"]:
                    session_state["no_cred_warned"] = True
                    app.message_queue.put({
                        "type": "log_error",
                        "text": "🔐 登录状态已失效，但当前没有可用于自动重登的账号密码"
                                "（Cookie 登录不回存密码）。请重新登录或换取新 Cookie 后再运行；"
                                "已停止后续课程。"})
                session_state["fail_gen"] = seen_gen
                return False
            app.message_queue.put({
                "type": "log_warning",
                "text": "🔐 登录状态已失效（可能在其他地方登录或已过期），"
                        "正在自动重新登录并恢复会话…"})
            tmp = requests.Session()
            try:
                _reset_ua_profile(tmp)
            except Exception:
                pass
            try:
                ok, result = welearn_password_login(tmp, uname, pwd)
            except Exception as exc:
                ok, result = False, str(exc)
            if not ok:
                app.message_queue.put({
                    "type": "log_error",
                    "text": f"🔐 自动重新登录失败：{result}"})
                session_state["fail_gen"] = seen_gen
                return False
            new_gen = cur_gen + 1
            targets = [app.session]
            with lane_sessions_lock:
                targets.extend(session_state["sessions"])
            try:
                ua = tmp.headers.get("User-Agent") or _SESSION_PROFILE[0]
            except Exception:
                ua = _SESSION_PROFILE[0]
            for s in targets:
                try:
                    # 先清掉旧会话的 Cookie，避免失效的旧票据残留与新票据混发。
                    s.cookies.clear()
                except Exception:
                    pass
                try:
                    s.cookies.update(tmp.cookies)
                except Exception:
                    try:
                        s.cookies.update(tmp.cookies.get_dict())
                    except Exception:
                        pass
                try:
                    s.headers["User-Agent"] = ua
                except Exception:
                    pass
                try:
                    setattr(s, "_welearn_session_gen", new_gen)
                except Exception:
                    pass
                try:
                    _clear_last_issue(s)
                except Exception:
                    pass
            session_state["gen"] = new_gen
            session_state["fail_gen"] = None
            app.message_queue.put({
                "type": "log_success",
                "text": f"🔐 自动重新登录成功，会话已刷新（第 {new_gen - 1} 次恢复）；"
                        f"继续处理当前小节。"})
            return True

    # v4.6：时段窗口。夜里连轴跑是"突击学习/深夜集中完成"的典型形态。
    # v4.7.6：时段只做提醒，不再拦在门口；任务仍按用户设定继续。
    _ok_win, _win_msg = in_active_window()
    if not _ok_win:
        app.message_queue.put({
            "type": "log_warning",
            "text": f"🕗 {_win_msg}仅提醒，不影响运行；将按你的设定继续。"})

    # ★ v4.6.4：允许重刷已完成的小节（用于修 crate=0 的坏数据）。
    # 以前 only_unfinished=True 会把已完成节直接丢掉，用户勾了也进不了队列，
    # 于是"已完成但正确率是 0"的节永远修不了。
    _allow_redo = bool(getattr(app, "allow_redo_done", True))
    all_lessons, err = _collect_lessons(app, only_unfinished=True, refresh=True,
                                        include_done=_allow_redo)
    total = len(all_lessons)
    app.message_queue.put({"type": "progress", "current": 0, "total": total})

    if err:
        app.message_queue.put({"type": "log_error", "text": f"✗ {err}"})
    if total == 0:
        _sel = getattr(app, "_selected_scids", None)
        if _sel is not None and len(_sel) == 0:
            app.message_queue.put({"type": "log", "text": "没有勾选任何小节：点「选择小节…」勾上要跑的，再开始。"})
        else:
            app.message_queue.put({"type": "log", "text": "没有需要完成的小节。"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": False})
        return

    # 统计其中有多少是"已完成后重刷"的，明确告知
    _redo = [c for _i, c in all_lessons if _lesson_done(c)]
    if _redo:
        _bad = [c for c in _redo if str((c or {}).get("crate", "")).strip() in ("0", "0.0")]
        app.message_queue.put({
            "type": "log_warning",
            "text": f"♻ 本次含 {len(_redo)} 个「已完成」小节需要重刷"
                    + (f"（其中 {len(_bad)} 个正确率是 0，是旧版本判型错误留下的）" if _bad else "")
                    + "。重刷会重新提交作答记录与正确率。"})

    dur_label = f"{duration[0]}~{duration[1]}s（随机）" if random_duration \
        else f"{duration}s"
    app.message_queue.put({"type": "log_warning",
                           "text": f"📝 待完成 {total} 个小节 | 基准时长 {dur_label} | 并发 {max_threads}"})
    _cap = int(getattr(app, "lesson_cap", 0) or 0)
    cap_txt = (f"单节建议 {_cap // 60} 分钟（仅提醒，不截断/不停表）" if _cap else "单节不提醒")
    app.message_queue.put({"type": "log",
                           "text": f"ℹ️ 每节按你设的时长跑；本工具不截断，平台计时上限到点会自动停表；{cap_txt}。"})
    app.message_queue.put({"type": "log",
                           "text": "ℹ️ 运行中每一路都会实时显示「已学/目标」，长时间没变化才说明卡住。"})

    # v4.7.6：单日建议节数只作提醒，不再切片、拦截。
    daily_cap = int(getattr(app, 'daily_lesson_cap', 24) or 0)
    _used_today = _quota_today(getattr(app, "_config", None))["lessons"]
    _adv_level, _adv_text = _quota_advice_text(_used_today, daily_cap, total)
    if _adv_text:
        app.message_queue.put({"type": _adv_level, "text": _adv_text})
    if max_threads > 4:
        app.message_queue.put({
            "type": "log_warning",
            "text": f"ℹ️ {max_threads} 路并行：仅提醒，完成密度会更高；仍按你的设定运行，不会强制调低。"})

    processed = [0]
    cooldown_every = int(getattr(app, 'cooldown_every', 4) or 0)
    cooldown_range = getattr(app, 'cooldown_range', (400, 900))
    big_every = int(getattr(app, 'big_break_every', 0) or 0)
    big_range = getattr(app, 'big_break_range', (1800, 3600))
    # v4.4：学时账目——跑完能直接说清「平台要求多少、实际入账多少、差在哪」
    gap_stat = {"lessons": 0, "need": 0, "got": 0}
    # v4.6：自检失败计数。连续失败说明"解析层失效"（比如课件改版），
    # 此时继续跑只会成批地交矛盾的账 → 停下来比跑完更有价值。
    selfcheck_fail = [0]
    SELFCHECK_FAIL_LIMIT = 3

    def process_one(unit_i, course, lane_id=0, session=None):
        session = session or app.session
        tag_pre = f"[L{lane_id + 1}] "
        loc = course.get("location", "?")
        scoid = course.get("id")
        # v4.8.2：每个领到的小节必须有且只有一条 lane_done。
        # 旧版只在正常路径发；门控拦截/异常/题前停止直接 return，UI 于是把
        # “1 节成功 0 节、失败 0 节”当成全部完成，重跑按钮也被隐藏。
        lane_sent = [False]
        counted = [False]
        end_reason = [""]

        def send_lane(payload):
            if lane_sent[0]:
                return
            lane_sent[0] = True
            app.message_queue.put(payload)

        def count_failed_lesson():
            if counted[0]:
                return
            counted[0] = True
            with stats_lock:
                counters["way1_fail"] += 1
                counters["way2_fail"] += 1

        try:
            if app.stop_requested:
                end_reason[0] = "用户已停止（本节未开始）"
                count_failed_lesson()
                return
            blocked, why = welearn_check_gates(session, uid, cid)
            # v4.8.3：门控因登录失效被拦时，自动重登后重查一次门控。
            # 其它门控（滑块/平台限制/网络异常）不自动重登，保持原来停手语义。
            _gate_issue = _get_last_issue(session, "gate") if blocked else None
            if (blocked and _gate_issue
                    and _gate_issue.get("kind") == "login"):
                if _try_relogin(getattr(session, "_welearn_session_gen", 0)):
                    blocked, why = welearn_check_gates(session, uid, cid)
                    _gate_issue = _get_last_issue(session, "gate") if blocked else None
            if blocked:
                if (_gate_issue
                        and _gate_issue.get("kind") in ("login", "verify",
                                                        "rate_limit", "network",
                                                        "server")):
                    app.message_queue.put({
                        "type": "log_error",
                        "text": f'🔐 {_gate_issue.get("message") or _gate_issue.get("detail") or ""}'})
                    app.message_queue.put({
                        "type": "log_warning",
                        "text": '     这不是课程题型不支持，脚本没有提交任何内容；'
                                '为保护账号已停止后续小节。'})
                end_reason[0] = why or "平台门控拦截"
                app.message_queue.put({"type": "log_error", "text": f"🛑 {end_reason[0]}"})
                app.stop_requested = True
                count_failed_lesson()
                return
            crate = random.randint(mycrate[0], mycrate[1]) if randommode else int(mycrate)
            crate = _clamp(int(crate), 0, 100)
            dur = random.randint(duration[0], duration[1]) if random_duration else int(duration)
            _mode_tag = "只刷课" if getattr(app, "lesson_only", False) else "刷课"
            app.message_queue.put({"type": "log",
                                   "text": f'{tag_pre}[{_mode_tag}] {loc} → 目标正确率 {crate}%，'
                                           f'至少学 {dur}s'})
            def _cb(info, _loc=loc, _lane=lane_id):
                app.message_queue.put({"type": "lesson_progress", "lane": _lane,
                                       "loc": _loc, "elapsed": info["elapsed"],
                                       "target": info["target"], "timelitsec": info["timelitsec"]})

            lesson_only = bool(getattr(app, "lesson_only", False))
            _relogin_tried = False
            while True:
                r = welearn_curriculum_submit(session, cid, uid, classid, scoid, crate,
                                              learntime=dur, stop_check=lambda: app.stop_requested,
                                              unitidx=unit_i,
                                              adaptive=not lesson_only,
                                              lesson_cap=(45 if lesson_only
                                                          else int(getattr(app, "lesson_cap", 0) or 0)),
                                              progress_cb=_cb)
                # v4.8.3：提交前的会话失效（尚未写任何答题记录）→ 重登后重试一次。
                if (r.get("transport_error") and r.get("transport_kind") == "login"
                        and not _relogin_tried and not r.get("stopped")
                        and not app.stop_requested):
                    _relogin_tried = True
                    if _try_relogin(getattr(session, "_welearn_session_gen", 0)):
                        continue
                break

            # ★ v4.8.3：登录失效 / 滑块 / 限流 / 平台异常 是“传输层问题”，
            #   不是题型不支持。绝不能拿它去走轻量直提，更不能继续跑到下一节。
            if r.get("transport_error"):
                _td = r.get("transport_detail") or r.get("parse_err") or "会话或网络异常"
                _tk = r.get("transport_kind") or "network"
                if _tk == "login":
                    _thead = "登录状态失效，无法读取或提交本节"
                elif _tk == "verify":
                    _thead = "平台要求人机/滑块验证"
                elif _tk == "rate_limit":
                    _thead = "请求过于频繁被平台限流"
                else:
                    _thead = "访问平台时出现网络/服务异常"
                app.message_queue.put({
                    "type": "log_error",
                    "text": f'  {tag_pre}✗ {loc} 未确认完成：{_thead}（{_td}）'})
                app.message_queue.put({
                    "type": "log_warning",
                    "text": '     这不是课程题型不支持，脚本没有把它当作跳过；'
                            '已停止后续小节，避免成批记录失败。'})
                app.stop_requested = True
                count_failed_lesson()
                end_reason[0] = f"{_thead}：{_td}"
                send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                           "elapsed": 0, "target": 0, "verified": None,
                           "base": 0, "capped": False,
                           "way1": False, "way2": False,
                           "auto_commit": False, "selfcheck": False,
                           "selfcheck_detail": _td, "error_text": _td,
                           "sco_type": "", "elements": 0,
                           "stopped": True, "unsupported": False,
                           "manual": False})
                return

            # ★ v4.8.0：旧流程明确没提交（类型不支持/需人工）时，
            #   才走“轻量直提”兜底：只写完成状态和目标正确率，不伪造作答记录。
            #   正常能解析、能作答、能批阅的节还是走上面的老路，完全不动。
            # ★ v4.8.2：writing_failed 不再走这里。旧流程可能已经把作文提交给
            #   平台批阅，再补一份空 interactions + 目标分会造成互相矛盾的两份记录。
            _old_note = r.get("note")
            _light_failed = False
            if (_old_note in ("unsupported", "manual")
                    and not r.get("stopped") and not app.stop_requested):
                if _old_note == "manual":
                    _old_why = "旧流程判定为需人工题型"
                else:
                    _old_why = r.get("parse_err") or "旧流程解析不了这节课件"
                app.message_queue.put({
                    "type": "log",
                    "text": f'  {tag_pre}{loc} 旧流程未完成（{_old_why}），'
                            f'改用轻量直提：目标正确率 {crate}%（保底等 40s）…'})
                _lr = welearn_light_submit(
                    session, cid, uid, classid, scoid, crate,
                    unitidx=unit_i, progress_cb=_cb,
                    stop_check=lambda: app.stop_requested,
                    relogin_cb=_try_relogin)
                if _lr.get("ok") or _lr.get("stopped"):
                    r = _lr
                else:
                    _light_failed = True
                    if _lr.get("transport_error"):
                        _ltd = (_lr.get("transport_detail")
                                or _lr.get("light_detail") or "会话或网络异常")
                        _ltk = _lr.get("transport_kind") or "network"
                        if _ltk == "login":
                            _lhead = "轻量直提时登录状态失效，无法确认完成"
                        elif _ltk == "verify":
                            _lhead = "轻量直提时平台要求人机/滑块验证"
                        elif _ltk == "rate_limit":
                            _lhead = "轻量直提请求过于频繁被平台限流"
                        else:
                            _lhead = "轻量直提时出现网络/服务异常"
                        app.message_queue.put({
                            "type": "log_error",
                            "text": f'  {tag_pre}✗ {loc} 未确认完成：{_lhead}（{_ltd}）'})
                        app.message_queue.put({
                            "type": "log_warning",
                            "text": '     这不是课程题型不支持，脚本没有把它当作跳过；'
                                    '已停止后续小节，避免成批记录失败。'})
                        app.stop_requested = True
                        count_failed_lesson()
                        end_reason[0] = f"{_lhead}：{_ltd}"
                        send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                                   "elapsed": 0, "target": 0, "verified": None,
                                   "base": 0, "capped": False,
                                   "way1": False, "way2": False,
                                   "auto_commit": False, "selfcheck": False,
                                   "selfcheck_detail": _ltd, "error_text": _ltd,
                                   "sco_type": "", "elements": 0,
                                   "stopped": True, "unsupported": False,
                                   "manual": False})
                        return
                    app.message_queue.put({
                        "type": "log_error",
                        "text": f'  {tag_pre}轻量直提也未成功：'
                                f'{_lr.get("light_detail") or "未知错误"}；按原流程处理。'})

            # ★ v4.7.5：写作题 AI 批阅失败/超时：没有写入 0 分占位，单独报
            if r.get("note") == "writing_failed":
                _werr = r.get("writing_error") or "AI 批阅未返回有效分数"
                with stats_lock:
                    counters["way1_fail"] += 1
                    counters["way2_fail"] += 1
                    counters["writing_failed"] = counters.get("writing_failed", 0) + 1
                    counted[0] = True
                app.message_queue.put({
                    "type": "log_error",
                    "text": f'  {tag_pre}{loc} 写作 AI 批阅未完成：{_werr}'})
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'     已中止本节，未写入 0 分占位记录；可稍后重试或到网页人工完成。'})
                send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                           "elapsed": r.get("elapsed", 0),
                           "target": r.get("target", 0),
                           "verified": r.get("verified"),
                           "base": r.get("base", 0),
                           "capped": r.get("capped", False),
                           "way1": False, "way2": False,
                           "auto_commit": False, "selfcheck": False,
                           "selfcheck_detail": _werr, "error_text": "写作批阅未完成",
                           "sco_type": "", "elements": 0,
                           "stopped": bool(r.get("stopped")),
                           "unsupported": False, "manual": False})
                return

            if r.get("writing") and r["writing"].get("ok"):
                _w = r["writing"]
                app.message_queue.put({
                    "type": "log_success",
                    "text": f'  {tag_pre}写作批阅✓ 官方 AI 返回 {_w.get("score_float")} → '
                            f'平台取整 {_w.get("score")} 分（emp_eid={_w.get("emp_eid")}，'
                            f'{_w.get("agent")}）'})

            # ★ v4.6.5：不支持的课件类型，单独报，别让它混进"自检失败"里
            # v4.7.2：再分「课件资源 404」和「类型不支持」，前者谁都修不了
            # v4.7.4：需人工题型（录音/写作）→ note=manual，同样整节未提交
            if r.get("note") in ("unsupported", "manual"):
                _is_manual = (r.get("note") == "manual")
                with stats_lock:
                    counters["way1_fail"] += 1
                    counters["way2_fail"] += 1
                    # v4.8.2：尝试过轻量直提但失败 → 记失败，不计入“跳过”。
                    if not _light_failed:
                        if _is_manual:
                            counters["manual"] = counters.get("manual", 0) + 1
                            _mtypes = "/".join(r.get("manual_types") or []) or "主观题"
                            counters.setdefault("manual_list", []).append(
                                f'{loc}（{_mtypes}）')
                        else:
                            counters["unsupported"] = counters.get("unsupported", 0) + 1
                            if r.get("courseware_missing"):
                                counters["courseware_missing"] = \
                                    counters.get("courseware_missing", 0) + 1
                                counters.setdefault("missing_list", []).append(loc)
                    counted[0] = True
                if _light_failed:
                    app.message_queue.put({
                        "type": "log_error",
                        "text": f'  ✗ {loc} 轻量直提也未确认成功：'
                                f'{_lr.get("light_detail") or "未知原因"}（按失败记录）'})
                elif _is_manual:
                    app.message_queue.put({
                        "type": "log_warning",
                        "text": f'  ⏭ {loc} 需人工（未提交）：'
                                f'{r.get("parse_err") or "录音/写作等主观题"}'})
                    app.message_queue.put({
                        "type": "log",
                        "text": f'     这类题请在网页人工完成；脚本没有提交，平台不会新增 0 分记录。'})
                else:
                    app.message_queue.put({
                        "type": "log_warning",
                        "text": f'  ⏭ {loc} 跳过：{r.get("parse_err") or "课件类型不支持"}'})
                    app.message_queue.put({
                        "type": "log",
                        "text": f'     这节没提交，平台不会出现 0 分记录。'})
                _light_err = ""
                if _light_failed:
                    _light_err = (_lr.get("light_detail") or "轻量直提未成功")
                send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                           "elapsed": 0, "target": 0, "verified": None,
                           "base": 0, "capped": False,
                           "way1": False, "way2": False,
                           "auto_commit": False, "selfcheck": False,
                           "selfcheck_detail": _light_err or r.get("selfcheck_detail", ""),
                           "error_text": _light_err,
                           "sco_type": "", "elements": 0,
                           "stopped": False,
                           # 尝试过轻量直提但失败：这是失败，不是“没做而跳过”。
                           "unsupported": not _light_failed,
                           "manual": _is_manual and not _light_failed})
                return

            send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                       "elapsed": r.get("elapsed", 0),
                       "target": r.get("target", 0),
                       "verified": r.get("verified"),
                       "base": r.get("base", 0),
                       "capped": r.get("capped", False),
                       "way1": r["way1"], "way2": r["way2"],
                       "auto_commit": bool(r.get("auto_commit")),
                       "selfcheck": r.get("selfcheck"),
                       "selfcheck_detail": r.get("selfcheck_detail", ""),
                       "sco_type": r.get("sco_type", ""),
                       "elements": r.get("elements", 0),
                       "stopped": r["stopped"]})
            if r["stopped"]:
                with stats_lock:
                    counters["way1_ok" if r["way1"] else "way1_fail"] += 1
                    counters["way2_ok" if r["way2"] else "way2_fail"] += 1
                    counters["stopped"] = counters.get("stopped", 0) + 1
                    counted[0] = True
                app.message_queue.put({"type": "log_warning",
                                       "text": f'  ⏹ {loc} 已停止（本次 {r["elapsed"]}s，'
                                               f'回读 {r["verified"] if r["verified"] is not None else "?"}s）'})
                return
            with stats_lock:
                counters["way1_ok" if r["way1"] else "way1_fail"] += 1
                counters["way2_ok" if r["way2"] else "way2_fail"] += 1
                counted[0] = True
                if r.get("light_submit") and r.get("ok"):
                    counters["light_ok"] = counters.get("light_ok", 0) + 1

            # 记账：真入账的节数与时长的跨运行累计（用于单日上限）
            try:
                if r["way1"] or r["way2"]:
                    _q = _quota_add(getattr(app, "_config", None), lessons=1,
                                    seconds=int(r.get("learned_total") or 0))
                    if _q["lessons"] % 5 == 0:
                        app.message_queue.put({"type": "log",
                                               "text": f'📒 今日累计 {_q["lessons"]} 节 / '
                                                       f'{_q["seconds"] // 60} 分钟'})
            except Exception:
                pass

            detail = f'目标{r["target"]}s'
            if r["timelitsec"]:
                detail += f' / 学时上限{r["timelitsec"]}s'
            if r["verified"] is not None:
                detail += f' / 回读{r["verified"]}s'
            if r.get("elements"):
                detail += f' / 作答元素{r["elements"]}个'
            if r.get("writing"):
                detail += f' / 写作AI分{r["writing"].get("score")}'
            if r.get("light_submit"):
                # 轻量直提没有作答明细，不能套用“答题记录✓”的文案。
                app.message_queue.put({
                    "type": "log_success",
                    "text": f'  {tag_pre}轻量直提✓ {r.get("light_detail") or detail}'})
            else:
                tag = "log_success" if (r["way1"] and r["way2"]) else "log_error"
                ok_txt = "答题记录✓" if r["way1"] else "答题记录✗"
                sv_txt = "进度保存✓" if r["way2"] else "进度保存✗"
                if r.get("auto_commit"):
                    sv_txt += "（服务端要求补交✓）" if r.get("way3") else "（补交✗）"
                app.message_queue.put({"type": tag, "text": f'  {tag_pre}{ok_txt} {sv_txt}｜{detail}'})
            # v4.7.6：把“提醒”与“实际被谁截断”分开说明，避免误以为工具截了时长。
            if r.get("lesson_cap_advisory"):
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'  ⏱ 单节提醒线 {r.get("suggested_lesson_cap", 0)}s：'
                            f'本节目标超过提醒线，仅提醒；已按你的设定运行，未截断。'})
            if r.get("platform_capped"):
                app.message_queue.put({
                    "type": "log",
                    "text": f'  ⏱ 平台单节计时上限 {r.get("platform_cap", 0)}s 已到/即将到点：'
                            f'平台到点会停表，属于平台计时行为，不是本工具截断。'})

            # ── v4.6：把「平台实际存了什么」摊开，而不是只报我们发了什么 ──
            # ★ v4.6.2：上面那行只说明"请求发出去了"，不代表"平台认了"。
            #   必须以自检（读列表页 iscomplete）为准，两者分开写，避免误读成已完成。
            sc = r.get("selfcheck")
            sc_detail = r.get("selfcheck_detail") or ""
            if sc is True:
                selfcheck_fail[0] = 0
                if not r.get("light_submit"):
                    app.message_queue.put({
                        "type": "log_success",
                        "text": f'  {tag_pre}平台确认✓ {sc_detail}'})
            elif sc is False:
                with stats_lock:
                    selfcheck_fail[0] += 1
                    fails = selfcheck_fail[0]
                app.message_queue.put({
                    "type": "log_error",
                    "text": f'  {tag_pre}平台未确认✗ {sc_detail}'})
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'  {tag_pre}请求都发出去了，但这一节在平台列表里没变成「已完成」。'
                            f'这不是显示问题——是它真的没落库。（连续 {fails}/{SELFCHECK_FAIL_LIMIT} 次）'})
                if fails >= SELFCHECK_FAIL_LIMIT:
                    app.message_queue.put({
                        "type": "log_error",
                        "text": f'🛑 连续 {fails} 节平台未确认。继续跑只会成批交无效记录，已自动停手。'})
                    app.stop_requested = True
                    return
            elif sc is None:
                app.message_queue.put({
                    "type": "log",
                    "text": f'  {tag_pre}自检? {sc_detail}（无法回读，不判失败）'})

            # v4.4：学时账目累计（平台要求 vs 实际回读入账）
            if r["timelitsec"]:
                with stats_lock:
                    gap_stat["lessons"] += 1
                    gap_stat["need"] += int(r["timelitsec"])
                    gap_stat["got"] += int(r["verified"] or 0)

            # v4.6：时长不再是"必须达标"的门槛（timelitsec 是上限，不是下限），
            # 所以这里只做提示，不再断言"隔天会被打回"。
            if r["timelitsec"] and (r["verified"] or 0) < r["timelitsec"]:
                need = int(r["timelitsec"]) - int(r["verified"] or 0)
                if r.get("light_submit"):
                    # 轻量直提的提示已经写在“轻量直提✓”那一行，这里不再重复。
                    pass
                elif lesson_only:
                    app.message_queue.put({
                        "type": "log_warning",
                        "text": f'  · 只刷课模式：学时 {r["verified"] or 0}s，'
                                f'平台该节上限 {r["timelitsec"]}s。学时不是打回原因，'
                                f'但"只看不学"形态仍可能被抽查，急用才这样跑'})
                else:
                    app.message_queue.put({
                        "type": "log",
                        "text": f'  · 学时 {r["verified"] or 0}s（平台该节上限 {r["timelitsec"]}s），'
                                f'属正常区间；完成状态由作答记录决定，已按实际作答提交'})
        except Exception as e:
            end_reason[0] = f"[异常] {e}"
            app.message_queue.put({"type": "log_error", "text": f'  {tag_pre}✗ [异常] {loc} - {e}'})
            count_failed_lesson()
        finally:
            # v4.8.2：门控/异常/题前停止等任何没有显式结果的出口，都补一条失败 lane_done。
            # 正常、跳过、写作失败路径已在前面 send_lane，这里不会重复发。
            if not lane_sent[0]:
                _stopped = bool(app.stop_requested)
                _reason = end_reason[0] or ("用户已停止（本节未完成）" if _stopped else "本节未完成")
                send_lane({"type": "lane_done", "lane": lane_id, "loc": loc,
                           "elapsed": 0, "target": 0, "verified": None,
                           "base": 0, "capped": False,
                           "way1": False, "way2": False,
                           "auto_commit": False, "selfcheck": False,
                           "selfcheck_detail": _reason, "error_text": _reason,
                           "sco_type": "", "elements": 0,
                           "stopped": _stopped, "unsupported": False,
                           "manual": False})
            with stats_lock:
                processed[0] += 1
                cur = processed[0]
            app.message_queue.put({"type": "progress", "current": cur, "total": total})

    cursor = [0]
    cursor_lock = threading.Lock()

    def next_item():
        with cursor_lock:
            if cursor[0] >= total:
                return None
            item = all_lessons[cursor[0]]
            cursor[0] += 1
            return item

    def lane(lane_id):
        """一路独立浏览器：自己的 Session、自己的心跳节奏，抢剩余课时。"""
        # v4.8.3：在会话锁内克隆，避免复制到正在被自动重登替换的旧 Cookie。
        with session_state["lock"]:
            session = _clone_session(app.session)
            try:
                setattr(session, "_welearn_session_gen", session_state["gen"])
            except Exception:
                pass
        with lane_sessions_lock:
            session_state["sessions"].append(session)
        # v4.7.6：不再强制错峰启动/强制休息；需要放慢或休息时，由用户自行选择或人工暂停。
        done_here = 0
        while not app.stop_requested:
            item = next_item()
            if item is None:
                return
            unit_i, course = item
            process_one(unit_i, course, lane_id, session)
            done_here += 1
            if cooldown_every and done_here % cooldown_every == 0:
                rest = random.randint(cooldown_range[0], cooldown_range[1])
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'☕ L{lane_id + 1} 已连续完成 {done_here} 节，建议休息约 {rest}s '
                            f'（仅提醒，不暂停，继续按你的设定运行）'})
            # v4.4：长休息建议——只提醒，不再强制离场等待。
            if big_every and done_here % big_every == 0:
                rest = random.randint(big_range[0], big_range[1])
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'🛋 L{lane_id + 1} 已连续完成 {done_here} 节，建议长休息约 '
                            f'{rest // 60} 分钟（仅提醒，不暂停，继续运行）'})

    threads = [threading.Thread(target=lane, args=(i,), daemon=True)
               for i in range(max_threads)]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive():
            t.join(timeout=1.0)
    if app.stop_requested:
        app.message_queue.put({"type": "log_warning",
                               "text": f'⚠️ 已停止 | 完成 {processed[0]}/{total}'})
    app.message_queue.put({"type": "log",
                           "text": f'✅ 进度 {processed[0]}/{total}｜剩余 {total - processed[0]} 个'})

    # ★ v4.6.5：跳过的小节单独报——这类课件我们做不了，硬刷只会得到 crate=0。
    #   v4.7.2：再细分两类，因为处理方式完全不同：
    #     · 课件类型不支持（如日语 pagecontrol）→ 走日语模式
    #     · 平台课件资源 404（如 cid=2482 目录名带空格）→ 谁都修不了，只能找老师
    _skip = counters.get("unsupported", 0)
    _missing = counters.get("courseware_missing", 0)
    _missing_list = counters.get("missing_list") or []
    _manual = counters.get("manual", 0)
    _manual_list = counters.get("manual_list") or []
    _writing_failed = counters.get("writing_failed", 0)
    if _writing_failed:
        app.message_queue.put({
            "type": "log_warning",
            "text": f'✍ 有 {_writing_failed} 节写作题 AI 批阅未完成（提交/轮询失败或超时），'
                    f'没有写入 0 分占位记录；可稍后重跑或到网页人工完成。'})
    if _skip or _manual:
        app.message_queue.put({
            "type": "log_warning",
            "text": f'⏭ 有 {_skip + _manual} 节被跳过（不是失败，也**没有提交**）。'})
        if _missing:
            app.message_queue.put({
                "type": "log_error",
                "text": f'   其中 {_missing} 节是**平台课件资源不存在（HTTP 404）**。'
                        f'这不是网络问题，也不是工具问题——'
                        f'平台服务器上就没有这些课件文件。'})
            app.message_queue.put({
                "type": "log",
                "text": f'   这类小节只能在网页上人工点开（如果平台自己都打不开），'
                        f'或者联系任课老师重新发布课程。'})
            for _loc in _missing_list[:10]:
                app.message_queue.put({"type": "log", "text": f'     · {_loc}'})
            if len(_missing_list) > 10:
                app.message_queue.put({
                    "type": "log",
                    "text": f'     · …… 还有 {len(_missing_list) - 10} 节（完整清单见日志）'})
            for _loc in _missing_list[10:]:
                app.message_queue.put({"type": "log", "text": f'     · {_loc}'})
        if _skip - _missing > 0:
            app.message_queue.put({
                "type": "log",
                "text": f'   另有 {_skip - _missing} 节是课件类型不支持'
                        f'（常见于《大学日语》等 pagecontrol 课件），用「日语课」模式处理。'})
        if _manual:
            app.message_queue.put({
                "type": "log_warning",
                "text": f'   另有 {_manual} 节含录音/写作等需人工题型，'
                        f'脚本已跳过、没有自动提交：'})
            for _mt in _manual_list[:20]:
                app.message_queue.put({"type": "log", "text": f'     · {_mt}'})
            if len(_manual_list) > 20:
                app.message_queue.put({
                    "type": "log", "text": f'     · …… 还有 {len(_manual_list) - 20} 节'})
    _light_ok = counters.get("light_ok", 0)
    if _light_ok:
        app.message_queue.put({
            "type": "log_success",
            "text": f'✨ 其中 {_light_ok} 节走轻量直提兜底：已完成，不生成作答占位；'
                    f'计分节按你的目标正确率写入，不计分节平台显示「无/不计分」。'})

    # ★ v4.4 学时账目小结 —— v4.7.3 重写
    #   旧版说「缺 N 分钟 —— 这个缺口正是"打回未完成"的来源」，**这条结论已被 v4.6 证伪**：
    #     · timelitsec 是学时**上限**（到点停表），不是必须达标的下限
    #     · 真实账号里 132 节已完成的学时中位仅 134 秒，全部没被打回
    #   而且它还按 timelitsec 累加成"平台要求 300 分钟"，把上限当成门槛，数字本身就是错的。
    #   现在只如实报「本轮共学了多少分钟」，不再断言任何"缺口→打回"的因果关系。
    if gap_stat["lessons"]:
        got_min = gap_stat["got"] // 60
        cap_note = ""
        if gap_stat["need"]:
            cap_note = f'（课时上限合计 {gap_stat["need"] // 60} 分钟，是封顶值不是门槛）'
        app.message_queue.put({
            "type": "log",
            "text": f'⏱ 本轮学时：{gap_stat["lessons"]} 节累计入账 {got_min} 分钟{cap_note}'})
        app.message_queue.put({
            "type": "log",
            "text": f'   完成状态看平台列表「已完成」（上一行的「平台确认✓/✗」才是判据）；'
                    f'学时只影响"学了多少分钟"这一列，不影响是否算完成。'})

    app.message_queue.put({"type": "curriculum_complete",
                           "way1_ok": counters["way1_ok"], "way1_fail": counters["way1_fail"],
                           "way2_ok": counters["way2_ok"], "way2_fail": counters["way2_fail"],
                           "stopped": app.stop_requested})



def thread_jp_execute(app):
    """后台线程：日语课（pagecontrol 课件）修复 / 刷课。

    只处理 isvisible=true 的小节：
      · 默认模式：只挑「已完成但 crate=0」的（旧版判型错误留下的坏数据）
      · 勾了未完成的节也会处理
    """
    try:
        _jp_worker(app)
    except Exception as e:
        app.message_queue.put({"type": "log_error", "text": f"✗ 日语课任务异常：{e}"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": app.stop_requested})
    finally:
        app.message_queue.put({"type": "task_finished"})


def _jp_worker(app):
    """日语课主流程。"""
    import jp_engine as JP

    # 把主程序已验证的 Session/headers/文本解码注入引擎，避免重复实现
    JP.set_context(headers=_build_headers, text=_text,
                   sco_url=AJAX_SCO_URL, stat_url=AJAX_STUDYSTAT_URL,
                   course_info_url=COURSE_INFO_URL)

    cid, uid, classid = app.selected_cid, app.uid, app.classid
    if not all((cid, uid, classid)):
        app.message_queue.put({"type": "log_error", "text": "✗ 请先登录并选择课程"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": True})
        return

    _ok_win, _win_msg = in_active_window()
    if not _ok_win:
        app.message_queue.put({
            "type": "log_warning",
            "text": f"🕗 {_win_msg}仅提醒，不影响运行；将按你的设定继续。"})

    # 拉全课小节
    app.message_queue.put({"type": "log", "text": "正在读取日语课小节…"})
    lessons = []
    units = list(getattr(app, "units", None) or [])
    if not units:
        try:
            units = welearn_get_units(app.session, cid, uid)
        except Exception as e:
            app.message_queue.put({"type": "log_error", "text": f"✗ 读单元失败：{e}"})
    for u in range(len(units) or 20):
        if app.stop_requested:
            break
        row = welearn_get_lessons(app.session, cid, uid, u, classid)
        if not row:
            continue
        for c in row:
            c["_unit"] = u
            lessons.append(c)

    if not lessons:
        app.message_queue.put({"type": "log_error",
                               "text": "✗ 没读到小节：会话可能已过期，请重新登录"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": True})
        return

    # ★ S1（v4.6.6 修复）：选题口径改为「勾选 ∪ crate=0」。
    #   旧逻辑是二分：sel 非 None 就只按勾选跑，sel 为 None 才挑 crate=0。
    #   但 _on_start_task 在此之前已强拦「sel 为空/None」，所以后者是**死代码**；
    #   而 _default_selection() 只勾「未完成」的节，crate=0 的节全都是「已完成」，
    #   于是默认一个都挑不到 —— 点「自动识别并修复 0 分记录」什么也不修。
    #   依据：docs/AUDIT_jp_result.md S1（:37-97）。
    #   现在：勾了的按勾选跑；此外任何「已完成但 crate=0」的坏数据一律补进来修，
    #        这才是这个按钮字面承诺的行为。
    sel = getattr(app, "_selected_scids", None)
    _sel_set = {str(s) for s in (sel or ())}
    todo = []
    _auto_added = 0
    for l in lessons:
        sid = str(l.get("id"))
        is_done = str(l.get("iscomplete")) == "已完成"
        is_zero = JP.needs_repair(l)
        if _sel_set:
            if sid not in _sel_set:
                if not is_zero:
                    continue
                _auto_added += 1      # 没勾但 crate=0 → 自动补进来
        else:
            if not is_zero:
                continue
        okv, _why = JP.check_visible(l)
        todo.append((l, okv, is_zero, is_done))

    n_vis = sum(1 for x in todo if x[1])
    n_zero = sum(1 for x in todo if x[2])
    app.message_queue.put({
        "type": "log_warning",
        "text": f"📘 日语课：共 {len(lessons)} 节，本次待处理 {n_vis} 节"
                f"（其中 {n_zero} 节是正确率 0 的修复）"})
    if _auto_added:
        app.message_queue.put({
            "type": "log",
            "text": f"   ↳ 其中 {_auto_added} 节你没勾但正确率是 0，已自动补进来"
                    f"（勾选的节照常处理）"})
    if not todo:
        app.message_queue.put({"type": "log",
                               "text": "没有需要处理的节：既没有勾选，也没有 crate=0 的记录"})
        app.message_queue.put({"type": "curriculum_complete", "way1_ok": 0, "way1_fail": 0,
                               "way2_ok": 0, "way2_fail": 0, "stopped": False})
        return

    app.message_queue.put({"type": "progress", "current": 0, "total": len(todo)})
    learn_sec = int(getattr(app, "jp_learn_sec", 40) or 40)
    crate = int(getattr(app, "curriculum_rate", 100) if not isinstance(
        getattr(app, "curriculum_rate", 100), list) else 100)
    crate = _clamp(crate, 0, 100)

    # ★ S2（v4.6.6 修复）：日语模式以前完全绕过主流程的 5 道门禁，等于
    #   「零冷却、零额度、不记账、不查平台锁定」的纯串行循环。cid=2722 有 198 节，
    #   这样跑比英语课更容易触发风控。依据 docs/AUDIT_jp_result.md S2（:101-124）。
    #   这里照抄英语课 _curriculum_worker 的写法补齐：
    #     · welearn_check_gates —— isPausing 平台锁定 + checkNoCaptcha 滑块（防封号关键）
    #     · _quota_add          —— 单日额度记账（跨运行累计）
    #     · welearn_end_sco     —— 离开 SCO，清「待人工验证」标记
    #     · cooldown_every      —— v4.7.6 起只做休息提醒，不再强制暂停
    #     · big_break_every     —— v4.7.6 起只做长休息提醒，不再强制暂停
    cooldown_every = int(getattr(app, "cooldown_every", 4) or 0)
    cooldown_range = getattr(app, "cooldown_range", (400, 900))
    big_every = int(getattr(app, "big_break_every", 0) or 0)
    big_range = getattr(app, "big_break_range", (1800, 3600))
    done_here = 0

    ok_n = fail_n = skip_n = 0
    for i, (l, vis_ok, is_zero, is_done) in enumerate(todo, 1):
        if app.stop_requested:
            break
        sid, unit = str(l.get("id")), int(l.get("_unit", 0))
        name = str(l.get("name", "?"))
        app.message_queue.put({"type": "lesson_progress", "lane": 0,
                               "loc": f"U{unit} {name}", "elapsed": 0,
                               "target": learn_sec, "timelitsec": 0})
        # ── S2 门禁 1：平台是否已经锁定我们（isPausing / 滑块）──
        try:
            blocked, why = welearn_check_gates(app.session, uid, cid)
        except Exception as e:
            blocked, why = False, ""
            app.message_queue.put({"type": "log_warning",
                                   "text": f"  ⚠ 闸门检查异常（继续跑）：{e}"})
        if blocked:
            app.message_queue.put({"type": "log_error", "text": f"🛑 {why}"})
            app.stop_requested = True
            break
        if not vis_ok:
            app.message_queue.put({
                "type": "log_warning",
                "text": f"⏭ U{unit} {name} 跳过：未开放（平台会拒绝写入）"})
            skip_n += 1
            app.message_queue.put({"type": "progress", "current": i, "total": len(todo)})
            continue

        app.message_queue.put({"type": "log",
                               "text": f"[{i}/{len(todo)}] U{unit} {name}"
                                       f"{'（修 0 分）' if is_zero else ''}"})
        ref = (f"https://welearn.sflep.com/Student/StudyCourse.aspx"
               f"?cid={cid}&classid={classid}&sco={sid}")
        try:
            r = app.session.post(AJAX_SCO_URL,
                                 data={"action": "startsco160928", "cid": cid,
                                       "scoid": sid, "uid": uid,
                                       "classid": classid, "tid": -1},
                                 headers=_build_headers(ref), timeout=30)
            body = _text(r)
            js = _last_json(body)
            if js.get("ret") != 0:
                app.message_queue.put({
                    "type": "log_error",
                    "text": f"  ✗ startsco 被拒：{body[:100]}"})
                fail_n += 1
                app.message_queue.put({"type": "progress", "current": i, "total": len(todo)})
                continue
        except Exception as e:
            app.message_queue.put({"type": "log_error", "text": f"  ✗ startsco 异常：{e}"})
            fail_n += 1
            app.message_queue.put({"type": "progress", "current": i, "total": len(todo)})
            continue

        def _cb(info, _u=unit, _n=name):
            app.message_queue.put({"type": "lesson_progress", "lane": 0,
                                   "loc": f"U{_u} {_n}",
                                   "elapsed": info.get("elapsed", 0),
                                   "target": info.get("target", 0), "timelitsec": 0})

        res = JP.submit_one(app.session, cid, uid, classid, sid, crate=crate,
                            learn_sec=learn_sec,
                            use_seconds=int(js.get("useSeconds") or 0),
                            timelitsec=int(js.get("timelitsec") or 0),
                            stop_check=lambda: app.stop_requested,
                            progress_cb=_cb)

        # ── S3（v4.6.6 修复）：必须发 lane_done ──
        #   _on_start_task 开跑前把 _done_count/_ok_count/_fail_count 归零，
        #   而这 5 个计数器**只由 lane_done 写入**（见 _handle_message）。
        #   日语模式以前不发这条消息 → 结果卡永远显示「0 节 · 成功 0 · 失败 0」，
        #   即使刚修了 12 节；_lane_state 的 done 也永不置 True，进度行的绿勾/✗ 失效。
        #   依据：docs/AUDIT_jp_result.md S3（:127-153）。
        #   字段照英语课 :2278-2290 的 lane_done 抄，selfcheck 用「回读 crate 不是 0」判。
        _after = None
        _selfcheck = None
        _detail = ""
        if res["ok"]:
            time.sleep(random.uniform(2.0, 3.0))
            st = JP.read_state(app.session, cid, uid, classid, unit, sid) or {}
            _after = str(st.get("crate"))
            if _after not in ("0", "0.0"):
                ok_n += 1
                _selfcheck = True
                _detail = f"平台 crate={_after}"
                app.message_queue.put({
                    "type": "log_success",
                    "text": f"  ✓ 题 {res['questions']}/{res['submitted']} · "
                            f"crate {l.get('crate')} → {_after} · {st.get('iscomplete')}"})
            else:
                # ★ S3 附带修正：回读仍是 0 就**不能**打绿勾说"完成"。
                #   旧版这里一律 log_success，等于假报成功（自检也永远看不出来）。
                fail_n += 1
                _selfcheck = False
                _detail = (f"平台回读 crate={_after}（仍是 0，这一节没修好）")
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f"  ⚠ 题 {res['questions']}/{res['submitted']} 已提交，"
                            f"但平台回读 crate 仍是 0 —— 这一节没修好"
                            f"（常见于题目做不了，或平台未接受这次提交）"})
        else:
            app.message_queue.put({
                "type": "log_error",
                "text": f"  ✗ {res['reason']}"})
            fail_n += 1
            _selfcheck = False
            _detail = res.get("reason", "")

        # ── S2 门禁 2：离开 SCO，清「待人工验证」标记（官方 EndSCO(true) 行为）──
        try:
            welearn_end_sco(app.session, uid)
        except Exception:
            pass

        # ── S2 门禁 3：单日额度记账（跨运行累计，与英语课同一本账）──
        try:
            if res["ok"]:
                _q = _quota_add(getattr(app, "_config", None), lessons=1,
                                seconds=int(learn_sec or 0))
                if _q["lessons"] % 5 == 0:
                    app.message_queue.put({
                        "type": "log",
                        "text": f'📒 今日累计 {_q["lessons"]} 节 / '
                                f'{_q["seconds"] // 60} 分钟'})
        except Exception:
            pass

        app.message_queue.put({
            "type": "lane_done", "lane": 0, "loc": f"U{unit} {name}",
            # S3：用引擎回传的真实停留秒数（jp_engine 现在会填 res["elapsed"]）
            "elapsed": int(res.get("elapsed") or learn_sec),
            "target": learn_sec,
            "verified": None, "base": 0, "capped": False,
            "way1": bool(res.get("way1")), "way2": bool(res.get("way2")),
            "auto_commit": False,
            "selfcheck": _selfcheck,
            "selfcheck_detail": _detail,
            "sco_type": "", "elements": int(res.get("questions", 0) or 0),
            "stopped": bool(app.stop_requested)})

        # ── S2 门禁 4/5：节间休息/长休息建议（v4.7.6：只提醒，不再 sleep 暂停）──
        done_here += 1
        if not app.stop_requested:
            if cooldown_every and done_here % cooldown_every == 0:
                rest = random.randint(cooldown_range[0], cooldown_range[1])
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'☕ 已连续完成 {done_here} 节，建议休息约 {rest}s '
                            f'（仅提醒，不暂停，继续运行）'})
            if big_every and done_here % big_every == 0 and not app.stop_requested:
                rest = random.randint(big_range[0], big_range[1])
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'🛋 已连续完成 {done_here} 节，建议长休息约 '
                            f'{rest // 60} 分钟（仅提醒，不暂停，继续运行）'})

        app.message_queue.put({"type": "progress", "current": i, "total": len(todo)})

    app.message_queue.put({"type": "log", "text": "─" * 55})
    app.message_queue.put({
        "type": "log_success" if fail_n == 0 else "log_warning",
        "text": f"📘 日语课完成：成功 {ok_n} · 失败 {fail_n} · 跳过 {skip_n}"})
    app.message_queue.put({"type": "curriculum_complete",
                           "way1_ok": ok_n, "way1_fail": fail_n,
                           "way2_ok": ok_n, "way2_fail": fail_n,
                           "stopped": app.stop_requested})


def thread_time_execute(app):
    """后台线程：刷时长（v3.6：心跳 20~32s、并发上限、结束校验）"""
    try:
        _time_worker(app)
    except Exception as e:
        app.message_queue.put({"type": "log_error", "text": f"✗ 任务异常终止：{e}"})
        app.message_queue.put({"type": "time_complete", "errors": 1, "stopped": app.stop_requested})
    finally:
        app.message_queue.put({"type": "task_finished"})


def _time_worker(app):
    cid, uid, classid = app.selected_cid, app.uid, app.classid
    inputtime = app.time_duration
    mode = app.time_mode
    # v4.7.6：并发不再强制封顶，只要求至少 1 路；路数偏多时提醒，不调低用户设定。
    max_threads = max(1, int(getattr(app, 'time_max_threads', 4) or 4))

    errors = []
    processed = 0

    # v4.6：时段窗口。v4.7.6：只提醒，不再拦截。
    _ok_win, _win_msg = in_active_window()
    if not _ok_win:
        app.message_queue.put({
            "type": "log_warning",
            "text": f"🕗 {_win_msg}仅提醒，不影响运行；将按你的设定继续。"})

    all_lessons, err = _collect_lessons(app, only_unfinished=False, refresh=True)
    if err:
        app.message_queue.put({"type": "log_error", "text": f"✗ {err}"})
    already_done = sum(1 for _i, c in all_lessons if _lesson_done(c))
    total = len(all_lessons)
    if total == 0:
        _sel = getattr(app, "_selected_scids", None)
        if _sel is not None and len(_sel) == 0:
            app.message_queue.put({"type": "log", "text": "没有勾选任何小节：点「选择小节…」勾上要跑的，再开始。"})
        else:
            app.message_queue.put({"type": "log", "text": "没有可处理的课时。"})
        app.message_queue.put({"type": "time_complete", "errors": 0, "stopped": False})
        return

    app.message_queue.put({"type": "progress", "current": 0, "total": total})
    app.message_queue.put({"type": "log_warning",
                           "text": f"⏱ 刷时长 | 共 {total} 个课时（已完成 {already_done}）| 并发 {max_threads}"})
    _used_today = _quota_today(getattr(app, "_config", None))["lessons"]
    _adv_level, _adv_text = _quota_advice_text(
        _used_today, int(getattr(app, "daily_lesson_cap", 24) or 0), total)
    if _adv_text:
        app.message_queue.put({"type": _adv_level, "text": _adv_text})
    if max_threads > 4:
        app.message_queue.put({
            "type": "log_warning",
            "text": f"ℹ️ {max_threads} 路并行：仅提醒，完成密度会更高；仍按你的设定运行，不会强制调低。"})

    cursor = [0]
    cursor_lock = threading.Lock()
    counter = [0]

    def next_item():
        with cursor_lock:
            if cursor[0] >= total:
                return None
            item = all_lessons[cursor[0]]
            cursor[0] += 1
            return item

    def lane(lane_id):
        session = _clone_session(app.session)
        # v4.7.6：取消强制错峰启动等待，按用户设定直接开始。
        while not app.stop_requested:
            item = next_item()
            if item is None:
                return
            unit_i, course = item
            learn = random.randint(inputtime[0], inputtime[1]) if mode == 2 else int(inputtime)
            _time_one(app, cid, uid, classid, unit_i, course, learn, errors,
                      lambda: counter[0], session=session)
            with cursor_lock:
                counter[0] += 1
                cur = counter[0]
            app.message_queue.put({"type": "progress", "current": cur, "total": total})

    threads = [threading.Thread(target=lane, args=(i,), daemon=True)
               for i in range(max_threads)]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive():
            t.join(timeout=1.0)
    processed = counter[0]
    app.message_queue.put({"type": "log",
                           "text": f'✅ 进度 {processed}/{total}｜剩余 {total - processed} 个'})

    app.message_queue.put({"type": "time_complete", "errors": len(errors),
                           "stopped": app.stop_requested})


def _time_one(app, cid, uid, classid, unit_i, course, learntime, errors, _processed, session=None):
    session = session or app.session
    loc = course.get("location", "?")
    scoid = course.get("id")
    app.message_queue.put({"type": "log", "text": f'[刷时长] {loc} → +{learntime}s 开始...'})
    try:
        blocked, why = welearn_check_gates(session, uid, cid)
        if blocked:
            app.message_queue.put({"type": "log_error", "text": f"🛑 {why}"})
            app.stop_requested = True
            return
        cmi = welearn_time_init(session, cid, uid, scoid)
        if cmi is None:
            app.message_queue.put({"type": "log_error", "text": f'  [失败] {loc} - 初始化学习数据失败'})
            errors.append(loc)
            return
        try:
            init_total = int(cmi.get('total_time') or 0)
        except (TypeError, ValueError):
            init_total = 0

        req = welearn_sco_requirements(session, cid, uid, classid, scoid)
        if req.get("timelitsec"):
            deficit = max(0, req["timelitsec"] - req["use_seconds"])
            if req["use_seconds"] >= req["timelitsec"]:
                app.message_queue.put({
                    "type": "log",
                    "text": f'  [跳过] {loc} 平台单节计时上限已满 {req["timelitsec"]}s，无需再刷'
                            f'（平台上限，不是本工具截断）'})
                return
            if deficit and deficit < learntime:
                # 平台单节计时最多只能到 timelitsec；按平台上限继续，并明确告知来源。
                app.message_queue.put({
                    "type": "log_warning",
                    "text": f'  [平台上限] {loc} 你设 {learntime}s，平台本节最多再计 {deficit}s；'
                            f'按平台上限继续（这是平台计时封顶，不是本工具截断）'})
                learntime = deficit

        welearn_time_heartbeat(session, cid, uid, scoid, "0", str(init_total))
        elapsed = 0
        hb_count = 0
        hb_fail = 0
        next_hb = _next_hb_gap(1)
        while elapsed < learntime:
            if app.stop_requested:
                app.message_queue.put({"type": "log_warning",
                                       "text": f'  ⏹ {loc} 中断于 {elapsed}/{learntime}s'})
                break
            time.sleep(_rand_delay(1.0, 0.15))
            elapsed += 1
            if elapsed >= next_hb:
                _ok = welearn_time_heartbeat(session, cid, uid, scoid, str(elapsed),
                                             str(init_total + elapsed), timelitsec=req.get("timelitsec", 0))
                hb_count += 1
                # v4.6：心跳失败不再静默空等，连续 3 次就停手（会话多半已经掉了）
                hb_fail = 0 if _ok else hb_fail + 1
                if hb_fail >= 3:
                    app.message_queue.put({"type": "log_error",
                                           "text": f'  ✗ {loc} 连续 {hb_fail} 次心跳无响应'
                                                   f'（会话可能过期/被顶掉），已停止本节'})
                    errors.append(loc)
                    break
                next_hb = elapsed + _next_hb_gap(hb_count)

        welearn_time_heartbeat(session, cid, uid, scoid, str(elapsed),
                               str(init_total + elapsed))
        hb_count += 1
        # ★ v4.6：刷时长模式只累计学时，**不碰完成状态**。
        #   旧版这里默认值写的是 'completed'/'100'——当 getscoinfo 读不到真实值时，
        #   就会把一节"没做过题"的课时标成已完成，正好造出"完成但无作答"的矛盾账。
        #   现在：读不到就保持 not_attempted / 0，只报学时。
        _prog = cmi.get('progress') or '0'
        # ★ v4.6.6（改动 1b，最高优先级）：这里以前写的是
        #       _crate = cmi.get('crate') or '0'
        #   平台的空值 '' 被 `or` 吞掉变成 "0"，再由下面的 _clamp 原样发出去 ——
        #   等于**主动把平台原本空着的 crate 改写成 "0"**。
        #   依据：docs/AUDIT_crate_result.md:549-580（Q4 限定 + 改动 1b）、
        #        docs/AUDIT_crate_ab_test.md:19-26（B 组实测：传空平台接受并存空，
        #        A 组实测：传 "0" 在 L1 也显示"无"，说明"0"是我们造的、不是平台的）。
        #   所以只区分「字段不存在(None)」与「值为空('')」：前者兜底，后者原样保留。
        _raw_crate = cmi.get('crate')
        _crate = '' if _raw_crate is None else str(_raw_crate).strip()
        # crate 收进 0~100（平台存过 900 这种值）；空值不再参与夹取
        if _crate:
            try:
                _crate = str(_clamp(int(float(_crate)), 0, 100))
            except (TypeError, ValueError):
                _crate = '0'
        _cstatus = cmi.get('cstatus') or 'not_attempted'
        ok = welearn_time_finalize(session, cid, uid, scoid,
                                   _prog, _crate, _cstatus,
                                   str(elapsed), str(init_total + elapsed))
        # 离开 SCO：清掉"待人工验证"标记（官方 EndSCO(true) 的行为）
        welearn_end_sco(session, uid)
        if ok:
            app.message_queue.put({"type": "log_success",
                                   "text": f'  [完成] {loc} (+{elapsed}s, {hb_count}次心跳, '
                                           f'累计{init_total + elapsed}s)｜完成状态保持 {_cstatus}'})
        else:
            app.message_queue.put({"type": "log_error", "text": f'  [失败] {loc} - 保存失败'})
            errors.append(loc)
    except Exception as e:
        app.message_queue.put({"type": "log_error", "text": f'  [异常] {loc} - {e}'})
        errors.append(loc)


def _load_config():
    """加载持久化配置"""
    try:
        if _os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {}

def _quota_today(cfg):
    """取当天的累计账本；跨天自动归零。"""
    today = time.strftime("%Y-%m-%d")
    q = (cfg or {}).get("daily_quota") or {}
    if q.get("date") != today:
        return {"date": today, "lessons": 0, "seconds": 0}
    return {"date": today, "lessons": int(q.get("lessons") or 0),
            "seconds": int(q.get("seconds") or 0)}


_QUOTA_LOCK = threading.Lock()


def _quota_add(cfg, lessons=0, seconds=0):
    """记一笔并落盘，返回最新账本（多路并发要串行，否则读-改-写丢更新）。"""
    with _QUOTA_LOCK:
        return _quota_add_locked(cfg, lessons, seconds)


def _quota_add_locked(cfg, lessons=0, seconds=0):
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


def _save_config(cfg):
    """保存持久化配置"""
    try:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        _os.replace(tmp, CONFIG_PATH)
    except Exception:
        pass


def _clone_session(src):
    """复制登录态到一个独立 Session。

    requests.Session 的连接池/CookieJar 不是线程安全的，多路并发必须各用各的；
    但 UA 与 Cookie 必须和主会话一致，否则就是「同一账号多个浏览器指纹」。
    """
    s = requests.Session()
    try:
        s.cookies.update(src.cookies.get_dict())
    except Exception:
        pass
    try:
        s.headers['User-Agent'] = _SESSION_PROFILE[0]
    except Exception:
        pass
    return s


def _sleep_interruptible(seconds, stop_check):
    """分段睡眠，停止时能在 1 秒内响应。"""
    waited = 0.0
    while waited < seconds:
        if stop_check():
            return False
        step = min(1.0, seconds - waited)
        time.sleep(step)
        waited += step
    return True


# ── GUI 主类 ──────────────────────────────────────────
class WelearnApp:
    def __init__(self):
        # 加载持久化配置
        self._config = _load_config()

        # 外观模式（从配置恢复，默认跟随系统）
        appearance = self._config.get("appearance", "System")
        ctk.set_appearance_mode(appearance)
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title(f"{APP_NAME_ZH} {VERSION_TAG}")
        self.root.geometry("1060x700")
        self.root.minsize(960, 640)

        # 语言（从配置恢复）
        self.lang = self._config.get("lang", "zh")

        # 应用状态
        self.session = requests.Session()
        self.message_queue = queue.Queue()
        self.stop_requested = False
        self.running = False

        # 课程数据
        self.courses = []
        self.units = []
        self.selected_cid = None
        self.selected_unit_idx = 0
        self.uid = None
        self.classid = None

        # 小节级勾选（v4.5）
        self._scope_cid = None            # 当前小节缓存属于哪门课
        self._scope_lessons = []          # 当前课程的小节列表（扁平 dict）
        self._selected_scids = None       # None=小节还没加载；set=已勾选的小节 id
        self._scope_customized = False    # 用户是否手动改过勾选（否则视为默认「全部未完成」）
        self._scope_loading = False
        self._lessons_by_cid = {}         # 每门课记住上次的勾选（切换课程不丢）
        self._scope_dialog = None         # 「选择小节…」弹窗（Toplevel）
        self._scope_dlg = None            # 弹窗内部状态
        self._adv_open = False            # 「高级设置」是否展开

        # 登录模式
        self.login_mode = "cookie"
        self.login_cookie = ""
        self.login_username = ""
        self.login_password = ""

        # 刷课参数（v4.7.6：以下均只是默认值/建议值，不构成强制拦截或截断）
        self.curriculum_rate = [80, 92]
        self.curriculum_random = True
        self.curriculum_duration = [600, 900]
        self.curriculum_max_threads = 4

        # 刷时长参数
        self.time_duration = [600, 900]
        self.time_mode = 2
        self.time_max_threads = 4

        # 节奏与配额建议（v4.7.6：全部只提醒，不拦截、不切片、不强制暂停）
        self.risk_preset = "safe"
        self.daily_lesson_cap = 24
        self.cooldown_every = 4
        self.cooldown_range = (400, 900)
        self.big_break_every = 12          # 每 N 节建议一次长休息（仅提醒）
        self.big_break_range = (1800, 3600)
        self.allow_offhours = True         # v4.7.6：兼容旧字段；时段只提醒，不再拦截
        # v4.6.4：允许对"已完成"的小节重刷。修 crate=0 的坏数据必须走这条路——
        # 旧版把已完成节直接从队列丢掉，用户勾了也跑不到。默认开，但要用户显式勾选才会处理。
        self.allow_redo_done = True
        # v4.6.6：日语课（pagecontrol 课件）每题停留秒数。
        # 日语课的 timelitsec 同样是"上限"，40 秒足够建立会话并被平台接受。
        self.jp_learn_sec = 40
        self.lesson_cap = 420            # 单节建议时长（秒），0=不提醒；v4.7.6 只提醒、不截断/不停表
        try:
            _saved_lesson_cap = int(self._config.get("lesson_cap", self.lesson_cap) or 0)
            if _saved_lesson_cap >= 0:
                self.lesson_cap = _saved_lesson_cap
        except (TypeError, ValueError):
            pass

        self._build_sidebar()
        self._build_content()
        self._build_statusbar()
        self._show_page("home")
        self.root.after(100, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-Return>", lambda _e: self._on_start_task())
        self.root.bind("<Escape>", lambda _e: self._on_stop() if self.running else None)

        # 免责声明（从配置检查是否跳过）
        if not self._config.get("disclaimer_skip", False):
            self.root.after(300, self._show_disclaimer)

    def _save_prefs(self):
        """保存当前偏好到配置文件"""
        self._config["lang"] = self.lang
        self._config["appearance"] = ctk.get_appearance_mode()
        try:
            self._config["preset"] = self.risk_preset
            self._config["daily_cap"] = self.daily_lesson_cap
            self._config["lesson_cap"] = self.lesson_cap
            self._config["rate"] = list(self.curriculum_rate) if isinstance(self.curriculum_rate, list) \
                else self.curriculum_rate
            self._config["ratio_random"] = self.curriculum_random
        except Exception:
            pass
        _save_config(self._config)

    def _on_cap_change(self, choice):
        if choice.startswith("不提醒") or choice.startswith("不设上限"):
            self.lesson_cap = 0
        else:
            self.lesson_cap = int(choice.split()[0]) * 60
        if self.lesson_cap:
            self._log(f"ℹ️ 单节提醒线 {self.lesson_cap // 60} 分钟：仅提醒，"
                      f"不会截断目标时长或停表。",
                      "log_warning" if self.lesson_cap < 180 else "log")
        else:
            self._log("ℹ️ 已关闭单节提醒。", "log")
        self._save_prefs()

    def _refresh_stat_line(self):
        try:
            done = int(getattr(self, "_done_count", 0) or 0)
            running = int(getattr(self, "_running_n", 0) or 0)
            waiting = max(0, int(getattr(self, "_task_total", 0) or 0) - done - running)
            self.stat_line.configure(text=f"已完成 {done} · 进行中 {running} · 待处理 {waiting}")
        except Exception:
            pass

    def _refresh_scrollregion(self):
        """CTkScrollableFrame 在子控件后加时不会自动扩高，这里手动重算一次。"""
        try:
            self.home_scroll.update_idletasks()
            canvas = self.home_scroll._parent_canvas
            bbox = canvas.bbox("all")
            if bbox:
                canvas.configure(scrollregion=bbox)
        except Exception:
            pass

    def _ensure_lane_row(self, lane_id):
        """按需创建一路的进度行。"""
        if lane_id in self.lane_rows:
            return self.lane_rows[lane_id]
        if self.lane_empty.winfo_ismapped():
            self.lane_empty.pack_forget()
        row = ctk.CTkFrame(self.lane_area, fg_color="transparent", height=26)
        row.pack(fill="x", pady=1)
        row.pack_propagate(False)
        dot = ctk.CTkLabel(row, text="●", width=14, font=ctk.CTkFont(size=11),
                           text_color=("#94a3b8", "#64748b"))
        dot.pack(side="left")
        name = ctk.CTkLabel(row, text=f"L{lane_id + 1}", width=104, anchor="w",
                            font=ctk.CTkFont(size=11))
        name.pack(side="left", padx=(2, 6))
        bar = GradientBar(row, width=136, height=8, radius=4, animate=True)
        bar.pack(side="left")
        pct = ctk.CTkLabel(row, text="0%", width=34, font=ctk.CTkFont(size=10),
                           text_color=("#64748b", "#8aa0c0"))
        pct.pack(side="left", padx=(6, 0))
        info = ctk.CTkLabel(row, text="", anchor="w", font=ctk.CTkFont(size=10),
                            text_color=("#94a3b8", "#5f7396"))
        info.pack(side="left", padx=(6, 0))
        # v4.8.3：把整行 Frame 也存进去——_on_start_task 清理旧行时要销毁整行，
        # 之前 dict 里没有 "row"，KeyError 被吞，旧行就残留叠加成两层三路。
        self.lane_rows[lane_id] = {"row": row, "dot": dot, "name": name,
                                   "bar": bar, "pct": pct, "info": info}
        self._refresh_scrollregion()
        return self.lane_rows[lane_id]

    def _render_lanes(self):
        """把 _lane_state 画成每路一行：状态点 + 节名 + 进度条 + 已学/目标 + 剩余。"""
        if not hasattr(self, "lane_rows"):
            return
        now = time.time()
        running = getattr(self, "running", False)
        stalled = []
        for lane_id in sorted(self._lane_state.keys()):
            st = self._lane_state[lane_id]
            w = self._ensure_lane_row(lane_id)
            loc = (st.get("loc") or "?")
            loc_short = loc if len(loc) <= 18 else loc[:17] + "…"
            el = int(st.get("elapsed") or 0)
            tg = max(1, int(st.get("target") or 1))
            pct = min(100, int(el * 100 / tg))
            w["name"].configure(text=f"L{lane_id + 1}  {loc_short}")
            w["bar"].set(pct / 100.0)
            w["pct"].configure(text=f"{pct}%")
            if st.get("done"):
                # ★ v4.6.2：这里以前不分青红皂白写"已完成"，哪怕自检失败、
                #   哪怕 way1/way2 都失败，界面照样绿勾。这就是"刷了几遍显示已完成、
                #   平台侧还是未完成"的直接来源。现在按自检结果如实显示。
                # ★ v4.8.2：跳过/停止/异常也要按真实结果画，不能统一画成“平台未确认”或绿勾。
                _sc = st.get("selfcheck")
                if st.get("unsupported"):
                    w["dot"].configure(text="⏭", text_color=("#64748b", "#94a3b8"))
                    w["bar"].set(1.0)
                    w["pct"].configure(text="跳过")
                    w["info"].configure(text="这节做不了（未提交）")
                elif st.get("stopped"):
                    w["dot"].configure(text="⏹", text_color=("#b45309", "#f0a35e"))
                    w["bar"].set(1.0)
                    w["pct"].configure(text="未完成")
                    w["info"].configure(text="已停止（未完成）")
                    if hasattr(w["bar"], "set_colors"):
                        w["bar"].set_colors(("#f0b45f", "#e38b3c", "#d4742a"))
                elif _sc is False:
                    w["dot"].configure(text="✗", text_color=("#dc2626", "#f87171"))
                    w["bar"].set(1.0)
                    w["pct"].configure(text="100%")
                    w["info"].configure(text=st.get("error_text") or "平台未确认")
                    if hasattr(w["bar"], "set_colors"):
                        w["bar"].set_colors(("#e2705c", "#d95b48", "#c94a3c"))
                elif _sc is None:
                    w["dot"].configure(text="?", text_color=("#d97706", "#fbbf24"))
                    w["bar"].set(1.0)
                    w["pct"].configure(text="100%")
                    w["info"].configure(text="已提交·未核实")
                    if hasattr(w["bar"], "set_colors"):
                        w["bar"].set_colors(("#f0b45f", "#e38b3c", "#d4742a"))
                else:
                    w["dot"].configure(text="●", text_color=("#16a34a", "#4ade80"))
                    w["bar"].set(1.0)
                    w["pct"].configure(text="100%")
                    w["info"].configure(text="已完成")
                    if hasattr(w["bar"], "set_colors"):
                        w["bar"].set_colors(("#39d0a6", "#33c7b8", "#2fb3c9"))
                continue
            idle = now - float(st.get("ts") or now)
            if hasattr(w["bar"], "set_colors"):
                if idle > UI_HB_STALL:
                    w["bar"].set_colors(("#e2705c", "#d95b48", "#c94a3c"))
                elif idle > UI_HB_SLOW:
                    w["bar"].set_colors(("#f0b45f", "#e38b3c", "#d4742a"))
                else:
                    w["bar"].set_colors(("#4cc9d6", "#5b8def", "#8b7cf0"))
            eta = max(0, tg - el)
            clock = f"{el // 60:02d}:{el % 60:02d}/{tg // 60:02d}:{tg % 60:02d}"
            if running and idle > UI_HB_STALL:
                w["dot"].configure(text="◆", text_color=("#b45309", "#f0a35e"))
                w["info"].configure(text=f"疑似中断 {int(idle)}s")
                stalled.append(f"L{lane_id + 1}")
            elif running and idle > UI_HB_SLOW:
                w["dot"].configure(text="◆", text_color=("#d97706", "#fbbf24"))
                w["info"].configure(text=f"心跳偏慢 {int(idle)}s")
                stalled.append(f"L{lane_id + 1}")
            elif running and idle > UI_HB_WAIT:
                w["dot"].configure(text="◐", text_color=("#5b8def", "#7fa2f0"))
                w["info"].configure(text=f"{clock} 等下次心跳 {int(idle)}s")
            else:
                w["dot"].configure(text="●", text_color=("#4cc9d6", "#5b8def"))
                w["info"].configure(text=clock)

        if stalled:
            self.stall_label.configure(
                text=f"{'、'.join(stalled)} 已 {UI_HB_SLOW}s 以上没有心跳 · "
                     f"超过 {UI_HB_STALL}s 可停止并重试该节")
        else:
            self.stall_label.configure(text="")

        n_lane = len(self._lane_state)
        self._running_n = sum(1 for v in self._lane_state.values() if not v.get("done"))
        self._refresh_stat_line()
        if n_lane == 0 and not self.lane_empty.winfo_ismapped():
            self.lane_empty.pack(anchor="w", pady=(2, 6))

    def _tick_progress(self):
        """每 2 秒刷新一次状态点与停留时长（只在运行时有意义）。"""
        try:
            if getattr(self, "running", False):
                self._render_lanes()
                self.root.after(2000, self._tick_progress)
        except Exception:
            pass

    def _tick_mascot(self):
        """idle 动效：6 帧循环，运行中稍快一点（像在陪你干活）。"""
        try:
            self._anim_i = (self._anim_i + 1) % len(self._anim_imgs)
            self.mascot_label.configure(image=self._anim_imgs[self._anim_i])
        except Exception:
            return
        delay = 150 if getattr(self, "running", False) else 240
        self.root.after(delay, self._tick_mascot)

    # ═══ 侧边栏 ═══════════════════════════════════════
    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self.root, width=300, corner_radius=0,
                                     fg_color=("#1a1a2e", "#0d1117"))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # ── 侧边栏立绘：循环播放的 idle 动效（不标注角色名） ──
        mascot_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        mascot_frame.pack(fill="x", padx=20, pady=(18, 4))
        try:
            badge = ctk.CTkFrame(mascot_frame, corner_radius=28,
                                 fg_color=("#e8eefc", "#0e1730"),
                                 border_width=1, border_color=("#b9c8f2", "#26406f"))
            badge.pack(anchor="center")
            self._anim_imgs = []
            for name in _ANIM_FRAMES:
                p = _asset(name)
                if _os.path.exists(p):
                    self._anim_imgs.append(ctk.CTkImage(Image.open(p), size=(112, 112)))
            self._mascot_img = self._anim_imgs[0] if self._anim_imgs else None
            self.mascot_label = ctk.CTkLabel(badge, image=self._mascot_img, text="")
            self.mascot_label.pack(padx=8, pady=8)
            if len(self._anim_imgs) > 1:
                self._anim_i = 0
                self.root.after(220, self._tick_mascot)
        except Exception:
            ctk.CTkLabel(mascot_frame, text="🐳", font=ctk.CTkFont(size=48)).pack(anchor="center")

        # 分隔线 + 导航按钮区
        nav_header = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        nav_header.pack(fill="x", padx=12, pady=(10, 5))
        ctk.CTkFrame(nav_header, height=1, fg_color=("#30363d", "#21262d")).pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(nav_header, text="导航", font=ctk.CTkFont(size=10),
                     text_color=("#484f58", "#484f58")).pack(anchor="w")

        nav_items = [
            ("home", "🏠  主页"),
            ("donate", "☕  赞助"),
            ("help", "📖  帮助"),
            ("settings", "⚙️  设置"),
        ]
        self.nav_buttons = {}
        for key, label in nav_items:
            btn = ctk.CTkButton(self.sidebar, text=label, width=270, height=36,
                               corner_radius=8,
                               fg_color="transparent",
                               text_color=("#8b949e", "#8b949e"),
                               hover_color=("#30363d", "#21262d"),
                               font=ctk.CTkFont(size=12),
                               anchor="w",
                               command=lambda k=key: self._show_page(k))
            btn.pack(pady=1, padx=15)
            self.nav_buttons[key] = btn

        # ── 日志区（填满剩余侧边栏空间） ──
        log_header = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        log_header.pack(fill="x", padx=15, pady=(10, 0))
        ctk.CTkFrame(log_header, height=1, fg_color=("#30363d", "#21262d")).pack(fill="x", pady=(0, 6))
        title_row = ctk.CTkFrame(log_header, fg_color="transparent")
        title_row.pack(fill="x")
        ctk.CTkLabel(title_row, text="📋 运行日志",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=("#8b949e", "#8b949e")).pack(side="left")
        ctk.CTkButton(title_row, text="清空", width=44, height=20, corner_radius=6,
                      fg_color="transparent", hover_color=("#30363d", "#21262d"),
                      text_color=("#64748b", "#8b949e"),
                      font=ctk.CTkFont(size=10),
                      command=self._clear_log).pack(side="right", padx=(4, 0))
        ctk.CTkButton(title_row, text="导出", width=44, height=20, corner_radius=6,
                      fg_color="transparent", hover_color=("#30363d", "#21262d"),
                      text_color=("#64748b", "#8b949e"),
                      font=ctk.CTkFont(size=10),
                      command=self._export_log).pack(side="right")

        self.log_text = ctk.CTkTextbox(self.sidebar, wrap="word",
                                        font=ctk.CTkFont(size=11),
                                        fg_color=("#0d1117", "#0d1117"))
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(4, 0))
        self.log_text.configure(state="disabled")
        self._setup_log_tags()

        # 底部：状态 + 版本（紧凑一行）
        bottom_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        bottom_frame.pack(side="bottom", fill="x", padx=15, pady=(4, 10))
        ctk.CTkFrame(bottom_frame, height=1, fg_color=("#30363d", "#21262d")).pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(bottom_frame, text=f"{VERSION_TAG} · 免费开源",
                     font=ctk.CTkFont(size=9),
                     text_color=("#484f58", "#484f58")).pack(anchor="w")

    # ═══ 内容区 ═══════════════════════════════════════
    def _build_content(self):
        self.content_area = ctk.CTkFrame(self.root, fg_color="transparent")
        self.content_area.pack(side="left", fill="both", expand=True)

        self.pages = {}
        self._build_home_page()
        self._build_donate_page()
        self._build_help_page()
        self._build_settings_page()

    def _show_page(self, name):
        for key, frame in self.pages.items():
            frame.pack_forget()
        self.pages[name].pack(fill="both", expand=True, padx=(0, 0), pady=0)

        for key, btn in self.nav_buttons.items():
            if key == name:
                btn.configure(fg_color=("#30363d", "#21262d"),
                              text_color=("#f0abfc", "#c084fc"))
            else:
                btn.configure(fg_color="transparent",
                              text_color=("#8b949e", "#8b949e"))

    # ═══ 主页 ═════════════════════════════════════════
    def _build_home_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.pages["home"] = page

        # 可滚动容器（解决内容溢出问题）
        self.home_scroll = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.home_scroll.pack(fill="both", expand=True)

        # ── 顶部标题 + 渐变条 ──
        hero = ctk.CTkFrame(self.home_scroll, corner_radius=0, fg_color="transparent")
        self.hero_frame = hero
        hero.pack(fill="x", padx=12, pady=(10, 2))
        try:
            self._strip_src = Image.open(_asset("strip.png")).convert("RGB")
            self.strip_label = ctk.CTkLabel(hero, text="", height=8)
            self.strip_label.pack(fill="x", pady=(0, 10))

            def _strip_once():
                """只按当前宽度画一次，避免 Configure 递归把 GDI 资源耗光。"""
                try:
                    w = max(240, min(1200, hero.winfo_width()))
                    img = self._strip_src.resize((w, 8), Image.LANCZOS)
                    self._strip_img = ctk.CTkImage(img, size=(w, 8))
                    self.strip_label.configure(image=self._strip_img)
                except Exception:
                    pass

            self.root.after(150, _strip_once)
        except Exception:
            pass

        ctk.CTkLabel(hero, text="WE·LEARN 学习助手",
                     font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=("#1b2a4a", "#e9f1ff")).pack(anchor="w")
        ctk.CTkLabel(hero, text="完成看题目 · 学时自己定 · 多路并行 · 提交后回读校验",
                     font=ctk.CTkFont(size=11),
                     text_color=("#5b7099", "#8aa4c8")).pack(anchor="w", pady=(3, 2))

        # ── 安全节奏卡片（v3.6）──
        self.risk_frame = ctk.CTkFrame(self.home_scroll, corner_radius=12,
                                       fg_color=("#fffbeb", "#241d10"),
                                       border_width=1,
                                       border_color=("#fde68a", "#6b5320"))
        self.risk_frame.pack(fill="x", padx=10, pady=(5, 3))

        head = ctk.CTkFrame(self.risk_frame, fg_color="transparent")
        head.pack(fill="x", padx=15, pady=(12, 2))
        ctk.CTkLabel(head, text="🛡 节奏与风险", font=ctk.CTkFont(size=15, weight="bold")
                     ).pack(side="left")
        self.preset_label = ctk.CTkLabel(head, text="", font=ctk.CTkFont(size=11),
                                         text_color=("#92400e", "#d6b370"))
        self.preset_label.pack(side="right")

        ctk.CTkLabel(self.risk_frame,
                     text="· 平台记两笔账：完成看提交（好拿），学时由它自己数秒（报多少都不认）；\n"
                          "  同时开几路是把总时间摊薄的唯一办法。",
                     font=ctk.CTkFont(size=11), justify="left",
                     text_color=("#78350f", "#c9b48a")
                     ).pack(anchor="w", padx=15, pady=(0, 2))

        preset_row = ctk.CTkFrame(self.risk_frame, fg_color="transparent")
        preset_row.pack(fill="x", padx=15, pady=(0, 6))
        self.preset_seg = ctk.CTkSegmentedButton(
            preset_row, values=["安全（推荐）", "标准", "极速（不推荐）"],
            command=self._on_preset_change, height=30)
        self.preset_seg.pack(side="left")
        self.preset_seg.set("安全（推荐）")
        ctk.CTkLabel(preset_row, text="  并行 = 多开",
                     font=ctk.CTkFont(size=10), text_color=("#92400e", "#a08a63")).pack(side="left")

        # 当前档的白话说明（原来 note 字段写了却从没显示过，等于死数据）
        self.preset_note = ctk.CTkLabel(self.risk_frame, text="", font=ctk.CTkFont(size=11),
                                        justify="left", wraplength=620,
                                        text_color=("#78350f", "#c9b48a"))
        self.preset_note.pack(anchor="w", padx=15, pady=(0, 2))

        self.estimate_label = ctk.CTkLabel(self.risk_frame, text="", font=ctk.CTkFont(size=11),
                                           justify="left", wraplength=620,
                                           text_color=("#78350f", "#c9b48a"))
        self.estimate_label.pack(anchor="w", padx=15, pady=(0, 12))

        # ── 登录面板 ──
        self.login_frame = ctk.CTkFrame(self.home_scroll, corner_radius=12,
                                         fg_color=("#f8fafc", "#1e293b"),
                                         border_width=1,
                                         border_color=("#e2e8f0", "#334155"))
        self.login_frame.pack(fill="x", padx=10, pady=(5, 3))

        ctk.CTkLabel(self.login_frame, text="🔑 登录方式",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=15, pady=(12, 5))

        mode_frame = ctk.CTkFrame(self.login_frame, fg_color="transparent")
        mode_frame.pack(fill="x", padx=15, pady=(0, 5))
        self.login_mode_var = ctk.StringVar(value="cookie")
        ctk.CTkRadioButton(mode_frame, text="Cookie 登录（推荐）",
                           variable=self.login_mode_var, value="cookie",
                           command=self._on_login_mode_change).pack(side="left", padx=(0, 20))
        ctk.CTkRadioButton(mode_frame, text="账号密码登录（实验性）",
                           variable=self.login_mode_var, value="password",
                           command=self._on_login_mode_change).pack(side="left")

        # Cookie 输入（使用 Textbox 避免大段 JSON 粘贴卡顿）
        self.cookie_panel = ctk.CTkFrame(self.login_frame, fg_color="transparent")
        self.cookie_panel.pack(fill="x", padx=15, pady=(5, 5))
        ctk.CTkLabel(self.cookie_panel, text="Cookie:").pack(anchor="w")
        self.cookie_entry = ctk.CTkTextbox(self.cookie_panel, height=60, wrap="word",
                                            font=ctk.CTkFont(size=11))
        self.cookie_entry.pack(fill="x", padx=(0, 0), pady=(2, 5))
        self.btn_login = ctk.CTkButton(self.cookie_panel, text="登录", width=100, command=self._on_login)
        self.btn_login.pack(anchor="e")

        # 密码输入（初始隐藏）
        self.password_panel = ctk.CTkFrame(self.login_frame, fg_color="transparent")
        self.username_entry = ctk.CTkEntry(self.password_panel, placeholder_text="账号", width=200)
        self.username_entry.pack(side="left", padx=(0, 10))
        self.password_entry = ctk.CTkEntry(self.password_panel, placeholder_text="密码", show="●", width=200)
        self.password_entry.pack(side="left", padx=(0, 10))
        self.btn_password_login = ctk.CTkButton(self.password_panel, text="登录", width=100, command=self._on_login)
        self.btn_password_login.pack(side="left")

        self.login_status = ctk.CTkLabel(self.login_frame, text="未登录", text_color="gray")
        self.login_status.pack(anchor="w", padx=15, pady=(0, 10))

        # ── 课程选择 ──
        self.course_frame = ctk.CTkFrame(self.home_scroll, corner_radius=12,
                                          fg_color=("#f8fafc", "#1e293b"),
                                          border_width=1,
                                          border_color=("#e2e8f0", "#334155"))

        row1 = ctk.CTkFrame(self.course_frame, fg_color="transparent")
        row1.pack(fill="x", padx=15, pady=(10, 5))
        ctk.CTkLabel(row1, text="选择课程:", width=70).pack(side="left")
        self.course_menu = ctk.CTkOptionMenu(row1, values=["请先登录"], width=400,
                                             command=self._on_course_selected)
        self.course_menu.pack(side="left", padx=(10, 10))
        self.btn_refresh = ctk.CTkButton(row1, text="刷新", width=60, command=self._on_refresh, state="disabled")
        self.btn_refresh.pack(side="left")

        row2 = ctk.CTkFrame(self.course_frame, fg_color="transparent")
        row2.pack(fill="x", padx=15, pady=(0, 4))
        ctk.CTkLabel(row2, text="选择范围:", width=70).pack(side="left")
        self.scope_label = ctk.CTkLabel(row2, text="请先选择课程", anchor="w",
                                        font=ctk.CTkFont(size=12))
        self.scope_label.pack(side="left", padx=(10, 10))
        self.btn_scope = ctk.CTkButton(row2, text="选择小节…", width=110, height=28,
                                       state="disabled", command=self._open_scope_dialog)
        self.btn_scope.pack(side="left")
        ctk.CTkLabel(self.course_frame,
                     text="默认勾上全部「未完成」的小节；点「选择小节…」可按单元、关键字逐节挑。",
                     font=ctk.CTkFont(size=10), text_color=("#64748b", "#7c8db5")
                     ).pack(anchor="w", padx=15, pady=(0, 8))

        # ── 任务设置面板（v3.3: 整合刷课+刷时长） ──
        self.task_frame = ctk.CTkFrame(self.home_scroll, corner_radius=12,
                                        fg_color=("#f8fafc", "#1e293b"),
                                        border_width=1,
                                        border_color=("#e2e8f0", "#334155"))
        self.task_frame.pack(fill="x", padx=10, pady=5)

        # 模式选择
        mode_header = ctk.CTkFrame(self.task_frame, fg_color="transparent")
        mode_header.pack(fill="x", padx=15, pady=(12, 8))
        ctk.CTkLabel(mode_header, text="⚡ 任务模式", font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w")

        self.task_mode_var = ctk.StringVar(value="curriculum")
        mode_row = ctk.CTkFrame(self.task_frame, fg_color="transparent")
        mode_row.pack(fill="x", padx=15, pady=(0, 8))
        ctk.CTkRadioButton(mode_row, text="刷课并计时 · 做题 + 留记录 + 补学时",
                           variable=self.task_mode_var, value="curriculum",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="只刷课 · 30~45 秒/节，只把完成度做上去",
                           variable=self.task_mode_var, value="lessononly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="仅刷时长 · 不动题目，只补学习时长",
                           variable=self.task_mode_var, value="timeonly",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)
        ctk.CTkRadioButton(mode_row, text="日语课 · pagecontrol 课件（自动识别并修复 0 分记录）",
                           variable=self.task_mode_var, value="japanese",
                           command=self._on_task_mode_change).pack(anchor="w", pady=2)

        # 一句话说明当前模式会做什么（跟着单选项变）
        self.mode_hint = ctk.CTkLabel(
            mode_row, text="", font=ctk.CTkFont(size=11), justify="left", wraplength=460, anchor="w",
            text_color=("#64748b", "#8aa4c8"))
        self.mode_hint.pack(fill="x", pady=(4, 0))
        self._update_mode_hint()

        # 分隔线
        ctk.CTkFrame(self.task_frame, height=1, fg_color=("#e2e8f0", "#334155")).pack(fill="x", padx=15)

        # ── 高级设置（默认折叠：当前档位已把常用参数配好） ──
        self.adv_toggle_btn = ctk.CTkButton(
            self.task_frame, text="⚙ 高级设置  ▸", anchor="w",
            height=30, corner_radius=6, fg_color="transparent",
            hover_color=("#e2e8f0", "#26334d"), text_color=("#475569", "#9fb3d1"),
            font=ctk.CTkFont(size=12), command=self._toggle_adv_settings)
        self.adv_toggle_btn.pack(fill="x", padx=15, pady=(4, 2))

        self.adv_frame = ctk.CTkFrame(self.task_frame, fg_color="transparent")

        # ── 正确率设置（仅刷课模式显示） ──
        self.rate_panel = ctk.CTkFrame(self.adv_frame, fg_color="transparent")
        self.rate_panel.pack(fill="x", padx=15, pady=(6, 0))
        ctk.CTkLabel(self.rate_panel, text="正确率设置",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", pady=(0, 8))

        self.rate_var = ctk.StringVar(value="random")
        fixed_frame = ctk.CTkFrame(self.rate_panel, fg_color="transparent")
        fixed_frame.pack(fill="x", pady=1)
        ctk.CTkRadioButton(fixed_frame, text="固定:", variable=self.rate_var, value="fixed",
                           command=self._on_rate_mode_change).pack(side="left")
        self.fixed_rate_entry = ctk.CTkEntry(fixed_frame, width=65, placeholder_text="88")
        self.fixed_rate_entry.pack(side="left", padx=5)
        self.fixed_rate_entry.insert(0, "88")
        ctk.CTkLabel(fixed_frame, text="%").pack(side="left")

        rand_frame = ctk.CTkFrame(self.rate_panel, fg_color="transparent")
        rand_frame.pack(fill="x", pady=1)
        ctk.CTkRadioButton(rand_frame, text="随机:", variable=self.rate_var, value="random",
                           command=self._on_rate_mode_change).pack(side="left")
        self.rand_min_entry = ctk.CTkEntry(rand_frame, width=55, placeholder_text="80")
        self.rand_min_entry.pack(side="left", padx=5)
        self.rand_min_entry.insert(0, "80")
        ctk.CTkLabel(rand_frame, text="~").pack(side="left")
        self.rand_max_entry = ctk.CTkEntry(rand_frame, width=55, placeholder_text="92")
        self.rand_max_entry.pack(side="left", padx=5)
        self.rand_max_entry.insert(0, "92")
        ctk.CTkLabel(rand_frame, text="%").pack(side="left")
        for _e in (self.fixed_rate_entry, self.rand_min_entry, self.rand_max_entry):
            _e.bind("<KeyRelease>", self._on_rate_key)
            _e.bind("<FocusOut>", self._on_rate_key)
        self._on_rate_mode_change()

        # ── 时长 + 线程（共享） ──
        ctk.CTkFrame(self.adv_frame, height=1, fg_color=("#e2e8f0", "#334155")).pack(fill="x", padx=15, pady=(6, 0))

        shared_panel = ctk.CTkFrame(self.adv_frame, fg_color="transparent")
        self.shared_panel = shared_panel
        shared_panel.pack(fill="x", padx=15, pady=(10, 5))
        ctk.CTkLabel(shared_panel, text="时长与并发设置",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", pady=(0, 8))

        ctk.CTkLabel(shared_panel,
                     text="课时时长 = 每节大概学多久（按设定随机取区间）；平台计时上限到点会自动停表，本工具不截断",
                     font=ctk.CTkFont(size=10), text_color=("#64748b", "#7c8db5")
                     ).pack(anchor="w", pady=(0, 6))

        time_mode_row = ctk.CTkFrame(shared_panel, fg_color="transparent")
        time_mode_row.pack(fill="x", pady=1)
        self.time_var = ctk.StringVar(value="random")
        ctk.CTkRadioButton(time_mode_row, text="固定:", variable=self.time_var, value="fixed",
                           command=self._on_time_mode_change).pack(side="left")
        self.fixed_time_entry = ctk.CTkEntry(time_mode_row, width=65, placeholder_text="720")
        self.fixed_time_entry.pack(side="left", padx=5)
        self.fixed_time_entry.insert(0, "720")
        ctk.CTkLabel(time_mode_row, text="秒/课").pack(side="left")

        rand_time_row = ctk.CTkFrame(shared_panel, fg_color="transparent")
        rand_time_row.pack(fill="x", pady=1)
        ctk.CTkRadioButton(rand_time_row, text="随机:", variable=self.time_var, value="random",
                           command=self._on_time_mode_change).pack(side="left")
        self.time_min_entry = ctk.CTkEntry(rand_time_row, width=55, placeholder_text="1800")
        self.time_min_entry.pack(side="left", padx=5)
        self.time_min_entry.insert(0, "1800")
        ctk.CTkLabel(rand_time_row, text="~").pack(side="left")
        self.time_max_entry = ctk.CTkEntry(rand_time_row, width=55, placeholder_text="1860")
        self.time_max_entry.pack(side="left", padx=5)
        self.time_max_entry.insert(0, "1860")
        ctk.CTkLabel(rand_time_row, text="秒/课").pack(side="left")
        self._on_time_mode_change()

        thread_row = ctk.CTkFrame(shared_panel, fg_color="transparent")
        thread_row.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(thread_row, text="并发路数:").pack(side="left")
        self.threads_entry = ctk.CTkEntry(thread_row, width=55, placeholder_text="4")
        self.threads_entry.pack(side="left", padx=5)
        self.threads_entry.insert(0, "4")
        ctk.CTkLabel(thread_row, text="（每路独立计时；建议 3~4 路，仅提醒，不限制）",
                     font=ctk.CTkFont(size=10), text_color=("#64748b", "#7c8db5")).pack(side="left")

        cap_row = ctk.CTkFrame(shared_panel, fg_color="transparent")
        cap_row.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(cap_row, text="单节提醒:", font=ctk.CTkFont(size=11)).pack(side="left")
        self.cap_menu = ctk.CTkOptionMenu(
            cap_row,
            values=["3 分钟", "5 分钟", "7 分钟", "10 分钟",
                    "15 分钟", "20 分钟", "不提醒"],
            width=132, height=26, font=ctk.CTkFont(size=11),
            command=self._on_cap_change)
        self.cap_menu.pack(side="left", padx=6)
        _cap = int(getattr(self, "lesson_cap", 420) or 0)
        if _cap == 420:
            _cap_label = "7 分钟"
        elif _cap:
            _cap_label = f"{_cap // 60} 分钟"
        else:
            _cap_label = "不提醒"
        self.cap_menu.set(_cap_label)
        ctk.CTkLabel(cap_row, text="（只提醒，不截断/不停表）",
                     font=ctk.CTkFont(size=10), text_color=("#64748b", "#7c8db5")).pack(side="left")

        # ── 开始按钮 + 进度 ──
        btn_row = ctk.CTkFrame(self.task_frame, fg_color="transparent")
        btn_row.pack(fill="x", padx=15, pady=(12, 5))
        self.btn_start_task = ctk.CTkButton(btn_row, text="🚀 开始运行",
                                            fg_color=("#3f6ee0", "#2f5bd0"),
                                            hover_color=("#3560cc", "#3d6ee6"),
                                            height=42, width=180, corner_radius=8,
                                            font=ctk.CTkFont(size=14, weight="bold"),
                                            command=self._on_start_task)
        self.btn_start_task.pack(side="left")

        # ── 运行状态卡片 ──
        progress_frame = ctk.CTkFrame(self.task_frame, corner_radius=12,
                                      fg_color=("#ffffff", "#0d1626"),
                                      border_width=1, border_color=("#e2e8f0", "#1b2740"))
        progress_frame.pack(fill="x", padx=15, pady=(10, 10))
        self.prog_frame = progress_frame

        head = ctk.CTkFrame(progress_frame, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(12, 0))
        ctk.CTkLabel(head, text="运行状态", font=ctk.CTkFont(size=13, weight="bold")
                     ).pack(side="left")
        self.prog_badge = ctk.CTkLabel(head, text="空闲", font=ctk.CTkFont(size=11),
                                       text_color=("#64748b", "#8aa0c0"),
                                       fg_color=("#f1f5f9", "#16233a"), corner_radius=9,
                                       padx=9, pady=2)
        self.prog_badge.pack(side="right")

        # 总进度：大百分比 + ETA
        total_row = ctk.CTkFrame(progress_frame, fg_color="transparent")
        total_row.pack(fill="x", padx=14, pady=(8, 0))
        self.prog_pct = ctk.CTkLabel(total_row, text="0%", font=ctk.CTkFont(size=26, weight="bold"),
                                     text_color=("#1b2a4a", "#e9f1ff"))
        self.prog_pct.pack(side="left")
        self.task_progress_label = ctk.CTkLabel(total_row, text="尚未开始",
                                                font=ctk.CTkFont(size=11),
                                                text_color=("#64748b", "#8aa0c0"))
        self.task_progress_label.pack(side="left", padx=(10, 0), pady=(8, 0))
        self.eta_label = ctk.CTkLabel(total_row, text="", font=ctk.CTkFont(size=11),
                                      text_color=("#64748b", "#8aa0c0"))
        self.eta_label.pack(side="right", pady=(8, 0))

        self.task_progress_bar = GradientBar(progress_frame, width=520, height=14,
                                             radius=7, animate=True)
        self.task_progress_bar.pack(fill="x", padx=14, pady=(6, 8))

        # 统计行（单行文本，避免窄窗口下被裁）
        self.stat_line = ctk.CTkLabel(progress_frame, text="已完成 0 · 进行中 0 · 待处理 0",
                                      font=ctk.CTkFont(size=11),
                                      text_color=("#5b7099", "#8aa4c8"))
        self.stat_line.pack(anchor="w", padx=14, pady=(0, 8))
        self.stat_labels = {}

        # 结束后的对账卡（默认隐藏）
        self.result_card = ctk.CTkFrame(progress_frame, corner_radius=10,
                                        fg_color=("#eef6fb", "#0f2434"))
        self.result_retry = ctk.CTkButton(
            self.result_card, text="↻ 重跑未完成的节", height=26, width=150,
            corner_radius=6, font=ctk.CTkFont(size=11),
            fg_color=("#3f6ee0", "#2f5bd0"), hover_color=("#3560cc", "#3d6ee6"),
            command=self._retry_unfinished)
        self.result_title = ctk.CTkLabel(self.result_card, text="本次运行完成",
                                         font=ctk.CTkFont(size=12, weight="bold"),
                                         text_color=("#1b2a4a", "#e9f1ff"))
        self.result_title.pack(anchor="w", padx=12, pady=(10, 0))
        self.result_big = ctk.CTkLabel(self.result_card, text="00:00",
                                       font=ctk.CTkFont(size=30, weight="bold"),
                                       text_color=("#0e7490", "#5bd3e3"))
        self.result_big.pack(anchor="w", padx=12)
        ctk.CTkLabel(self.result_card, text="本次入账时长（按服务端回读）",
                     font=ctk.CTkFont(size=10),
                     text_color=("#64748b", "#7f93b3")).pack(anchor="w", padx=13)
        self.result_sub = ctk.CTkLabel(self.result_card, text="",
                                       font=ctk.CTkFont(size=11),
                                       text_color=("#334155", "#c9d6ea"))
        self.result_sub.pack(anchor="w", padx=12, pady=(6, 0))
        self.result_hint = ctk.CTkLabel(self.result_card, text="",
                                        font=ctk.CTkFont(size=10),
                                        text_color=("#64748b", "#8aa0c0"))
        self.result_hint.pack(anchor="w", padx=12, pady=(2, 10))

        # 每路一行（真进度条，按实际路数动态创建，不设行数上限）
        self.lane_area = ctk.CTkFrame(progress_frame, fg_color="transparent")
        self.lane_area.pack(fill="x", padx=14, pady=(0, 4))
        self.lane_rows = {}
        self.lane_empty = ctk.CTkLabel(self.lane_area, text="开始后这里会显示每一路的学习进度",
                                       font=ctk.CTkFont(size=11),
                                       text_color=("#94a3b8", "#5f7396"))
        self.lane_empty.pack(anchor="w", pady=(2, 6))

        self.stall_label = ctk.CTkLabel(progress_frame, text="", font=ctk.CTkFont(size=11),
                                        text_color=("#b45309", "#e0b070"))
        self.stall_label.pack(anchor="w", padx=14, pady=(0, 10))

        self.task_stats_label = ctk.CTkLabel(progress_frame, text="", font=ctk.CTkFont(size=10),
                                             text_color=("#94a3b8", "#5f7396"))
        self.task_stats_label.pack(anchor="w", padx=14, pady=(0, 10))
        self._lane_state = {}
        self._task_total = 0
        self._task_done = 0

        self.root.after(200, self._refresh_scrollregion)

        # 恢复上次使用的节奏预设
        # v4.4 修：以前只有配置里存过 preset 才应用，首次启动会「标签写安全、参数却是默认值」。
        # 现在无论有没有历史都显式应用一次，保证界面说的就是实际在跑的。
        saved_preset = (self._config or {}).get("preset")
        preset_name = {"safe": "安全（推荐）", "standard": "标准",
                       "fast": "极速（不推荐）"}.get(saved_preset) or "安全（推荐）"
        try:
            self.preset_seg.set(preset_name)
            self._on_preset_change(preset_name)
        except Exception:
            pass

        # 初始化节奏预估文案
        try:
            self._update_estimate()
        except Exception:
            pass
        try:
            self._refresh_adv_summary()
            self._refresh_scope_summary()
        except Exception:
            pass

        # ── 日志已移至侧边栏 ──

    # v4.4.3：三档改成「真随机区间」，并且把量级拉回真实做题耗时。
    # 依据：
    #   · 本账号实证（cid=2416 共 144 节全完成）：学时 3~6 分钟，中位 4 分 01 秒，
    #     平台全认——timelitsec=1800 是「最多记 30 分钟」的上限，不是「必须学 30 分钟」。
    #   · studycourse.html:1737 `useSeconds >= timelitsec → endcaltime=true` 是封顶判断；
    #     :1823 完成只看 `cmi.completion_status`（课件里题目做完就报 completed）。
    #   · 社区同类：Auto_WeLearn 提示「建议 10~60 秒」；Welearn 时长精灵内置
    #     1~5 分钟随机波动，理由是「规避平台死板的数据检测」。
    # 固定值（lo == hi）才是最硬的机器特征——每节一秒不差，比时长长短更可疑。
    PRESETS = {
        "安全（推荐）": dict(rate=(80, 92), dur=(180, 420), cooldown_every=4,
                         cooldown=(120, 300), cap=24, lanes=3,
                         big_break_every=12, big_break=(1200, 2400),
                         note="每节 3~7 分钟，跟你平时做完一节练习差不多。"
                              "「完成」照样拿到。139 节约 3 小时。"),
        "标准": dict(rate=(75, 90), dur=(120, 300), cooldown_every=6,
                   cooldown=(60, 180), cap=36, lanes=4,
                   big_break_every=18, big_break=(900, 1800),
                   note="每节 2~5 分钟，比真做练习短一点。勾照样拿到，快一些。"),
        "极速（不推荐）": dict(rate=(70, 85), dur=(60, 180), cooldown_every=8,
                        cooldown=(60, 120), cap=999, lanes=6,
                        big_break_every=0, big_break=(0, 0),
                        note="每节 1~3 分钟，只求勾上「已完成」。学时明显偏离正常做题耗时，"
                             "被老师抽查或批处理清掉的风险最高。赶截止日期才用。"),
    }

    def _on_preset_change(self, choice):
        p = self.PRESETS.get(choice)
        if not p:
            return
        self.risk_preset = {"安全（推荐）": "safe", "标准": "standard",
                            "极速（不推荐）": "fast"}.get(choice, "safe")
        self.daily_lesson_cap = p["cap"]
        self.cooldown_every = p["cooldown_every"]
        self.cooldown_range = p["cooldown"]
        self.big_break_every = p.get("big_break_every", 0)
        self.big_break_range = p.get("big_break", (0, 0))

        # 同步控件
        lo, hi = p["rate"]
        self.rate_var.set("random")
        self.rand_min_entry.delete(0, "end")
        self.rand_min_entry.insert(0, str(lo))
        self.rand_max_entry.delete(0, "end")
        self.rand_max_entry.insert(0, str(hi))
        self._on_rate_mode_change()

        dlo, dhi = p["dur"]
        self.time_var.set("random")
        self.time_min_entry.delete(0, "end")
        self.time_min_entry.insert(0, str(dlo))
        self.time_max_entry.delete(0, "end")
        self.time_max_entry.insert(0, str(dhi))
        self._on_time_mode_change()

        self.threads_entry.delete(0, "end")
        self.threads_entry.insert(0, str(p.get("lanes", 4)))

        self.preset_label.configure(text=f"当前：{choice}")
        try:
            self.preset_note.configure(
                text=p.get("note", "") + "\n节奏档位只是建议值，不会拦截、截断或强制暂停。")
        except Exception:
            pass
        self._update_estimate()
        try:
            self._refresh_adv_summary()
        except Exception:
            pass
        # 记住这次选的档，下次开窗直接用它（否则每次回落到默认，参数和标签会对不上）
        try:
            if isinstance(self._config, dict):
                self._config["preset"] = self.risk_preset
                _save_config(self._config)
        except Exception:
            pass

    def _update_estimate(self):
        lesson_only = self.task_mode_var.get() == "lessononly"
        try:
            lo = int(self.time_min_entry.get())
            hi = int(self.time_max_entry.get())
        except (ValueError, AttributeError):
            lo, hi = 180, 420
        if lesson_only:
            lo, hi = 30, 45
        try:
            cap = min(self.daily_lesson_cap, 999)
        except (TypeError, AttributeError):
            cap = 24
        try:
            lanes = max(1, int(self.threads_entry.get()))
        except (ValueError, AttributeError):
            lanes = 4
        # v4.7.6：休息/时段/并发/单日节数都只是提醒，不再计入强制耗时。
        work_min = (lo + hi) / 2.0 * cap / 60.0 / lanes
        total_min = work_min
        head = (f"⏱ 单节 {lo}~{hi} 秒" if lesson_only else f"⏱ 单节 {lo//60}~{hi//60} 分")
        self.estimate_label.configure(
            text=f"{head} × {lanes} 路 ⇒ 按建议单日 {cap} 节约 {total_min/60:.1f} 小时"
                 f"（仅估算，不限制）· 今日已跑 {_quota_today(self._config)['lessons']} 节")

    def _update_mode_hint(self):
        mode = self.task_mode_var.get()
        tips = {
            "curriculum": "做题 + 补学时。完成度由题目决定，学时按你设的时长累计，两笔账都有——推荐用这个。",
            "lessononly": "30~45 秒一节，只把「未完成」变「已完成」。"
                          "⚠ 学时几乎不涨，账面上看就是「秒完」，最容易被看出来；赶时间才用。",
            "timeonly": "已经做完题、只差学时的时候用。不碰题目，只累计学习时间。",
            "japanese": "日语课（pagecontrol 课件）。平台有两套课件系统，"
                        "英语课的 et-* 解析器对日语课无效——这里走专门的解析："
                        "答案直接读课件的 data-solution，纯 HTTP，不用浏览器。"
                        "默认只处理「已完成但正确率为 0」的节，把它们重刷成正常分数。",
        }
        try:
            self.mode_hint.configure(text=tips.get(mode, ""))
        except Exception:
            pass

    def _toggle_adv_settings(self):
        """展开/收起高级设置（正确率、时长、并发、单节提醒）。"""
        self._adv_open = not getattr(self, "_adv_open", False)
        try:
            if self._adv_open:
                self.adv_frame.pack(fill="x", padx=0, pady=(0, 2), after=self.adv_toggle_btn)
            else:
                self.adv_frame.pack_forget()
        except Exception:
            pass
        self._refresh_adv_summary()
        try:
            self.root.after(60, self._refresh_scrollregion)
        except Exception:
            pass

    def _refresh_adv_summary(self):
        """折叠时也把当前参数摘要写在按钮上，不展开也知道在跑什么。"""
        try:
            if self.rate_var.get() == "fixed":
                rate = "固定 %d%%" % int(self.fixed_rate_entry.get())
            else:
                rate = "%d~%d%%" % (int(self.rand_min_entry.get()), int(self.rand_max_entry.get()))
            if self.time_var.get() == "fixed":
                dur = "%d 秒/节" % int(self.fixed_time_entry.get())
            else:
                dur = "%d~%d 秒/节" % (int(self.time_min_entry.get()), int(self.time_max_entry.get()))
            lanes = int(self.threads_entry.get())
            cap = int(getattr(self, "lesson_cap", 0) or 0)
            cap_txt = "提醒 %d 分" % (cap // 60) if cap else "不提醒"
            mode = self.task_mode_var.get()
            if mode == "timeonly":
                summary = "时长 %s · %d 路 · %s" % (dur, lanes, cap_txt)
            elif mode == "lessononly":
                summary = "正确率 %s · 30~45 秒/节 · %d 路" % (rate, lanes)
            else:
                summary = "正确率 %s · %s · %d 路 · %s" % (rate, dur, lanes, cap_txt)
            arrow = "▾" if getattr(self, "_adv_open", False) else "▸"
            self.adv_toggle_btn.configure(text="⚙ 高级设置 · %s  %s" % (summary, arrow))
        except Exception:
            pass

    def _on_task_mode_change(self):
        """切换任务模式时显示/隐藏正确率面板"""
        mode = self.task_mode_var.get()
        self._update_mode_hint()
        # 日语课也需要正确率（用来定提交的 crate），所以和刷课一样显示
        if mode in ("curriculum", "lessononly", "japanese"):
            target = getattr(self, "shared_panel", None)
            if target is not None:
                self.rate_panel.pack(fill="x", padx=15, pady=(6, 0), before=target)
            else:
                self.rate_panel.pack(fill="x", padx=15, pady=(6, 0))
        else:
            self.rate_panel.pack_forget()
        try:
            self._update_estimate()
            self._refresh_adv_summary()
        except Exception:
            pass
        try:
            self.root.after(60, self._refresh_scrollregion)
        except Exception:
            pass

    # ═══ 赞助页 ═══════════════════════════════════════
    def _build_donate_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.pages["donate"] = page

        container = ctk.CTkFrame(page)
        container.pack(expand=True, padx=40, pady=30)

        ctk.CTkLabel(container, text="支持作者",
                     font=ctk.CTkFont(size=26, weight="bold")).pack(pady=(30, 20))

        desc_labels = [
            ("", 22),
            ("", 22),
            ("", 22),
            ("", 22),
            ("", 22),
        ]
        desc_text = (
            "此程序为免费开源项目\n"
            "如果你付了钱，请立刻退款！\n\n"
            "如果喜欢本项目\n"
            "可以微信赞赏送作者一杯咖啡 ☕\n\n"
            "你的支持就是作者开发维护的动力"
        )
        ctk.CTkLabel(container, text=desc_text, font=ctk.CTkFont(size=15),
                     justify="center", text_color="gray").pack(pady=(0, 25))

        sep = ctk.CTkFrame(container, height=1, fg_color="gray")
        sep.pack(fill="x", padx=60, pady=(0, 20))

        try:
            pil_qr = Image.open(_DONATE_QR_PATH)
            qw = 300
            qh = int(pil_qr.size[1] * (qw / pil_qr.size[0]))
            pil_qr = pil_qr.resize((qw, qh), Image.LANCZOS)
            qr_img = ctk.CTkImage(pil_qr, size=(qw, qh))
            ctk.CTkLabel(container, image=qr_img, text="").pack(pady=(0, 10))
        except Exception:
            ctk.CTkLabel(container, text="(赞赏码图片未找到)",
                        font=ctk.CTkFont(size=12), text_color="gray", height=280).pack(pady=(0, 10))

        ctk.CTkLabel(container, text="微信扫码即可赞赏",
                     font=ctk.CTkFont(size=13), text_color="gray").pack(pady=(0, 20))

        ctk.CTkButton(container, text="下次一定", height=38, width=180,
                      fg_color="#7f8c8d", hover_color="#6c7a7a",
                      font=ctk.CTkFont(size=14),
                      command=lambda: self._show_page("home")).pack(pady=(0, 30))

    # ═══ 帮助页 ═══════════════════════════════════════
    def _build_help_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.pages["help"] = page

        scroll = ctk.CTkScrollableFrame(page)
        scroll.pack(fill="both", expand=True, padx=15, pady=15)

        ctk.CTkLabel(scroll, text="Cookie 获取教程",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(anchor="w", pady=(10, 15))

        steps = [
            "1. 登录 welearn 网页版，按 F12 打开开发者工具",
            "2. 点击顶部的 Network（网络）选项卡",
            "3. 按 F5 刷新页面",
            "4. 在左侧列表找到第一个请求并点击",
            "5. 在右侧找到 Request Headers 中的 Cookie 字段",
            "6. 复制完整的 Cookie 值，粘贴到软件中",
        ]
        for step in steps:
            ctk.CTkLabel(scroll, text=step, font=ctk.CTkFont(size=14),
                        justify="left").pack(anchor="w", pady=4, padx=10)

        # 教程图片
        img_infos = [
            ("help_1.jpg", "步骤 1-2: 打开控制台和网络标签"),
            ("help_2.jpg", "步骤 3-4: 刷新并找到第一个请求"),
            ("help_3.jpg", "步骤 5-6: 找到并复制 Cookie"),
        ]
        for img_file, img_title in img_infos:
            try:
                if getattr(sys, 'frozen', False):
                    img_path = _os.path.join(sys._MEIPASS, 'src', img_file)
                else:
                    img_path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), img_file)
                pil_img = Image.open(img_path)
                tw = 480
                th = int(pil_img.size[1] * (tw / pil_img.size[0]))
                pil_img = pil_img.resize((tw, th), Image.LANCZOS)
                img = ctk.CTkImage(pil_img, size=(tw, th))
                ctk.CTkLabel(scroll, text=img_title, font=ctk.CTkFont(size=13, weight="bold"),
                            text_color="#3498db").pack(anchor="w", padx=10, pady=(15, 5))
                ctk.CTkLabel(scroll, image=img, text="").pack(pady=(0, 10))
            except Exception:
                ctk.CTkLabel(scroll, text=f"(教程图片 {img_file} 未找到)",
                            font=ctk.CTkFont(size=12), text_color="gray").pack(pady=5)

        # 为什么会被清记录
        ctk.CTkLabel(scroll, text="为什么刷完当天没事、隔天却被清掉？",
                     font=ctk.CTkFont(size=16, weight="bold")).pack(anchor="w", padx=10, pady=(20, 8))
        reasons = [
            "1. 学时是「真实在线时长」：平台按 startsco→savescoinfo 的墙钟差计时，"
            "单课通常要求 18 分钟。几十秒刷完一节，属于时钟流速异常。",
            "2. 平台按天复核：完成事件当天入库，T+1 再跨事件聚合（完成密度、心跳连续性、登录时间），"
            "命中就整批回滚——这就是「隔天消失」。",
            "3. studyTicket 互踢只在浏览器 JS 里生效（多开会弹框并 EndSCO）；纯发包不受影响，"
            "实测 4 路并行各 +61s/86s、零损耗——所以并行是合法的提速手段，代价是完成密度更像脚本。",
            "4. 老师端有「学习监控 / 需要关注学生」，正确率 100% 而答题记录缺失很容易被人工清除。",
            "5. 平台还有两道闸门：isPausing（判定刷课行为后锁 N 分钟/今日锁定）、"
            "checkNoCaptcha（强制滑块验证）。本工具会检测到并提示你停下。",
        ]
        for r in reasons:
            ctk.CTkLabel(scroll, text=r, font=ctk.CTkFont(size=12), justify="left",
                         wraplength=760, text_color=("#475569", "#94a3b8")
                         ).pack(anchor="w", padx=10, pady=3)

        ctk.CTkLabel(scroll, text="本工具的做法", font=ctk.CTkFont(size=16, weight="bold")
                     ).pack(anchor="w", padx=10, pady=(16, 8))
        fixes = [
            "• 每节按你设定的时长计时；平台 timelitsec 到点会自动停表，本工具不额外截断；",
            "• 学习过程中按随机间隔发心跳，结束时补心跳并回读校验；心跳连续失败或平台锁定/滑块时会停止，避免会话失效后空跑；",
            "• 并发路数、单日建议节数、单节提醒、休息建议、时段（08:00–23:00）都只作提醒：不拦截、不切片、不强制暂停；",
            "• 正确率默认建议 80~92% 随机；仅校验 0~100 的合法范围（超界会让平台记错分数），低于 50% 只提醒；",
            "• 日语课按单线程串行（专用 pagecontrol 引擎设计），其余模式可自行设定并发；",
        ]
        for f in fixes:
            ctk.CTkLabel(scroll, text=f, font=ctk.CTkFont(size=12), justify="left",
                         wraplength=760).pack(anchor="w", padx=10, pady=3)

        # 注意事项
        ctk.CTkLabel(scroll, text="注意事项",
                     font=ctk.CTkFont(size=16, weight="bold")).pack(anchor="w", padx=10, pady=(20, 10))
        notes = [
            "Cookie 具有时效性，过期后需重新获取",
            "请勿将 Cookie 泄露给他人，否则他人可登录你的账号",
            "如遇登录失败，请先检查 Cookie 是否完整复制",
        ]
        for note in notes:
            ctk.CTkLabel(scroll, text=f"  {note}",
                        font=ctk.CTkFont(size=13), text_color="gray").pack(anchor="w", padx=10, pady=2)

    # ═══ 设置页 ═══════════════════════════════════════
    def _build_settings_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.pages["settings"] = page

        container = ctk.CTkFrame(page)
        container.pack(fill="x", padx=30, pady=30)

        # 语言
        ctk.CTkLabel(container, text="语言 / Language",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=20, pady=(20, 8))
        self.lang_menu = ctk.CTkOptionMenu(container, values=["中文", "English"], width=200,
                                           command=self._on_lang_change)
        self.lang_menu.pack(anchor="w", padx=20, pady=(0, 10))
        self.lang_menu.set("中文" if self.lang == "zh" else "English")

        # 外观
        ctk.CTkLabel(container, text="外观 / Theme",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=20, pady=(10, 8))
        self.theme_menu = ctk.CTkOptionMenu(container, values=["跟随系统", "浅色", "深色"], width=200,
                                            command=self._on_theme_change)
        self.theme_menu.pack(anchor="w", padx=20, pady=(0, 10))
        theme_labels = {"System": "跟随系统", "Light": "浅色", "Dark": "深色"}
        saved_appearance = self._config.get("appearance", "System")
        self.theme_menu.set(theme_labels.get(saved_appearance, "跟随系统"))

        # 关于
        ctk.CTkLabel(container, text="关于",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=20, pady=(10, 8))
        ctk.CTkLabel(container, text=f"当前版本: {VERSION_TAG}",
                     font=ctk.CTkFont(size=14), text_color="gray").pack(anchor="w", padx=20, pady=2)
        ctk.CTkLabel(container, text=f"更新通道: GitHub · {APP_VERSION} · 免费开源",
                     font=ctk.CTkFont(size=12), text_color=("#94a3b8", "#64748b")
                     ).pack(anchor="w", padx=20, pady=(0, 2))
        self.github_link = ctk.CTkButton(container, text="项目主页: github.com/xuebi0218/welearn-gui",
                                          font=ctk.CTkFont(size=13), fg_color="transparent",
                                          text_color="#3498db", hover_color=("gray80", "gray30"),
                                          anchor="w", height=28, width=320,
                                          command=self._on_open_github)
        self.github_link.pack(anchor="w", padx=15, pady=2)

        # 检查更新
        self.btn_update = ctk.CTkButton(container, text="检查更新", width=150, height=35,
                                        fg_color="#2980b9", hover_color="#1f6fa5",
                                        command=self._on_check_update)
        self.btn_update.pack(anchor="w", padx=20, pady=(15, 20))

    # ═══ 底部状态栏 ═══════════════════════════════════
    def _build_statusbar(self):
        self.status_frame = ctk.CTkFrame(self.root, height=40,
                                          fg_color=("#f1f5f9", "#0f172a"))
        self.status_frame.pack(side="bottom", fill="x", padx=0, pady=0)

        self.status_label = ctk.CTkLabel(self.status_frame, text="● 就绪",
                                          text_color=("#64748b", "#94a3b8"),
                                          font=ctk.CTkFont(size=12))
        self.status_label.pack(side="left", padx=15, pady=8)

        self.btn_stop = ctk.CTkButton(self.status_frame, text="⏹ 停止", width=80, height=30,
                                      fg_color="#ef4444", hover_color="#dc2626",
                                      corner_radius=6, font=ctk.CTkFont(size=12),
                                      command=self._on_stop, state="disabled")
        self.btn_stop.pack(side="right", padx=10, pady=5)

    # ═══ 工具方法 ═════════════════════════════════════
    def _setup_log_tags(self):
        try:
            self.log_text._textbox.tag_config("log_success", foreground="#27ae60")
            self.log_text._textbox.tag_config("log_error", foreground="#e74c3c")
            self.log_text._textbox.tag_config("log_warning", foreground="#f39c12")
        except Exception:
            pass

    def _log(self, text, tag=None):
        self.log_text.configure(state="normal")
        if tag:
            try:
                self.log_text._textbox.insert("end", text + "\n", tag)
            except Exception:
                self.log_text.insert("end", text + "\n")
        else:
            self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        try:
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 500:
                self.log_text.delete("1.0", f"{lines - 400}.0")
        except Exception:
            pass

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _export_log(self):
        from tkinter import filedialog
        try:
            content = self.log_text.get("1.0", "end-1c")
        except Exception:
            return
        if not content.strip():
            self._log("日志为空，没什么可导出的", "log_warning")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("文本文件", "*.txt")],
            initialfile=time.strftime("welearn-log-%Y%m%d-%H%M.txt"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self._log(f"日志已导出：{path}", "log_success")
        except Exception as e:
            self._log(f"导出失败：{e}", "log_error")

    def _set_running(self, running, status_text):
        self.running = running
        state = "disabled" if running else "normal"
        stop_state = "normal" if running else "disabled"
        self.btn_login.configure(state=state)
        self.btn_password_login.configure(state=state)
        self.btn_refresh.configure(state=state)
        self.course_menu.configure(state=state)
        if running:
            self.btn_scope.configure(state="disabled")
        else:
            self._refresh_scope_summary()
        self.btn_start_task.configure(state=state)
        self.btn_stop.configure(state=stop_state, text="⏹ 停止")
        color = "#38bdf8" if running else ("#64748b", "#94a3b8")
        self.status_label.configure(text=f"● {status_text}", text_color=color)

    # ═══ 事件处理 ═════════════════════════════════════
    def _on_login_mode_change(self):
        if self.login_mode_var.get() == "cookie":
            self.login_mode = "cookie"
            self.password_panel.pack_forget()
            self.cookie_panel.pack(fill="x", padx=15, pady=(5, 5), before=self.login_status)
        else:
            self.login_mode = "password"
            self.cookie_panel.pack_forget()
            self.password_panel.pack(fill="x", padx=15, pady=(5, 5), before=self.login_status)

    def _on_login(self):
        if self.login_mode == "cookie":
            cookie = self.cookie_entry.get("1.0", "end-1c").strip()
            if not cookie:
                self.login_status.configure(text="请输入Cookie!", text_color="red")
                return
            self.login_cookie = cookie
            self._set_running(True, "正在验证Cookie...")
        else:
            username = self.username_entry.get().strip()
            password = self.password_entry.get().strip()
            if not username or not password:
                self.login_status.configure(text="请输入账号和密码!", text_color="red")
                return
            self.login_username = username
            self.login_password = password
            self._set_running(True, "正在登录...")
        threading.Thread(target=thread_login, args=(self,), daemon=True).start()

    def _remember_scope(self):
        """按课程记住小节列表与勾选，切课 / 重读不丢。"""
        cid = getattr(self, "_scope_cid", None) or self.selected_cid
        if not cid or self._selected_scids is None:
            return
        try:
            self._lessons_by_cid[cid] = {"lessons": list(self._scope_lessons or []),
                                         "selected": set(self._selected_scids),
                                         "customized": bool(getattr(self, "_scope_customized", False))}
            while len(self._lessons_by_cid) > 6:
                self._lessons_by_cid.pop(next(iter(self._lessons_by_cid)))
        except Exception:
            pass

    def _on_course_selected(self, choice):
        for c in self.courses:
            if f'{c["per"]:>3}% {c["name"]}' == choice:
                self._remember_scope()
                self.selected_cid = str(c['cid'])
                self.uid = None
                self.classid = None
                self.units = []
                self.selected_unit_idx = 0
                self._scope_cid = self.selected_cid
                cached = self._lessons_by_cid.get(self.selected_cid)
                if cached:
                    self._scope_lessons = list(cached["lessons"])
                    self._selected_scids = set(cached["selected"])
                    self._scope_customized = bool(cached.get("customized"))
                else:
                    self._scope_lessons = []
                    self._selected_scids = None
                    self._scope_customized = False
                self._scope_loading = True
                self._refresh_scope_summary()
                self._refresh_scope_dialog()
                threading.Thread(target=thread_fetch_units, args=(self, self.selected_cid), daemon=True).start()
                return

    def _on_unit_selected(self, choice):
        # v4.5：单元下拉框已换成「选择小节…」弹窗，保留此方法只为兼容旧调用
        if choice == "0. 按顺序完成全部单元":
            self.selected_unit_idx = 0
        else:
            for idx, u in enumerate(self.units, 1):
                status = "[已开放]" if u.get('visible') == 'true' else "[未开放]"
                if f'{status} {u["unitname"]} {u["name"]}' == choice:
                    self.selected_unit_idx = idx
                    return

    # ═══ 小节级勾选（v4.5）═══════════════════════════════
    def _refresh_scope_summary(self):
        """刷新课程卡里的「已选 N 节（未完成 X · 已完成 Y / 共 T）」和按钮可用状态。"""
        try:
            if not self.selected_cid:
                text, state = "请先选择课程", "disabled"
            elif self._selected_scids is None:
                if self._scope_loading or self.uid is None:
                    text, state = "正在读取小节…", "disabled"
                else:
                    text, state = "还没读到小节，点「刷新」重试", "disabled"
            else:
                lessons = self._scope_lessons or []
                total = len(lessons)
                undone = sum(1 for it in lessons if it.get("visible") and not it.get("done"))
                done_n = sum(1 for it in lessons if it.get("visible") and it.get("done"))
                n = len(self._selected_scids or ())
                text = f"已选 {n} 节（未完成 {undone} · 已完成 {done_n} / 共 {total}）"
                state = "normal"
            self.scope_label.configure(text=text)
            if not getattr(self, "running", False):
                self.btn_scope.configure(state=state)
        except Exception:
            pass

    def _refresh_scope_after_run(self):
        """跑完后重拉一次小节状态，让「已选 / 未完成 / 已完成」和表格跟着更新。"""
        if self.selected_cid and self.uid and not getattr(self, "running", False):
            self._scope_loading = True
            threading.Thread(target=thread_fetch_units, args=(self, self.selected_cid), daemon=True).start()

    def _scope_estimate_minutes(self, n):
        """按当前模式 / 时长 / 并发，粗估处理 n 节要多久（分钟）。"""
        try:
            mode = self.task_mode_var.get()
            if mode == "lessononly":
                avg = 38
            elif self.time_var.get() == "fixed":
                avg = int(self.fixed_time_entry.get())
            else:
                avg = (int(self.time_min_entry.get()) + int(self.time_max_entry.get())) // 2
        except Exception:
            avg = 300
        try:
            lanes = max(1, int(self.threads_entry.get()))
        except Exception:
            lanes = 3
        if n <= 0:
            return 0
        return max(1, int(round(avg * n / 60.0 / lanes)))

    def _scope_tree_style(self):
        """ttk.Treeview 配色（跟当前外观模式走）；返回当前是否暗色。"""
        dark = ctk.get_appearance_mode() == "Dark"
        bg = "#111a2c" if dark else "#ffffff"
        fg = "#dbe6f5" if dark else "#1e293b"
        head_bg = "#1a2740" if dark else "#e8eef7"
        sel = "#2a4a7a" if dark else "#cfe3ff"
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Scope.Treeview", background=bg, fieldbackground=bg, foreground=fg,
                        rowheight=27, borderwidth=0, font=("Microsoft YaHei UI", 10))
        style.configure("Scope.Treeview.Heading", background=head_bg, foreground=fg,
                        relief="flat", font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Scope.Treeview.Heading", background=[("active", head_bg)])
        style.map("Scope.Treeview", background=[("selected", sel)],
                  foreground=[("selected", fg)])
        return dark

    def _refresh_scope_dialog(self):
        """小节数据更新后刷新已打开的弹窗（保留当前勾选）。"""
        win = getattr(self, "_scope_dialog", None)
        st = getattr(self, "_scope_dlg", None)
        if win is None or st is None:
            return
        try:
            if not win.winfo_exists():
                self._scope_dialog = None
                self._scope_dlg = None
                return
            fn = st.get("on_data")
            if fn:
                fn()
        except Exception:
            pass

    def _open_scope_dialog(self):
        if getattr(self, "running", False):
            return
        if not self.selected_cid or self._selected_scids is None:
            self._log("[!] 还没读到小节列表：先登录并选择课程", "log_warning")
            return
        if self._scope_dialog is not None:
            try:
                if self._scope_dialog.winfo_exists():
                    self._scope_dialog.lift()
                    self._scope_dialog.focus_force()
                    return
            except Exception:
                pass
            self._scope_dialog = None

        dark = self._scope_tree_style()
        c_bg = "#0f172a" if dark else "#f8fafc"
        c_fg = "#e2e8f0" if dark else "#0f172a"
        c_sub = "#94a3b8" if dark else "#64748b"
        course_name = next((c.get("name", "") for c in self.courses
                            if str(c.get("cid", "")) == str(self.selected_cid)), "")

        win = ctk.CTkToplevel(self.root)
        win.title(f"选择要刷的小节 — {course_name}" if course_name else "选择要刷的小节")
        win.geometry("980x660")
        win.minsize(820, 520)
        win.configure(fg_color=c_bg)
        win.transient(self.root)
        self._scope_dialog = win

        head = ctk.CTkFrame(win, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 4))
        ctk.CTkLabel(head, text="选择要刷的小节", font=ctk.CTkFont(size=17, weight="bold"),
                     text_color=c_fg).pack(side="left")
        ctk.CTkLabel(head, text="点最左边那列「☐」或双击行来勾选 / 取消；未开放的小节勾不了",
                     font=ctk.CTkFont(size=11), text_color=c_sub).pack(side="left", padx=(12, 0), pady=(6, 0))

        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(4, 4))
        search_var = ctk.StringVar(value="")
        search_entry = ctk.CTkEntry(bar, placeholder_text="搜索小节名 / 单元名…", width=230,
                                    textvariable=search_var)
        search_entry.pack(side="left")

        unit_names = ["全部单元"]
        seen = set()
        for it in self._scope_lessons or []:
            u = it.get("unit")
            if u and u not in seen:
                seen.add(u)
                unit_names.append(u)
        unit_var = ctk.StringVar(value="全部单元")
        unit_filter = ctk.CTkOptionMenu(bar, values=unit_names, variable=unit_var,
                                        width=240, height=28, font=ctk.CTkFont(size=11))
        unit_filter.pack(side="left", padx=(8, 8))

        only_undone = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(bar, text="只看未完成", variable=only_undone,
                        font=ctk.CTkFont(size=12)).pack(side="left")

        btn_reload = ctk.CTkButton(bar, text="↻ 重读", width=76, height=28, font=ctk.CTkFont(size=12))
        btn_reload.pack(side="right")

        act = ctk.CTkFrame(win, fg_color="transparent")
        act.pack(fill="x", padx=16, pady=(2, 6))
        batch_btns = []
        for text in ("全选", "全不选", "反选", "只选未完成", "只选需修复"):
            b = ctk.CTkButton(act, text=text, width=88, height=26, font=ctk.CTkFont(size=12),
                              fg_color=("#e2e8f0", "#1e2a44"), hover_color=("#cbd5e1", "#2a3a5c"),
                              text_color=("#1e293b", "#dbe6f5"))
            b.pack(side="left", padx=(0, 6))
            batch_btns.append(b)
        ctk.CTkLabel(act, text="（批量按钮只作用于当前筛选出来的行）",
                     font=ctk.CTkFont(size=10), text_color=c_sub).pack(side="left", padx=(6, 0))

        table_wrap = tk.Frame(win, bg=("#111a2c" if dark else "#ffffff"))
        table_wrap.pack(fill="both", expand=True, padx=16, pady=(0, 6))
        cols = ("check", "unit", "name", "status", "learntime", "done_at")
        tree = ttk.Treeview(table_wrap, columns=cols, show="headings", selectmode="browse",
                            style="Scope.Treeview")
        tree.heading("check", text="选")
        tree.heading("unit", text="单元")
        tree.heading("name", text="小节")
        tree.heading("status", text="状态")
        tree.heading("learntime", text="已学")
        tree.heading("done_at", text="完成时间")
        tree.column("check", width=44, minwidth=40, anchor="center", stretch=False)
        tree.column("unit", width=210, minwidth=120, anchor="w", stretch=False)
        tree.column("name", width=360, minwidth=180, anchor="w", stretch=True)
        tree.column("status", width=84, minwidth=70, anchor="center", stretch=False)
        tree.column("learntime", width=84, minwidth=70, anchor="center", stretch=False)
        tree.column("done_at", width=140, minwidth=110, anchor="center", stretch=False)
        sb = ttk.Scrollbar(table_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("done", foreground=("#16a34a" if dark else "#15803d"))
        tree.tag_configure("locked", foreground=("#64748b" if dark else "#94a3b8"))
        tree.tag_configure("undone", foreground=("#e2e8f0" if dark else "#0f172a"))

        foot = ctk.CTkFrame(win, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 12))
        foot_lbl = ctk.CTkLabel(foot, text="", font=ctk.CTkFont(size=12), text_color=c_sub)
        foot_lbl.pack(side="left")
        btn_ok = ctk.CTkButton(foot, text="确定", width=140, height=32,
                               font=ctk.CTkFont(size=13, weight="bold"))
        btn_ok.pack(side="right")
        btn_cancel = ctk.CTkButton(foot, text="取消", width=80, height=32,
                                   fg_color=("#e2e8f0", "#1e2a44"), hover_color=("#cbd5e1", "#2a3a5c"),
                                   text_color=("#1e293b", "#dbe6f5"))
        btn_cancel.pack(side="right", padx=(0, 8))

        st = {"pending": set(self._selected_scids), "shown": [], "by_id": {}}
        self._scope_dlg = st

        def _sync_footer():
            n = len(st["pending"])
            btn_ok.configure(text=f"确定（已选 {n} 节）", state="normal" if n else "disabled")
            if not self._scope_lessons:
                foot_lbl.configure(text="小节还没读到（会话可能过期，点右上角「↻ 重读」）")
                return
            est = self._scope_estimate_minutes(n)
            foot_lbl.configure(
                text=f"共 {len(self._scope_lessons)} 节 · 当前筛选 {len(st['shown'])} 节 · 已选 {n} 节 · "
                     f"预计约 {est} 分钟（按当前模式与并发粗估）")

        def _render():
            tree.delete(*tree.get_children())
            kw = (search_var.get() or "").strip().lower()
            uf = unit_var.get()
            only = bool(only_undone.get())
            shown = []
            for it in (self._scope_lessons or []):
                if uf and uf != "全部单元" and it.get("unit") != uf:
                    continue
                if only and (it.get("done") or not it.get("visible")):
                    continue
                if kw and kw not in ((it.get("name", "") + " " + it.get("unit", ""))).lower():
                    continue
                shown.append(it)
            st["shown"] = shown
            for it in shown:
                sid = it["scoid"]
                vis = bool(it.get("visible"))
                mark = "☑" if sid in st["pending"] else ("—" if not vis else "☐")
                status_txt = "已完成" if it.get("done") else ("未完成" if vis else "未开放")
                tag = "done" if it.get("done") else ("locked" if not vis else "undone")
                tree.insert("", "end", iid=sid, values=(
                    mark, it.get("unit", ""), it.get("name", ""), status_txt,
                    _fmt_sec_short(it.get("learntime")), it.get("completetime", "") or "—"),
                    tags=(tag,))
            _sync_footer()

        def _load_from_cache():
            by_id = {}
            for it in (self._scope_lessons or []):
                by_id[it["scoid"]] = it
            st["by_id"] = by_id
            st["pending"] = {s for s in st["pending"] if s in by_id and by_id[s].get("visible")}
            _render()

        st["on_data"] = _load_from_cache

        def _sync_row(sid):
            it = st["by_id"].get(sid)
            if it is None:
                return
            mark = "☑" if sid in st["pending"] else ("—" if not it.get("visible") else "☐")
            try:
                tree.set(sid, "check", mark)
            except Exception:
                pass

        def _toggle(sid):
            it = st["by_id"].get(sid)
            if it is None or not it.get("visible"):
                return
            if sid in st["pending"]:
                st["pending"].discard(sid)
            else:
                st["pending"].add(sid)
            _sync_row(sid)
            _sync_footer()

        def _batch(kind):
            if kind == "all":
                for it in st["shown"]:
                    if it.get("visible"):
                        st["pending"].add(it["scoid"])
            elif kind == "none":
                for it in st["shown"]:
                    st["pending"].discard(it["scoid"])
            elif kind == "invert":
                for it in st["shown"]:
                    if not it.get("visible"):
                        continue
                    sid = it["scoid"]
                    if sid in st["pending"]:
                        st["pending"].discard(sid)
                    else:
                        st["pending"].add(sid)
            elif kind == "undone":
                st["pending"] = {it["scoid"] for it in (self._scope_lessons or [])
                                 if it.get("visible") and not it.get("done")}
            elif kind == "repair":
                # ★ v4.6.4：一键勾选「已完成但正确率为 0」的坏数据
                st["pending"] = {it["scoid"] for it in (self._scope_lessons or [])
                                 if it.get("visible") and _needs_repair(it)}
            _load_from_cache()

        def _on_click(event):
            if tree.identify_region(event.x, event.y) != "cell":
                return
            col = tree.identify_column(event.x)
            row = tree.identify_row(event.y)
            if not row:
                return
            if col == "#1":
                _toggle(row)
                return "break"

        def _on_dclick(event):
            col = tree.identify_column(event.x)
            row = tree.identify_row(event.y)
            if row and col != "#1":
                _toggle(row)

        def _reload_from_server():
            if not self.selected_cid:
                return
            self._scope_loading = True
            foot_lbl.configure(text="正在重读小节…")
            threading.Thread(target=thread_fetch_units, args=(self, self.selected_cid), daemon=True).start()

        def _close():
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass
            self._scope_dialog = None
            self._scope_dlg = None

        def _confirm():
            if not st["pending"]:
                return
            self._selected_scids = set(st["pending"])
            self._scope_customized = True
            self._remember_scope()
            self._refresh_scope_summary()
            self._log(f"已选 {len(self._selected_scids)} 个小节")
            _close()

        def _cancel():
            _close()

        search_var.trace_add("write", lambda *_: _render())
        unit_filter.configure(command=lambda _c: _render())
        only_undone_cb = [w for w in bar.winfo_children() if isinstance(w, ctk.CTkCheckBox)][0]
        only_undone_cb.configure(command=_render)
        for i, k in enumerate(("all", "none", "invert", "undone", "repair")):
            batch_btns[i].configure(command=lambda k=k: _batch(k))
        btn_reload.configure(command=_reload_from_server)
        btn_cancel.configure(command=_cancel)
        btn_ok.configure(command=_confirm)
        tree.bind("<Button-1>", _on_click)
        tree.bind("<Double-1>", _on_dclick)
        tree.bind("<space>", lambda e: (_toggle(tree.focus()), "break")[1] if tree.focus() else None)
        tree.bind("<Return>", lambda e: _confirm())
        win.bind("<Escape>", lambda e: _cancel())
        win.protocol("WM_DELETE_WINDOW", _cancel)

        _load_from_cache()
        try:
            win.after(80, lambda: (win.lift(), win.focus_force(), win.grab_set()))
        except Exception:
            pass

    def _on_rate_key(self, event=None):
        """正确率输入框只认 0~100 的整数，超了当场截成 100。"""
        w = event.widget if event is not None else None
        if w is None:
            return
        raw = w.get().strip()
        if not raw:
            return
        fixed, capped = _cap_rate_text(raw)
        if fixed != raw:
            w.delete(0, "end")
            w.insert(0, fixed)
            if capped:
                self._log("[!] 正确率最高 100%，已自动改成 100", "log_warning")

    def _on_rate_mode_change(self):
        if self.rate_var.get() == "fixed":
            self.fixed_rate_entry.configure(state="normal")
            self.rand_min_entry.configure(state="disabled")
            self.rand_max_entry.configure(state="disabled")
        else:
            self.fixed_rate_entry.configure(state="disabled")
            self.rand_min_entry.configure(state="normal")
            self.rand_max_entry.configure(state="normal")

    def _on_time_mode_change(self):
        if self.time_var.get() == "fixed":
            self.fixed_time_entry.configure(state="normal")
            self.time_min_entry.configure(state="disabled")
            self.time_max_entry.configure(state="disabled")
        else:
            self.fixed_time_entry.configure(state="disabled")
            self.time_min_entry.configure(state="normal")
            self.time_max_entry.configure(state="normal")
        try:
            self._refresh_adv_summary()
        except Exception:
            pass

    def _on_refresh(self):
        self._set_running(True, "刷新课程列表...")
        threading.Thread(target=thread_refresh_courses, args=(self,), daemon=True).start()

    def _on_start_task(self):
        if getattr(self, "running", False):
            self._log("[!] 已经在运行了；要重来请先点「停止」。", "log_warning")
            return
        if not self.selected_cid or not self.uid:
            if not getattr(self, "uid", None):
                self._log("[!] 还没登录：先在「登录方式」里粘贴 Cookie 点登录，"
                          "再拉取课程", "log_error")
            else:
                self._log("[!] 还没选课程或单元：上面的下拉框里选一个再开始", "log_error")
            self.status_label.configure(text="● 等待登录 / 选择课程",
                                        text_color=("#b45309", "#e0b070"))
            return
        # ★ S1（v4.6.6 修复）：mode 必须**先取**，再判勾选。
        #   旧版这两行在拦截之后（4734），而日语模式需要豁免「必须勾选」。
        #   _jp_worker 会自己把「已完成但 crate=0」的节补进来修，
        #   所以日语模式允许 _selected_scids 为空/None 就开跑。
        #   依据：docs/AUDIT_jp_result.md S1（:37-97）与 lead 的改动方案 A。
        mode = self.task_mode_var.get()  # curriculum / lessononly / timeonly / japanese
        _is_jp_auto = (mode == "japanese")

        if self._selected_scids is None:
            if not _is_jp_auto:
                self._log("[!] 小节列表还在读取：稍等一下，或点课程旁的「刷新」重读", "log_error")
                return
            self._selected_scids = set()   # 日语模式：空集合交给 worker 自己挑
        if not self._selected_scids and not _is_jp_auto:
            self._log("[!] 还没勾选任何小节：点「选择小节…」勾上要跑的，再开始", "log_error")
            return

        try:
            # v4.7.6：并发至少 1 路；不设强制上限，只在提示里提醒。
            try:
                want_threads = int(self.threads_entry.get())
            except (ValueError, AttributeError):
                want_threads = 4
            if want_threads < 1:
                self._log("[!] 并发路数必须大于 0（输入范围校验）", "log_error")
                return

            # 时长参数（两种模式共用）
            duration_values = []
            if self.time_var.get() == "fixed":
                duration_val = int(self.fixed_time_entry.get())
                if duration_val <= 0:
                    self._log("[!] 单课时长必须大于 0 秒（输入范围校验）", "log_error")
                    return
                duration_values = [duration_val]
                if mode == "curriculum":
                    self.curriculum_duration = duration_val
                else:
                    self.time_duration = duration_val
                    self.time_mode = 1
            else:
                lo, hi = int(self.time_min_entry.get()), int(self.time_max_entry.get())
                if lo <= 0 or hi <= 0:
                    self._log("[!] 随机时长上下限必须大于 0 秒（输入范围校验）", "log_error")
                    return
                if lo > hi:
                    self._log("[!] 随机时长范围错误", "log_error")
                    return
                duration_values = [lo, hi]
                if lo == hi:
                    self._log(f"[!] 随机模式但上下限都是 {lo} 秒 = 固定值（仅提醒，不影响运行）",
                              "log_warning")
                if mode == "curriculum":
                    self.curriculum_duration = [lo, hi]
                else:
                    self.time_duration = [lo, hi]
                    self.time_mode = 2

            # v4.7.6：以下都只是建议阈值——只提醒，不拦截。
            for v in duration_values:
                if v < 30:
                    self._log(f"[!] 单课时长 {v} 秒低于建议的 30 秒（仅提醒，仍按你的设定运行）",
                              "log_warning")
                elif v > 600:
                    self._log(f"[!] 单课时长 {v} 秒超过建议的 600 秒（仅提醒，仍按你的设定运行；"
                              f"平台单节计时上限到点会停表）", "log_warning")

            # 并发路数（共用）
            max_threads = want_threads
            if max_threads > 4:
                self._log(f"[!] {max_threads} 路并行：仅提醒，仍按你的设定运行，不会强制调低",
                          "log_warning")
            if mode in ("curriculum", "lessononly"):
                self.curriculum_max_threads = max_threads
            else:
                self.time_max_threads = max_threads

            # 正确率（仅刷课模式）
            if mode in ("curriculum", "lessononly"):
                if self.rate_var.get() == "fixed":
                    r = int(self.fixed_rate_entry.get())
                    if not 0 <= r <= 100:
                        self._log("[!] 正确率需在 0~100 之间（输入范围校验）", "log_error")
                        return
                    if r < 50:
                        self._log(f"[!] 正确率 {r}% 低于建议的 50%（仅提醒，仍按你的设定运行）",
                                  "log_warning")
                    self.curriculum_rate = r
                    self.curriculum_random = False
                else:
                    lo, hi = int(self.rand_min_entry.get()), int(self.rand_max_entry.get())
                    if lo > hi:
                        self._log("[!] 随机正确率范围错误", "log_error")
                        return
                    if lo < 0 or hi > 100:
                        self._log("[!] 随机正确率需在 0~100 之间（输入范围校验）", "log_error")
                        return
                    if lo < 50:
                        self._log(f"[!] 正确率下限 {lo}% 低于建议的 50%（仅提醒，仍按你的设定运行）",
                                  "log_warning")
                    self.curriculum_rate = [lo, hi]
                    self.curriculum_random = True
        except ValueError:
            self._log("[!] 输入格式错误", "log_error")
            return

        # 启动前确认：把"要跑多久"讲清楚
        try:
            if mode == "lessononly":
                _eff_duration_values = [30, 45]
            elif self.time_var.get() == "fixed":
                _eff_duration_values = [int(self.fixed_time_entry.get())]
            else:
                _eff_duration_values = [int(self.time_min_entry.get()),
                                        int(self.time_max_entry.get())]
        except ValueError:
            _eff_duration_values = [720]
        avg_dur = sum(_eff_duration_values) // len(_eff_duration_values)
        cap = self.daily_lesson_cap
        try:
            lanes = max(1, int(self.threads_entry.get()))
        except (ValueError, AttributeError):
            lanes = 1
        _lessons = self._scope_lessons or []
        _sel = self._selected_scids or set()
        if mode == "timeonly":
            planned = sum(1 for it in _lessons
                          if it["scoid"] in _sel and it.get("visible"))
        elif mode == "japanese":
            # ★ S1（v4.6.6）：日语模式的处理面 = 勾选 ∪「已完成且 crate=0」。
            #   与 _jp_worker 的选题口径保持一致，否则这里会算出 0 并提前 return,
            #   用户根本走不到 worker（旧版就是这样：默认 planned=0 直接退出）。
            def _is_jp_zero(it):
                raw = it.get("raw") or {}
                return (str(raw.get("iscomplete", "")).strip() == "已完成"
                        and str(raw.get("crate", "")).strip() in ("0", "0.0"))
            planned = sum(1 for it in _lessons
                          if (it["scoid"] in _sel or _is_jp_zero(it))
                          and it.get("visible"))
        else:
            # ★ v4.6.4：不再排除已完成——已完成但 crate=0 的坏数据要靠重刷来修。
            # 只有"已完成且看起来正常"的节才在默认勾选之外（用户想刷也能手动勾）。
            planned = sum(1 for it in _lessons
                          if it["scoid"] in _sel and it.get("visible"))
        # v4.7.6：不再把 planned 截到单日建议值；本次要处理多少就完整跑多少。
        if planned <= 0:
            self._log("[!] 勾选的小节里没有要处理的（都未开放？）：换个单元或重选", "log_warning")
            return
        # 勾选里有多少是"已完成后重刷"，显式告知
        _redo_n = sum(1 for it in _lessons
                      if it["scoid"] in _sel and it.get("visible") and it.get("done"))
        _redo_warn = ""
        if _redo_n and mode != "timeonly":
            _redo_warn = (f"\n⚠ 其中 {_redo_n} 个已经标记为「已完成」，本次会重刷它们"
                          f"（用于修正确率为 0 的记录）。\n")
        if mode == "japanese":
            _jp_zero = 0
            for it in _lessons:
                if not it.get("visible"):
                    continue
                raw = it.get("raw") or {}
                if str(raw.get("iscomplete", "")).strip() == "已完成" and \
                        str(raw.get("crate", "")).strip() in ("0", "0.0"):
                    _jp_zero += 1
            _redo_warn += ("\n📘 日语课模式：走 pagecontrol 专用解析（不是 et-*），单线程串行。\n")
            if _jp_zero:
                _redo_warn += (f"   全课有 {_jp_zero} 节的正确率是 0，"
                               f"没勾也会被自动捡起来修。\n")
        # v4.7.6：以下提醒只展示，不拦截、不截断、不改变 planned。
        _advisories = []
        _ok_win, _win_msg = in_active_window()
        if not _ok_win:
            _advisories.append(f"🕗 {_win_msg}仅提醒，仍会按你的设定运行。")
        _used_today = _quota_today(getattr(self, "_config", None))["lessons"]
        _q_lvl, _q_txt = _quota_advice_text(_used_today, cap, planned)
        if _q_txt:
            _advisories.append(_q_txt)
        _lesson_cap = int(getattr(self, "lesson_cap", 0) or 0)
        if _lesson_cap and max(_eff_duration_values) > _lesson_cap:
            _advisories.append(
                f"⏱ 单节时长最高 {max(_eff_duration_values)}s 超过单节提醒线 "
                f"{_lesson_cap // 60} 分钟：仅提醒，不会截断或停表。")
        if lanes > 4:
            _advisories.append(f"🚀 {lanes} 路并行：仅提醒，不会强制调低并发。")
        _adv_block = ("\n📌 提醒（只提示，不拦截、不截断）：\n- " +
                      "\n- ".join(_advisories) + "\n") if _advisories else ""
        est_h = avg_dur * planned / 3600.0 / lanes
        _sel_desc = (f"勾选 {len(_sel)} 个" if _sel else "未勾选（自动挑 crate=0 的）")
        _cap_txt = f"建议单日 {cap} 节，仅提醒" if cap else "单日节数不设提醒"
        msg = (f"本次{_sel_desc}小节，将处理 {planned} 节（{_cap_txt}），{lanes} 路并行\n"
               f"单课时按约 {avg_dur // 60} 分钟计算，满负荷约需 {est_h:.1f} 小时。\n"
               f"{_redo_warn}"
               f"{_adv_block}"
               f"\n运行期间请保持窗口打开，可以最小化。\n"
               f"如果课时很多，建议分几天完成——一次性刷完更容易被平台隔天复核清掉。\n\n"
               f"现在开始吗？")
        if not messagebox.askyesno("确认开始", msg):
            return

        self._avg_lesson_sec = avg_dur

        self._log("─" * 55)
        self.stop_requested = False
        self._earned_sec = 0
        self._done_count = 0
        self._ok_count = 0
        self._fail_count = 0
        self._fail_list = []
        self._skip_count = 0        # v4.7.3：跳过的节（录音/写作/课件缺失），不算失败
        self._skip_list = []
        if hasattr(self, "result_card") and self.result_card.winfo_ismapped():
            self.result_card.pack_forget()
        if hasattr(self, "prog_badge"):
            self.prog_badge.configure(text="运行中", text_color=("#0e7490", "#5bd3e3"))
        if hasattr(self, "prog_pct"):
            self.prog_pct.configure(text="0%")
        self.root.after(300, self._scroll_to_progress)
        self.root.after(2000, self._tick_progress)
        self.lesson_only = (mode == "lessononly")
        if self.lesson_only:
            # 只刷课：不补时长，只给到"平台肯收"的最小在线时间
            self.curriculum_duration = [30, 45]
        self.task_progress_bar.set(0, animate=False)
        self._task_total = 0
        if hasattr(self, "_lane_state"):
            self._lane_state.clear()
            for _w in list(getattr(self, "lane_rows", {}).values()):
                try:
                    _w["row"].destroy()
                except Exception:
                    pass
            self.lane_rows.clear()
            self._render_lanes()
        self.task_stats_label.configure(text="")

        if mode == "japanese":
            # ── 日语课（pagecontrol 课件）──
            # 平台有两套课件系统：英语课是 et-* 框架，日语课是 pagecontrol。
            # 这里走专门引擎（jp_engine.py），只处理已开放的小节，
            # 默认挑出「已完成但正确率为 0」的坏数据来修。
            dur = self.time_duration
            dur_str = f"{dur}s" if isinstance(dur, int) else f"{dur[0]}~{dur[1]}s"
            self._log(f"📘 日语课 | 每题在线 {dur_str} | 单线程（该课程要求串行）",
                      "log_warning")
            self._log("   平台两套课件互不兼容：英语课用 et-* 解析、日语课用 pagecontrol。"
                      "本模式只处理日语课。", "log_warning")
            self._set_running(True, "日语课处理中...")
            threading.Thread(target=thread_jp_execute, args=(self,), daemon=True).start()
        elif mode in ("curriculum", "lessononly"):
            dur = self.curriculum_duration
            dur_str = f"{dur}s" if isinstance(dur, int) else f"{dur[0]}~{dur[1]}s"
            rate = self.curriculum_rate
            rate_str = f"{rate}%" if isinstance(rate, int) else f"{rate[0]}~{rate[1]}%"
            if self.lesson_only:
                self._log(f"🎯 只刷课 | 正确率={rate_str} | 每题在线 {dur_str} | 线程={max_threads}",
                          "log_warning")
                self._log("   只写答题记录与完成进度，不补平台要求的学时；"
                          "后续要学时请再跑「刷课并计时」补齐", "log_warning")
                self._set_running(True, "只刷课进行中...")
            else:
                self._log(f"📝 刷课并计时 | 正确率={rate_str} | 时长={dur_str} | 线程={max_threads}",
                          "log_warning")
                self._set_running(True, "刷课进行中...")
            threading.Thread(target=thread_curriculum_execute, args=(self,), daemon=True).start()
        else:
            dur = self.time_duration
            dur_str = f"{dur}s" if isinstance(dur, int) else f"{dur[0]}~{dur[1]}s"
            self._log(f"⏱ 仅刷时长 | 时长={dur_str} | 线程={max_threads}", "log_warning")
            self._set_running(True, "刷时长进行中...")
            threading.Thread(target=thread_time_execute, args=(self,), daemon=True).start()

    def _on_close(self):
        """窗口关闭保护：运行中不允许直接关闭"""
        if self.running:
            self._log("[!] 任务运行中，请先点击底部「停止」按钮等待任务结束，再关闭窗口", "log_warning")
            return
        release_singleton()
        self.root.destroy()

    def _on_stop(self):
        self.stop_requested = True
        self.btn_stop.configure(state="disabled", text="⏳ 停止中...")
        self.status_label.configure(text="正在停止...", text_color="orange")
        _m = self.task_mode_var.get()
        mode = {"curriculum": "刷课", "lessononly": "只刷课", "timeonly": "刷时长"}.get(_m, "任务")
        self._log(f"[!] ⏹ 用户请求停止{mode}任务，正在等待当前操作完成...", "log_warning")
        self._log("[!] 提示：正在 sleep 的线程需要等待当前分段结束（最多5秒）", "log_warning")

    def _on_lang_change(self, choice):
        if choice == "中文":
            self.lang = "zh"
        else:
            self.lang = "en"
        self._save_prefs()
        self._refresh_labels()

    def _on_theme_change(self, choice):
        theme_map = {"跟随系统": "System", "浅色": "Light", "深色": "Dark"}
        mode = theme_map.get(choice, "System")
        ctk.set_appearance_mode(mode)
        self._save_prefs()

    def _on_open_github(self):
        import webbrowser
        webbrowser.open("https://github.com/xuebi0218/welearn-gui")

    def _on_check_update(self):
        self._log("检查更新中...")
        try:
            resp = requests.get(
                "https://api.github.com/repos/xuebi0218/welearn-gui/releases/latest",
                timeout=10)
            if resp.status_code == 200:
                latest = resp.json()["tag_name"]
                self._log(f"最新版本: {latest}，当前: {VERSION_TAG}")
            else:
                self._log("GitHub 仓库尚未设置，无法检查更新", "log_warning")
        except Exception:
            self._log("GitHub 仓库尚未设置，无法检查更新", "log_warning")

    def _refresh_labels(self):
        # 刷新导航标签（保留图标）
        labels = {"home": ("🏠  主页", "🏠  Home"),
                  "donate": ("☕  赞助", "☕  Donate"),
                  "help": ("📖  帮助", "📖  Help"),
                  "settings": ("⚙️  设置", "⚙️  Settings")}
        for key, (zh, en) in labels.items():
            self.nav_buttons[key].configure(text=zh if self.lang == "zh" else en)
        self.root.title(f"{APP_NAME_ZH} {VERSION_TAG}" if self.lang == "zh"
                        else f"{APP_NAME_EN} {VERSION_TAG}")

    def _show_disclaimer(self):
        dialog = ctk.CTkToplevel(self.root)
        dialog.title("免责声明")
        dialog.geometry("550x420")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.update_idletasks()
        rx, ry = self.root.winfo_x(), self.root.winfo_y()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        dw, dh = 550, 420
        dialog.geometry(f"+{rx + (rw - dw) // 2}+{ry + (rh - dh) // 2}")

        ctk.CTkLabel(dialog, text="Welearn 刷课工具",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(pady=(25, 5))
        ctk.CTkLabel(dialog, text=f"{VERSION_TAG} · 免费开源", text_color="gray").pack(pady=(0, 20))
        ctk.CTkFrame(dialog, height=1, fg_color="gray").pack(fill="x", padx=40, pady=(0, 15))

        ctk.CTkLabel(dialog, text="本软件完全免费，仅供学习交流使用。\n\n"
                     "1. 严禁任何形式的倒卖、商用行为\n"
                     "2. 如您通过付费渠道获得本软件，请立即退款并举报\n"
                     "3. 请合理使用本工具，由此产生的一切后果\n    由使用者自行承担\n"
                     "4. 本软件开源，欢迎监督和贡献",
                     font=ctk.CTkFont(size=14), justify="left", wraplength=450).pack(pady=(0, 15))

        self.disclaimer_skip = ctk.BooleanVar(value=False)

        def _on_disclaimer_close():
            if self.disclaimer_skip.get():
                self._config["disclaimer_skip"] = True
                _save_config(self._config)
            dialog.destroy()

        ctk.CTkCheckBox(dialog, text="下次不再显示", variable=self.disclaimer_skip,
                        font=ctk.CTkFont(size=12)).pack(pady=(0, 15))
        ctk.CTkButton(dialog, text="同意并继续", height=38, width=200,
                      fg_color="#27ae60", hover_color="#1e8449",
                      command=_on_disclaimer_close).pack(pady=(0, 10))
        self.root.wait_window(dialog)

    # ═══ 消息处理 ═════════════════════════════════════
    def _poll_queue(self):
        try:
            while True:
                try:
                    msg = self.message_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_message(msg)
                except Exception as e:      # 单条消息出错不影响后续消息
                    try:
                        self._log(f"[界面] 消息处理异常: {e}", "log_error")
                    except Exception:
                        pass
        finally:
            self.root.after(100, self._poll_queue)

    def _handle_message(self, msg):
        t = msg["type"]
        if t in ("log", "log_success", "log_error", "log_warning"):
            self._log(msg["text"], t if t != "log" else None)
        elif t == "login_success":
            self.courses = msg["courses"]
            self._populate_course_menu()
            self.login_status.configure(text=f"登录成功 - {len(self.courses)}门课程", text_color="#27ae60")
            self._log(f"登录成功！共 {len(self.courses)} 门课程")
            self.course_frame.pack(fill="x", padx=10, pady=5, after=self.login_frame)
            self.btn_refresh.configure(state="normal")
            self._set_running(False, "就绪")
        elif t == "refresh_fail":
            self._log(f"刷新失败: {msg.get('error', '')}", "log_error")
            self._set_running(False, "就绪")
        elif t == "login_fail":
            self.login_status.configure(text=f"登录失败: {msg['error']}", text_color="#e74c3c")
            self._log(f"登录失败: {msg['error']}", "log_error")
            self._set_running(False, "就绪")
        elif t == "units_loaded":
            if msg.get("cid") and str(msg["cid"]) != str(self.selected_cid):
                return
            self.uid, self.classid, self.units = msg["uid"], msg["classid"], msg["units"]
            self._scope_loading = False
            self._scope_cid = self.selected_cid
            lessons = msg.get("lessons") or []
            if lessons:
                self._scope_lessons = lessons
                default_sel = _default_selection(lessons)
                prev = self._lessons_by_cid.get(str(self.selected_cid))
                valid = {it["scoid"] for it in lessons if it.get("visible")}
                if prev is not None and prev.get("customized"):
                    kept = {s for s in prev.get("selected", set()) if s in valid}
                    # ★ S1（v4.6.6）：日语模式不剔除已完成——它的主功能就是
                    #   「重刷已完成但 crate=0 的节」，剔掉等于把修复对象全删了。
                    #   依据 docs/AUDIT_jp_result.md S1（:73-88）。timeonly 本来也不剔。
                    if self.task_mode_var.get() not in ("timeonly", "japanese"):
                        kept -= {it["scoid"] for it in lessons if it.get("done")}
                    self._selected_scids = kept
                    self._scope_customized = True
                else:
                    # 没手动改过勾选：跟随默认「全部未完成」，有新冒出来的未完成也会自动勾上
                    self._selected_scids = set(default_sel)
                    self._scope_customized = False
                self._remember_scope()
            elif self._selected_scids is None:
                self._scope_customized = False
            self._log(f"获取成功，共 {len(self.units)} 个单元 · {len(lessons)} 个小节"
                      + (f"（{len(msg.get('failed_units') or [])} 个单元没读到）" if msg.get("failed_units") else ""))
            self._refresh_scope_summary()
            self._refresh_scope_dialog()
        elif t == "lessons_refreshed":
            if msg.get("cid") and str(msg["cid"]) != str(self.selected_cid):
                return
            lessons = msg.get("lessons") or []
            if lessons:
                self._scope_lessons = lessons
                sel = self._selected_scids
                # ★ S1（v4.6.6）：日语模式同样不剔除已完成（理由同上，见 units_loaded）
                if sel is not None and self.task_mode_var.get() not in ("timeonly", "japanese"):
                    done_ids = {it["scoid"] for it in lessons if it.get("done")}
                    self._selected_scids = {s for s in sel if s not in done_ids}
                self._remember_scope()
                self._refresh_scope_summary()
                self._refresh_scope_dialog()
            if msg.get("failed_units"):
                self._log(f"[!] 有 {len(msg['failed_units'])} 个单元的小节没读到（会话可能已过期）",
                          "log_warning")
        elif t == "lesson_progress":
            self._lane_state[msg["lane"]] = {"loc": msg["loc"], "elapsed": msg["elapsed"],
                                             "target": msg["target"], "ts": time.time()}
            self._render_lanes()
        elif t == "lane_done":
            lane = msg["lane"]
            gain = 0
            try:
                if msg.get("verified") is not None and msg.get("base") is not None:
                    gain = max(0, int(msg["verified"]) - int(msg.get("base") or 0))
                else:
                    gain = int(msg.get("elapsed") or 0)
            except Exception:
                gain = 0
            self._earned_sec = getattr(self, "_earned_sec", 0) + gain
            self._done_count = getattr(self, "_done_count", 0) + 1
            # ★ v4.7.3：unsupported（跳过）不能再算成"失败"。
            #   旧版把它计入 _fail_count，界面上还标 ✗「平台未确认」——
            #   可这节**根本没提交**，"平台未确认"是错的描述，
            #   用户会以为是提交失败，实际是录音题做不了。
            _is_skip = bool(msg.get("unsupported"))
            # 已成功落库的节即使随后收到停止，也按成功算；其余 stopped 才是未完成。
            _is_stopped = (bool(msg.get("stopped")) and not _is_skip
                           and not (msg.get("way1") and msg.get("way2")))
            if _is_skip:
                self._skip_count = getattr(self, "_skip_count", 0) + 1
                self._skip_list = getattr(self, "_skip_list", [])
                if msg.get("loc"):
                    self._skip_list.append(msg["loc"])
            elif msg.get("way1") and msg.get("way2"):
                self._ok_count = getattr(self, "_ok_count", 0) + 1
            else:
                self._fail_count = getattr(self, "_fail_count", 0) + 1
                self._fail_list = getattr(self, "_fail_list", [])
                if msg.get("loc"):
                    self._fail_list.append(msg["loc"])
            st = self._lane_state.get(lane)
            if st:
                st["done"] = True
                st["ts"] = time.time()
                # ★ v4.6.2：把自检结果带进 lane 状态，_render_lanes 据此决定显示
                #   绿勾 / "平台未确认" / "已提交·未核实"，不再一律写"已完成"。
                st["selfcheck"] = msg.get("selfcheck")
                st["selfcheck_detail"] = msg.get("selfcheck_detail", "")
                st["unsupported"] = _is_skip
                st["stopped"] = _is_stopped
                st["error_text"] = msg.get("error_text", "")
                w = self.lane_rows.get(lane)
                if w:
                    _sc = msg.get("selfcheck")
                    if _is_skip:
                        # 跳过：不是失败，也不是"平台未确认"（根本没提交）
                        w["dot"].configure(text="⏭", text_color=("#64748b", "#94a3b8"))
                        w["bar"].set(1.0)
                        w["pct"].configure(text="跳过")
                        w["info"].configure(text="这节做不了（录音/写作/课件缺失）")
                    elif _is_stopped:
                        w["dot"].configure(text="⏹", text_color=("#b45309", "#f0a35e"))
                        w["bar"].set(1.0)
                        w["pct"].configure(text="未完成")
                        w["info"].configure(text=msg.get("error_text") or "已停止")
                    elif _sc is False:
                        w["dot"].configure(text="✗", text_color=("#dc2626", "#f87171"))
                        w["bar"].set(1.0)
                        w["pct"].configure(text="100%")
                        w["info"].configure(text=msg.get("error_text") or "平台未确认")
                    elif _sc is None:
                        w["dot"].configure(text="?", text_color=("#d97706", "#fbbf24"))
                        w["bar"].set(1.0)
                        w["pct"].configure(text="100%")
                        w["info"].configure(text="已提交·未核实")
                    else:
                        w["dot"].configure(text="●", text_color=("#16a34a", "#4ade80"))
                        w["bar"].set(1.0)
                        w["pct"].configure(text="100%")
                        w["info"].configure(text=f"完成 计入{gain}s")
            # 同步刷新统计和每一路线条，避免显示“进行中0”但行内仍是旧心跳/中断文案。
            self._render_lanes()
        elif t == "progress":
            current, total = msg["current"], msg["total"]
            self._task_total = total
            remaining = total - current
            ratio = current / total if total > 0 else 0
            self.task_progress_bar.set(ratio)
            if hasattr(self.task_progress_bar, "set_ticks"):
                self.task_progress_bar.set_ticks(total)
            self.prog_pct.configure(text=f"{int(ratio * 100)}%")
            self._done_count = max(getattr(self, "_done_count", 0), current)
            self._refresh_stat_line()
            if ratio >= 1.0:
                self.task_progress_label.configure(text=f"✅ 全部完成！共 {total} 个课时已处理", text_color="#27ae60")
            elif ratio > 0:
                avg = getattr(self, "_avg_lesson_sec", 720)
                eta_min = int(remaining * avg / 60)
                eta = f"{eta_min} 分钟" if eta_min < 90 else f"{eta_min/60:.1f} 小时"
                self.task_progress_label.configure(
                    text=f"⏳ 进度: {current}/{total} | 剩余 {remaining} 个 | 预计还需约 {eta}",
                    text_color="#38bdf8")
            else:
                self.task_progress_label.configure(text=f"📊 进度: {current}/{total} | 待处理 {remaining} 个")
        elif t == "curriculum_complete":
            self._show_result_card(msg)
            # v4.8.1：lane_done 会标记各 lane 完成，但不重算 _running_n（它只在
            # 定时 _render_lanes 里重算）；任务收尾后定时刷新停止，最后一次刷新
            # 可能早于最后一个 lane_done，导致 100% 时仍显示「进行中 1~4」。
            # 收尾时统一归档各 lane、清零缓存并刷新统计行。
            for _st in getattr(self, "_lane_state", {}).values():
                _st["done"] = True
            # v4.8.2：真正重绘 lane 行（同时会把 _running_n 重算为 0），
            # 不再只清楚统计行的缓存数字而留下旧的行内文案。
            self._render_lanes()
            total = msg['way1_ok'] + msg['way1_fail']
            self.task_stats_label.configure(
                text=f"共 {total} 节 | 方式1 成功:{msg['way1_ok']} 失败:{msg['way1_fail']} | "
                     f"方式2 成功:{msg['way2_ok']} 失败:{msg['way2_fail']}")
            # v4.8.1：一次成功会同时记 way1_ok 和 way2_ok，日志按节数报成功，
            # 不能用两者相加（否则 13 节会显示成成功 26 次）。
            ok_n = int(getattr(self, "_ok_count", 0) or 0)
            fail_n = int(getattr(self, "_fail_count", 0) or 0)
            skip_n = int(getattr(self, "_skip_count", 0) or 0)
            if msg["stopped"]:
                self._log(f"⚠️ 刷课已停止 | 成功 {ok_n} 节 · 失败 {fail_n} 节 · 跳过 {skip_n} 节",
                          "log_warning")
            else:
                self._log("─" * 55)
                self._log(f"🎉 刷课全部完成！共 {total} 节 | 成功 {ok_n} 节"
                          + (f" · 失败 {fail_n} 节" if fail_n else "")
                          + (f" · 跳过 {skip_n} 节" if skip_n else ""),
                          "log_success")
            self._set_running(False, "就绪")
            self._refresh_scope_after_run()
        elif t == "task_finished":
            # 无论成功/异常，线程都发这个，保证控件不会永久灰掉
            if self.running:
                self._set_running(False, "就绪")
        elif t == "time_complete":
            self.task_stats_label.configure(text=f"完成 | 错误: {msg['errors']} 个")
            if msg["stopped"]:
                self._log(f"⚠️ 刷时长已停止 | 错误 {msg['errors']} 个", "log_warning")
            else:
                self._log("─" * 55)
                self._log(f"🎉 刷时长全部完成！错误 {msg['errors']} 个", "log_success")
            try:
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
            self._refresh_scope_after_run()

    def _scroll_to_progress(self):
        """开始后自动滚到进度区，不用用户自己找。

        布局在头几秒还会因为图片/字体度量再算一次，会把滚动位置顶回去，
        所以这里连续校正几次，而不是只 moveto 一次。
        """
        def _jump(_attempt=0):
            try:
                self._refresh_scrollregion()
                self.home_scroll._parent_canvas.yview_moveto(1.0)
            except Exception:
                return
            if _attempt < 3:
                self.root.after(500, lambda: _jump(_attempt + 1))

        _jump()

    def _show_result_card(self, msg):
        """运行结束后的对账卡片：本次入账多少、成了几节、失败在哪。"""
        try:
            earned = int(getattr(self, "_earned_sec", 0))
            done_n = int(getattr(self, "_done_count", 0))
            ok_n = int(getattr(self, "_ok_count", 0))
            fail_n = int(getattr(self, "_fail_count", 0))
            fails = getattr(self, "_fail_list", [])
            stopped = bool(msg.get("stopped"))

            self.result_card.pack(fill="x", padx=14, pady=(0, 10), before=self.lane_area)
            self._refresh_scrollregion()
            title = "本次运行已停止" if stopped else "本次运行完成"
            self.result_title.configure(text=title)
            mm, ss = divmod(earned, 60)
            self.result_big.configure(text=f"{mm:02d}:{ss:02d}")
            # v4.7.3：跳过（录音/写作/课件缺失）单独计，不算失败
            skip_n = int(getattr(self, "_skip_count", 0))
            _sub = f"{done_n} 节 · 成功 {ok_n} · 失败 {fail_n}"
            if skip_n:
                _sub += f" · 跳过 {skip_n}"
            if done_n:
                _sub += f" · 平均 {earned // max(1, done_n)}s/节"
            self.result_sub.configure(text=_sub)
            if fails:
                names = "、".join(f[:18] for f in fails[:3])
                more = "" if len(fails) <= 3 else f" 等 {len(fails)} 节"
                self.result_hint.configure(text=f"未完成：{names}{more}｜可单独重跑这几节")
            elif done_n:
                self.result_hint.configure(text="时长已回读校验，日志里可逐节核对")
            else:
                self.result_hint.configure(text="本次没有产生提交")

            if fail_n:
                self.result_retry.pack(anchor="w", padx=14, pady=(2, 10))
            else:
                self.result_retry.pack_forget()
            self.prog_badge.configure(text="已停止" if stopped else "已完成",
                                      text_color=("#b45309", "#e0b070"))
        except Exception as e:
            try:
                self._log(f"[界面] 结果卡渲染异常: {e}", "log_error")
            except Exception:
                pass

    def _retry_unfinished(self):
        """结果卡上的重跑按钮：未完成的节会被重新采集，已有的会自动跳过。"""
        try:
            import tkinter.messagebox as mb
        except Exception:
            mb = None
        if getattr(self, "running", False):
            return
        if mb and not mb.askyesno("重跑未完成的节",
                                  "会重新采集「未完成」的小节再跑一遍，已完成的不动。\n"
                                  "继续吗？"):
            return
        self._on_start_task()

    def _populate_course_menu(self):
        values = [f'{c["per"]:>3}% {c["name"]}' for c in self.courses]
        self.course_menu.configure(values=values)
        if values:
            self.course_menu.set(values[0])
            self._on_course_selected(values[0])

    def run(self):
        self.root.mainloop()


# ── 入口 ───────────────────────────────────────────────
if __name__ == "__main__":
    if not acquire_singleton():
        try:
            import tkinter.messagebox as mb
            mb.showwarning("WeLearn 学习助手",
                           "已经有一个窗口在运行了。\n\n"
                           "同一台电脑同时开两个会互相顶掉学习票据，"
                           "导致时长记不上，所以这里直接拦住。")
        except Exception:
            pass
        sys.exit(0)
    app = WelearnApp()
    app.run()
