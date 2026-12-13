# -*- coding: utf-8 -*-
"""v4.4.2 回归自检：不启动 GUI，只测逻辑。

核心口径（2026-12-13 查社区同类实现后定）：
  · 三档必须是「基准 ± 波动」的真区间，lo < hi
      参考 Welearn 时长精灵（scriptcat #5491）：「随机波动时间，建议 1~5 分钟，
      规避平台死板的数据检测」
  · 固定值（lo == hi）是最硬的机器特征——每节一秒不差，比时长长短更可疑
  · lesson_cap 必须 ≥ 安全档上界 1980，否则区间被截断，波动白设
  · 学时由服务端墙钟决定，客户端声明无效（v4.5 实测）
"""
import inspect
import statistics
import sys

sys.path.insert(0, '.')
import welearn_gui as W

fails = []
PLATFORM_TIMELIT = 1800
EXPECT = {
    "安全（推荐）": (1620, 1980, 24, 3),
    "标准": (960, 1440, 36, 4),
    "极速（不推荐）": (420, 780, 999, 6),
}


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


# 1. 版本
check("版本号 = 4.4.2", W.APP_VERSION == "4.4.2", W.APP_VERSION)
check("DURATION_CAP >= 2100", W.DURATION_CAP >= 2100, str(W.DURATION_CAP))

# 2. 心跳
check("心跳上限 <= 60", W.HEARTBEAT_MAX <= 60, f"{W.HEARTBEAT_MIN}~{W.HEARTBEAT_MAX}")
gaps = [W._next_hb_gap(i) for i in range(20000)]
med = statistics.median(gaps)
longs = [g for g in gaps if g > 62]
check("常态心跳中位数 50~58", 50 <= med <= 58, f"{med:.1f}")
check("长尾占比 6%~14%", 0.06 <= len(longs) / len(gaps) <= 0.14,
      f"{len(longs) / len(gaps):.1%}")

# 3. 三档区间（这是 v4.4.2 的核心）
presets = W.WelearnApp.PRESETS
for name, (lo_want, hi_want, cap_want, lanes_want) in EXPECT.items():
    p = presets.get(name)
    if not p:
        check(f"{name} 预设存在", False, "缺失")
        continue
    lo, hi = p["dur"]
    check(f"{name} 区间 {lo_want}~{hi_want}", (lo, hi) == (lo_want, hi_want), f"dur={p['dur']}")
    check(f"{name} 区间是真波动（lo < hi）", lo < hi, f"{lo} < {hi}" if lo < hi else "固定值！")
    width_min = (hi - lo) / 60.0
    check(f"{name} 波动幅度 >= 5 分钟", width_min >= 5.0, f"±{width_min / 2:.1f} 分钟")
    check(f"{name} 路数={lanes_want} 上限={cap_want}",
          p["lanes"] == lanes_want and p["cap"] == cap_want,
          f"lanes={p['lanes']} cap={p['cap']}")

# 4. 三档互不相同
durs = {n: presets[n]["dur"] for n in EXPECT if n in presets}
check("三档区间互不相同", len(set(durs.values())) == 3, str(durs))

# 5. 安全档必须覆盖平台要求的 1800
lo, hi = presets["安全（推荐）"]["dur"]
check("安全档覆盖 1800 秒", lo <= PLATFORM_TIMELIT <= hi, f"{lo}~{hi}")

# 6. lesson_cap 默认 >= 安全档上界（否则波动被截断）
cls_src = inspect.getsource(W.WelearnApp)
init_src = inspect.getsource(W.WelearnApp.__init__)
check("lesson_cap 默认 = 2100", "self.lesson_cap = 2100" in init_src, "2100")
check("lesson_cap 默认 >= 安全档上界 1980",
      "self.lesson_cap = 2100" in init_src and 2100 >= hi, f"2100 >= {hi}")

# 7. 单节上限下拉要有「留波动」这一档
check("上限下拉含 35 分钟（留波动）", "35 分钟（留波动）" in cls_src, "35 分钟（留波动）")
check("上限下拉含 30 分钟（平台要求）", "30 分钟（平台要求）" in cls_src, "30 分钟（平台要求）")

# 8. 随机模式下 lo == hi 必须给提示
start_src = inspect.getsource(W.WelearnApp._on_start_task)
check("随机但固定值会提示", "随机模式但上下限都是" in start_src, "警告文案存在")
check("时长上限校验 = 2100", "v > 2100" in start_src, "v > 2100")

# 9. 每档都要有白话说明
for name in EXPECT:
    note = (presets.get(name) or {}).get("note", "")
    check(f"{name} 有白话说明", len(note) >= 15, note[:18] + "…" if note else "空")
check("说明标签已创建", "self.preset_note = ctk.CTkLabel" in cls_src, "preset_note")
check("切档时刷新说明",
      "self.preset_note.configure" in inspect.getsource(W.WelearnApp._on_preset_change),
      "configure")

# 10. 产能：139 节，按各档平均时长算纯学习小时
LESSONS = 139
for name in EXPECT:
    p = presets[name]
    avg = sum(p["dur"]) / 2.0
    h = LESSONS * avg / 3600.0 / p["lanes"]
    check(f"{name} 139 节 ≈ {h:.1f} 小时（合理区间 3~40h）", 3.0 <= h <= 40.0, f"{h:.1f}h")

print()
print(f"结果: {len(fails)} 项失败 -> {fails}" if fails else "结果: 全部通过")
sys.exit(1 if fails else 0)
