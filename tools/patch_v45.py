# -*- coding: utf-8 -*-
"""v4.5：把学时口径从 1080s 改到实测的 1800s。

实证依据（docs/recon/）：
  - 12 节样本 startsco160928 全部返回 timelitsec=1800（30 分钟），不是 1080
  - 心跳 seconds 由服务端墙钟决定，客户端传 session_time=300 也只回 5
  - lesson_cap 默认 1200 会把 target 截断，导致每节只跑 20 分钟
三层卡口叠加 → 每节最多 1200~1260s，平台要 1800s，缺 30%+ → T+1 打回。
"""
import io
import sys

P = "src/welearn_gui.py"
s = io.open(P, encoding="utf-8").read()
n0 = len(s)


def sub(old, new, why):
    global s
    if old not in s:
        print("!! 没找到：", why)
        sys.exit(1)
    s = s.replace(old, new, 1)
    print("ok  ", why)


# ── 1. 单节上限默认值：1200（20 分钟）→ 1800（平台要求 30 分钟）──
sub('        self.lesson_cap = 1200           # 单节最多学多久（秒），0=不设上限',
    '        self.lesson_cap = 1800           # 单节最多学多久（秒），0=不设上限；'
    '平台 timelitsec 实测 1800，\n'
    '                                         # 设小于 1800 会导致本节永远补不满，T+1 被回滚',
    "lesson_cap 默认 1800")

# ── 2. 下拉选项：不设上限 / 20 分钟 → 30 分钟 ──
sub('        self.lesson_cap = 0 if choice == "不设上限" else int(choice.split()[0]) * 60',
    '        self.lesson_cap = 0 if choice == "不设上限" else int(choice.split()[0]) * 60',
    "cap 下拉解析（保持）")

# ── 3. 时长输入框默认值 ──
sub('self.time_min_entry = ctk.CTkEntry(rand_time_row, width=55, placeholder_text="1080")',
    'self.time_min_entry = ctk.CTkEntry(rand_time_row, width=55, placeholder_text="1800")',
    "time_min placeholder")
sub('        self.time_min_entry.insert(0, "1080")', '        self.time_min_entry.insert(0, "1800")',
    "time_min 预填")
sub('placeholder_text="1260")', 'placeholder_text="1860")', "time_max placeholder")
sub('        self.time_max_entry.insert(0, "1260")', '        self.time_max_entry.insert(0, "1860")',
    "time_max 预填")

# ── 4. 文案：上限 1500s → 1800s ──
sub('text="课时时长 = 下限，不足部分按平台要求自动补齐（上限 1500s）"',
    'text="课时时长 = 下限，不足部分按平台要求自动补齐（上限 1800s ＝平台单页 30 分钟）"',
    "时长说明文案")
sub('''                if v > 1500:
                    self._log("[!] 单课时时长最多 1500 秒（平台单页上限 30 分钟）", "log_error")''',
    '''                if v > 1800:
                    self._log("[!] 单课时时长最多 1800 秒（平台单页上限 30 分钟）", "log_error")''',
    "输入校验 1500→1800")

# ── 5. 预设：dur 全部 1800 ──
sub('''        "安全（推荐）": dict(rate=(80, 92), dur=(1080, 1260), cooldown_every=4,
                         cooldown=(400, 900), cap=24, lanes=3,
                         big_break_every=12, big_break=(1800, 3600),
                         note="3 路并行，每节按平台要求学满 18 分钟；每 4 节短休、每 12 节长休，单日最多 24 节。"),''',
    '''        "安全（推荐）": dict(rate=(80, 92), dur=(1800, 1800), cooldown_every=4,
                         cooldown=(400, 900), cap=24, lanes=3,
                         big_break_every=12, big_break=(1800, 3600),
                         note="3 路并行，每节按平台要求学满 30 分钟；每 4 节短休、每 12 节长休，单日最多 24 节。"),''',
    "预设 安全 dur=1800")
sub('''        "标准": dict(rate=(75, 90), dur=(1080, 1200), cooldown_every=6,''',
    '''        "标准": dict(rate=(75, 90), dur=(1800, 1800), cooldown_every=6,''',
    "预设 标准 dur=1800")
sub('dur=(540, 900)', 'dur=(1800, 1800)', "预设 极速 dur=1800（学时也必须学满）")

# ── 6. 兜底默认值 ──
sub('            lo, hi = 1080, 1260', '            lo, hi = 1800, 1860', "估算兜底 1800")

# ── 7. 学时账目补法文案：按 1800 折算 ──
sub('f\'分钟补；或明天跑 {max(1, miss // 1080)} 节即可补齐\'',
    'f\'分钟补；或明天跑 {max(1, miss // 1800)} 节即可补齐\'',
    "补齐节数按 1800 折算")

# ── 8. 注释里的旧口径 ──
sub('# 平台每个课时都带 timelitsec（要求学习的秒数，实测常见 1080s = 18min），',
    '# 平台每个课时都带 timelitsec（要求学习的秒数）。v4.5 实测 12 节样本恒为 1800s = 30min，',
    "时长策略注释")
sub('"""响应可能形如 {"ret":-1}{"ret":0,"timelitsec":1080,...}（两段拼接），',
    '"""响应可能形如 {"ret":-1}{"ret":0,"timelitsec":1800,...}（两段拼接），',
    "_last_json 注释")

# ── 9. 版本号 ──
sub('APP_VERSION = "4.4"', 'APP_VERSION = "4.5"', "版本号 4.5")

io.open(P, "w", encoding="utf-8").write(s)
print(f"\n写入完成：{n0} → {len(s)} 字符（+{len(s)-n0}）")
