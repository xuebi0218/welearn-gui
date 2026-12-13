# -*- coding: utf-8 -*-
"""v4.5 回归自检：不启动 GUI，只测逻辑。

口径来源：docs/recon/ 实测
  - startsco160928 返回 timelitsec=1800（12 节样本全一致）
  - 心跳 seconds 由服务端墙钟决定，客户端声明无效
  - lesson_cap 曾默认 1200，是「每节补不满」的最后一层卡口
"""
import statistics
import sys

sys.path.insert(0, '.')
import welearn_gui as W

fails = []
PLATFORM_TIMELIT = 1800


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


# 1. 版本与平台口径
check("版本号 = 4.5", W.APP_VERSION == "4.5", W.APP_VERSION)
check("DURATION_CAP >= 1800", W.DURATION_CAP >= PLATFORM_TIMELIT, str(W.DURATION_CAP))

# 2. 心跳
check("心跳上限 <= 60", W.HEARTBEAT_MAX <= 60, f"{W.HEARTBEAT_MIN}~{W.HEARTBEAT_MAX}")
gaps = [W._next_hb_gap(i) for i in range(20000)]
med = statistics.median(gaps)
longs = [g for g in gaps if g > 62]
check("常态心跳中位数 50~58", 50 <= med <= 58, f"{med:.1f}")
check("长尾占比 6%~14%", 0.06 <= len(longs) / len(gaps) <= 0.14,
      f"{len(longs) / len(gaps):.1%}")

# 3. 预设必须按平台学时
presets = W.WelearnApp.PRESETS
for name, p in presets.items():
    dlo, dhi = p["dur"]
    check(f"{name} 学时下限 >= 1800", dlo >= PLATFORM_TIMELIT,
          f"dur={dlo}~{dhi} lanes={p['lanes']} cap={p['cap']}")

# 4. 单节上限默认值（GUI 实例字段，用类定义上的默认值验证）
import inspect
src = inspect.getsource(W.WelearnApp.__init__)
check("lesson_cap 默认 >= 1800", "self.lesson_cap = 1800" in src,
      "self.lesson_cap = 1800" if "self.lesson_cap = 1800" in src else "不是 1800")

# 5. 安全档单日墙钟
p = presets["安全（推荐）"]
lo, hi = p["dur"]
lanes, cap = p["lanes"], p["cap"]
work = (lo + hi) / 2.0 * cap / 60.0 / lanes
rest = (cap // p["cooldown_every"]) * (sum(p["cooldown"]) / 2.0) / 60.0 / lanes
rest += (cap // p["big_break_every"]) * (sum(p["big_break"]) / 2.0) / 60.0 / lanes
total_h = (work + rest) / 60.0
check("安全档单日墙钟 4~6 小时", 4.0 <= total_h <= 6.0, f"{total_h:.2f} 小时")

# 6. 产能换算（这是回答"能不能单日刷完"的依据）
LESSONS = 139  # 本账号 2415 课程节数（实测）
hours = LESSONS * PLATFORM_TIMELIT / 3600.0
check("139 节 4 路 ≈ 17 小时", abs(hours / 4 - 17.4) < 0.5, f"{hours / 4:.1f}h")
check("139 节 6 路 ≈ 11.6 小时", abs(hours / 6 - 11.6) < 0.5, f"{hours / 6:.1f}h")

print()
print(f"结果: {len(fails)} 项失败" if fails else "结果: 全部通过")
sys.exit(1 if fails else 0)
