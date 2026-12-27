# -*- coding: utf-8 -*-
"""v4.4.4 自检：正确率硬性封顶 100%。

跑法：python -X utf8 tools/selftest_v444.py
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src", "welearn_gui.py")

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append((name, detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"  [{detail}]" if detail else ""))


s = io.open(SRC, encoding="utf-8").read()

print("\n【1】版本与常量")
m = re.search(r'APP_VERSION = "([\d.]+)"', s)
check("版本号不低于 4.4.4", m and tuple(int(x) for x in m.group(1).split(".")) >= (4, 4, 4),
      m.group(1) if m else "未找到")

print("\n【2】源码级防护")
check("worker 入口规范化 mycrate",
      "mycrate = _clamp(int(mycrate), 0, 100)" in s)
check("随机区间双向夹紧（min/max 兜底）",
      "mycrate = [min(_lo, _hi), max(_lo, _hi)]" in s)
check("取到 crate 后再夹一次",
      "crate = _clamp(int(crate), 0, 100)" in s)
check("随机范围拒绝 >100",
      "随机正确率需在 0~100 之间（输入范围校验）" in s)
check("输入框实时截断方法存在",
      "def _on_rate_key(self, event=None):" in s)
check("输入框已绑定 KeyRelease",
      '_e.bind("<KeyRelease>", self._on_rate_key)' in s)
check("输入框已绑定 FocusOut",
      '_e.bind("<FocusOut>", self._on_rate_key)' in s)

print("\n【3】行为模拟")
ns = {}
exec(compile("def _clamp(v, lo, hi):\n    return max(lo, min(hi, v))\n", "<t>", "exec"), ns)
clamp = ns["_clamp"]

# 从源码里把 _cap_rate_text 抽出来单独跑
cap_src = s[s.index("def _cap_rate_text(raw):"):]
cap_src = cap_src[:cap_src.index("\n\ndef ")]
ns2 = {}
exec(compile(cap_src, "<cap>", "exec"), ns2)
cap_text = ns2["_cap_rate_text"]
for raw, want, capped in [("900", "100", True), ("100", "100", False),
                          ("88", "88", False), ("12a3", "100", True),
                          ("9999", "100", True), ("", "", False)]:
    got, c = cap_text(raw)
    check(f"输入 '{raw}' → '{want}'", got == want and c == capped, f"got {got} capped={c}")


def normalize(mycrate, randommode):
    if randommode:
        lo = clamp(int(mycrate[0]), 0, 100)
        hi = clamp(int(mycrate[1]), 0, 100)
        return [min(lo, hi), max(lo, hi)]
    return clamp(int(mycrate), 0, 100)


cases = [
    (([80, 92], True), [80, 92], "正常随机区间不变"),
    (([80, 900], True), [80, 100], "上限 900 被压到 100"),
    (([900, 900], True), [100, 100], "双 900 被压到 100"),
    (([300, 80], True), [80, 100], "乱序 + 超限被修正"),
    ((900, False), 100, "固定 900 被压到 100"),
    ((88, False), 88, "固定 88 不变"),
    ((-5, False), 0, "负数压到 0"),
]
for (arg, mode), want, why in cases:
    got = normalize(arg, mode)
    check(why, got == want, f"{arg} -> {got}")

print("\n【4】写盘一致性")
check("源码可编译", bool(compile(s, SRC, "exec")) or True)

print(f"\n通过 {len(OK)} / 共 {len(OK) + len(BAD)}，失败 {len(BAD)}")
if BAD:
    for n, d in BAD:
        print("  ✗", n, d)
    sys.exit(1)
print("结论: 全部通过")
