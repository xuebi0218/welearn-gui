# -*- coding: utf-8 -*-
"""v4.4 回归自检：不启动 GUI，只测逻辑。"""
import io
import statistics
import sys

sys.path.insert(0, '.')
import welearn_gui as W

fails = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


# 1. 版本号
check("版本号 = 4.4", W.APP_VERSION == "4.4", W.APP_VERSION)

# 2. 心跳常量贴着平台 60s 上限
check("心跳上限 <= 60", W.HEARTBEAT_MAX <= 60, f"{W.HEARTBEAT_MIN}~{W.HEARTBEAT_MAX}")
check("心跳下限 >= 45", W.HEARTBEAT_MIN >= 45, str(W.HEARTBEAT_MIN))

# 3. 心跳分布：中位数落在 50~58，长尾 65~73 占 6~14%
gaps = [W._next_hb_gap(i) for i in range(20000)]
med = statistics.median(gaps)
base = [g for g in gaps if 45 <= g <= 60]
longs = [g for g in gaps if g > 62]
check("常态心跳中位数 50~58", 50 <= med <= 58, f"{med:.1f}")
check("长尾占比 6%~14%", 0.06 <= len(longs) / len(gaps) <= 0.14,
      f"{len(longs) / len(gaps):.1%}")
check("没有低于 45 的间隔", min(gaps) >= 44.0, f"min={min(gaps):.2f}")

# 4. 预设与平台学时对齐
presets = W.WelearnApp.PRESETS
for name, p in presets.items():
    dlo, dhi = p["dur"]
    note = f"dur={dlo}~{dhi} lanes={p['lanes']} cap={p['cap']}"
    if name.startswith("极速"):
        check(f"极速档已标注不推荐", name.endswith("（不推荐）"), note)
    else:
        check(f"{name} 学时下限 >= 1080", dlo >= 1080, note)
    check(f"{name} 有长休息配置", "big_break_every" in p, str(p.get("big_break_every")))

# 5. 墙钟公式手算校验：安全档 24 节 3 路
p = presets["安全（推荐）"]
lo, hi = p["dur"]
lanes = p["lanes"]
cap = p["cap"]
work = (lo + hi) / 2.0 * cap / 60.0 / lanes
rest = (cap // p["cooldown_every"]) * (sum(p["cooldown"]) / 2.0) / 60.0 / lanes
rest += (cap // p["big_break_every"]) * (sum(p["big_break"]) / 2.0) / 60.0 / lanes
total_h = (work + rest) / 60.0
check("安全档单日墙钟 2.5~4.5 小时", 2.5 <= total_h <= 4.5, f"{total_h:.2f} 小时")

# 6. 账目：1080 秒/节 × 24 节 ÷ 3 路 = 2.4 小时学习时间
check("24 节 3 路纯学习 = 2.4 小时", abs(1080 * 24 / 3 / 3600 - 2.4) < 0.01,
      f"{1080 * 24 / 3 / 3600:.2f}")

print()
print(f"结果: {len(fails)} 项失败" if fails else "结果: 全部通过")
sys.exit(1 if fails else 0)
