# -*- coding: utf-8 -*-
"""v4.6 回归自检：不启动 GUI，只测逻辑。

口径来源：docs/recon/FINDINGS_v45.md 实测
  - startsco160928 返回 timelitsec=1800（三课 16 节样本全一致）
  - 心跳 seconds 由服务端墙钟决定，客户端声明无效
  - 完成状态由 setscoinfo 的 completion_status 决定，与学时是两笔账
  - 8 节 1200 秒样本 6 天未回滚 → 学时不足不必然回滚

v4.6 的设计取舍：三档不再都用 1800，而是把「学时补多少」这根杠杆交给用户：
  安全 1800 / 标准 1200 / 极速 600
"""
import inspect
import statistics
import sys

sys.path.insert(0, '.')
import welearn_gui as W

fails = []
PLATFORM_TIMELIT = 1800
EXPECT_DUR = {"安全（推荐）": 1800, "标准": 1200, "极速（不推荐）": 600}


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


# 1. 版本与平台口径
check("版本号 = 4.6", W.APP_VERSION == "4.6", W.APP_VERSION)
check("DURATION_CAP >= 1800", W.DURATION_CAP >= PLATFORM_TIMELIT, str(W.DURATION_CAP))

# 2. 心跳
check("心跳上限 <= 60", W.HEARTBEAT_MAX <= 60, f"{W.HEARTBEAT_MIN}~{W.HEARTBEAT_MAX}")
gaps = [W._next_hb_gap(i) for i in range(20000)]
med = statistics.median(gaps)
longs = [g for g in gaps if g > 62]
check("常态心跳中位数 50~58", 50 <= med <= 58, f"{med:.1f}")
check("长尾占比 6%~14%", 0.06 <= len(longs) / len(gaps) <= 0.14,
      f"{len(longs) / len(gaps):.1%}")

# 3. 三档的学时杠杆必须真的分开（这是「让用户自己选」的前提）
presets = W.WelearnApp.PRESETS
for name, want in EXPECT_DUR.items():
    p = presets.get(name)
    ok = bool(p) and p["dur"] == (want, want)
    check(f"{name} 学时 = {want}", ok,
          (f"dur={p['dur']} lanes={p['lanes']} cap={p['cap']}" if p else "预设缺失"))

# 4. 三档互不相同（否则「选模式」没有意义）
durs = {n: presets[n]["dur"][0] for n in EXPECT_DUR if n in presets}
check("三档学时互不相同", len(set(durs.values())) == 3, str(durs))

# 5. 每档都必须有一句白话说明，且必须真的显示出来
for name in EXPECT_DUR:
    p = presets.get(name) or {}
    note = p.get("note", "")
    check(f"{name} 有白话说明", len(note) >= 15, note[:20] + "…" if note else "空")
cls_src = inspect.getsource(W.WelearnApp)
init_src = inspect.getsource(W.WelearnApp.__init__)
check("说明标签已创建", "self.preset_note = ctk.CTkLabel" in cls_src, "self.preset_note = ctk.CTkLabel")
chg_src = inspect.getsource(W.WelearnApp._on_preset_change)
check("切档时刷新说明", "self.preset_note.configure" in chg_src, "configure")

# 6. 单节上限默认值
check("lesson_cap 默认 >= 1800", "self.lesson_cap = 1800" in init_src, "self.lesson_cap = 1800")

# 7. 三档单日墙钟（学习 + 休息）÷ 路数
def wallclock(p):
    lo, hi = p["dur"]
    lanes, cap = p["lanes"], p["cap"]
    work = (lo + hi) / 2.0 * cap / 60.0 / lanes
    ce = p.get("cooldown_every") or 1
    rest = (cap // ce) * (sum(p.get("cooldown", (0, 0))) / 2.0) / 60.0 / lanes
    be = p.get("big_break_every") or 0
    if be:
        rest += (cap // be) * (sum(p.get("big_break", (0, 0))) / 2.0) / 60.0 / lanes
    return (work + rest) / 60.0


# 极速档 cap=999 是「不限量」的占位值，28h 是理论上限而非单日目标，单独放宽
LIMIT = {"安全（推荐）": (3.0, 12.0), "标准": (3.0, 12.0), "极速（不推荐）": (3.0, 30.0)}
for name in EXPECT_DUR:
    if name in presets:
        h = wallclock(presets[name])
        lo_h, hi_h = LIMIT[name]
        check(f"{name} 单日墙钟 {lo_h:.0f}~{hi_h:.0f} 小时", lo_h <= h <= hi_h, f"{h:.2f} 小时")

# 8. 产能换算：139 节（本账号 2415 实测）
LESSONS = 139
for lanes, want in ((3, 23.2), (4, 17.4), (6, 11.6)):
    hours = LESSONS * PLATFORM_TIMELIT / 3600.0 / lanes
    check(f"139 节 {lanes} 路 ≈ {want} 小时", abs(hours - want) < 0.5, f"{hours:.1f}h")

print()
print(f"结果: {len(fails)} 项失败 -> {fails}" if fails else "结果: 全部通过")
sys.exit(1 if fails else 0)
