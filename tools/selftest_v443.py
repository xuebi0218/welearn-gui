# -*- coding: utf-8 -*-
"""v4.4.3 回归自检：不启动 GUI，只测逻辑。

核心口径（2026-12-13 实证后定）：
  · timelitsec=1800 是「一节最多记 30 分钟」的上限，不是必须学满：
    studycourse.html:1737 useSeconds >= timelitsec → endcaltime=true 只是停止计时
  · 完成只看课件自报的 completion_status（:1823 / :1827），与学时无关
  · 本账号反例：cid=2416 共 144 节全完成，学时 3~6 分钟（中位 4 分 01 秒）
  · 三档必须是真区间 lo < hi；固定值（每节一秒不差）才是最硬的机器特征
  · lesson_cap 必须 ≥ 安全档上界 420，否则区间被截断，波动白设
"""
import inspect
import os
import statistics
import sys

# 自检脚本可能从仓库根目录或任意目录启动，按自身位置找 src。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
import welearn_gui as W

fails = []
PLATFORM_TIMELIT = 1800     # 学时上限，仅用于「不得超出」的断言
EXPECT = {
    "安全（推荐）": (180, 420, 24, 3),
    "标准": (120, 300, 36, 4),
    "极速（不推荐）": (60, 180, 999, 6),
}


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


# 1. 版本
check("版本号不低于 4.4.3", tuple(int(x) for x in W.APP_VERSION.split(".")) >= (4, 4, 3),
      W.APP_VERSION)
check("DURATION_CAP 覆盖安全档上界且不超 900", 420 <= W.DURATION_CAP <= 900, str(W.DURATION_CAP))

# 2. 心跳（v4.7.6 起节奏已从旧的 50~58s + 长尾改为当前常量区间；此处按现行契约校验）
check("心跳区间合法且上限 <= 18", 1 <= W.HEARTBEAT_MIN <= W.HEARTBEAT_MAX <= 18,
      f"{W.HEARTBEAT_MIN}~{W.HEARTBEAT_MAX}")
gaps = [W._next_hb_gap(i) for i in range(20000)]
med = statistics.median(gaps)
check("心跳中位数落在当前常量区间内", W.HEARTBEAT_MIN <= med <= W.HEARTBEAT_MAX, f"{med:.1f}")
check("心跳是区间内波动而不是固定值",
      min(gaps) >= W.HEARTBEAT_MIN and max(gaps) <= W.HEARTBEAT_LONG + 3.0
      and len(set(round(g, 3) for g in gaps)) > 100,
      f"{min(gaps):.1f}~{max(gaps):.1f}")
_longs = [g for g in gaps if g > W.HEARTBEAT_MAX]
check("长尾心跳稀疏出现（约 5%~17%）",
      0.05 <= len(_longs) / len(gaps) <= 0.17,
      f"{len(_longs) / len(gaps):.1%}")

# 3. 三档区间（这是 v4.4.3 的核心）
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
    check(f"{name} 波动幅度 >= 2 分钟", width_min >= 2.0, f"±{width_min / 2:.1f} 分钟")
    check(f"{name} 路数={lanes_want} 上限={cap_want}",
          p["lanes"] == lanes_want and p["cap"] == cap_want,
          f"lanes={p['lanes']} cap={p['cap']}")

# 4. 三档互不相同
durs = {n: presets[n]["dur"] for n in EXPECT if n in presets}
check("三档区间互不相同", len(set(durs.values())) == 3, str(durs))

# 5. 三档都不得超过平台学时上限 1800（超了没意义，平台到点就停）
for name in EXPECT:
    lo, hi = presets[name]["dur"]
    check(f"{name} 不超学时上限 1800", hi <= PLATFORM_TIMELIT, f"{lo}~{hi}")

# 5b. 安全档应落在真实做题耗时区间（本账号 3~6 分钟）
lo, hi = presets["安全（推荐）"]["dur"]
check("安全档落在 3~7 分钟", lo >= 180 and hi <= 420, f"{lo}~{hi}")

# 6. lesson_cap 默认 >= 安全档上界（否则波动被截断）
cls_src = inspect.getsource(W.WelearnApp)
init_src = inspect.getsource(W.WelearnApp.__init__)
check("lesson_cap 默认 = 420", "self.lesson_cap = 420" in init_src, "420")
check("lesson_cap 默认 >= 安全档上界 420",
      "self.lesson_cap = 420" in init_src and 420 >= hi, f"420 >= {hi}")

# 7. 单节上限下拉要有「留波动」这一档
check("上限下拉含 7 分钟", '"7 分钟"' in cls_src, "7 分钟")
check("上限下拉含 3 分钟", '"3 分钟"' in cls_src, "3 分钟")

# 8. 随机模式下 lo == hi 必须给提示
start_src = inspect.getsource(W.WelearnApp._on_start_task)
check("随机但固定值会提示", "随机模式但上下限都是" in start_src, "警告文案存在")
check("时长上限校验 = 600", "v > 600" in start_src, "v > 600")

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
    check(f"{name} 139 节 ≈ {h:.1f} 小时（合理区间 0.4~8h）", 0.4 <= h <= 8.0, f"{h:.1f}h")

print()
print(f"结果: {len(fails)} 项失败 -> {fails}" if fails else "结果: 全部通过")
sys.exit(1 if fails else 0)
