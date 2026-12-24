# -*- coding: utf-8 -*-
"""v4.6.4 完整审计：静态 + 行为 + 回归。

分三部分：
  A. 静态审计 —— 改动点是否都实现、有没有半截改动、有没有遗漏的过滤点
  B. 行为审计 —— 关键函数用假数据跑一遍，确认真的按预期工作
  C. 回归审计 —— 确认没把原有功能改坏

跑法： python tools/audit_v464.py
"""
import ast
import inspect
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, os.path.join(ROOT, 'src'))

import welearn_gui as G   # noqa: E402

SRC = open(os.path.join(ROOT, 'src', 'welearn_gui.py'), encoding='utf-8').read()
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""))


class Resp:
    def __init__(self, b):
        self.text = b
        self.encoding = 'utf-8'

    def json(self):
        return json.loads(self.text)


def sess(cmi_obj=None, lesson=None, extra_actions=None):
    """构造一个能应答各类 action 的假 session。"""
    cmi_body = json.dumps({'ret': 0, 'comment': json.dumps({'cmi': cmi_obj})}) if cmi_obj else '{"ret":-1,"msg":"学习数据不正确"}'

    class S:
        def post(self, *a, **kw):
            d = kw.get('data') or (a[1] if len(a) > 1 else {})
            act = (d or {}).get('action', '')
            if extra_actions and act in extra_actions:
                return Resp(extra_actions[act])
            if act == 'getscoinfo_v7':
                return Resp(cmi_body)
            if act == 'startsco160928':
                return Resp('{"ret":0,"timelitsec":1800,"useSeconds":0}')
            return Resp('{"ret":0}')

        def get(self, *a, **kw):
            info = [lesson] if lesson else []
            return Resp(json.dumps({'info': info}))
    return S()


def main():
    print("=" * 64)
    print("A. 静态审计")
    print("=" * 64)

    # A1 语法与结构
    try:
        tree = ast.parse(SRC)
        ck("文件语法正确", True)
    except SyntaxError as e:
        ck("文件语法正确", False, f"line {e.lineno} {e.msg}")
        return 1

    funcs = {n.name: n.lineno for n in tree.body if isinstance(n, ast.FunctionDef)}
    for fn in ('_needs_repair', '_collect_lessons', 'welearn_read_lesson_state',
               'welearn_selfcheck', 'welearn_curriculum_submit'):
        ck(f"{fn} 存在", fn in funcs, funcs.get(fn))

    # A2 无半截改动：关键标识成对出现
    pairs = [
        ("include_done 形参", "include_done=False", "include_done=_allow_redo"),
        ("repair 分支", 'elif kind == "repair"', '"only" not in'),  # 占位，下面单独判
    ]
    ck("include_done 形参与调用都在", "include_done=False" in SRC and "include_done=_allow_redo" in SRC)
    ck("repair 分支已实现", 'elif kind == "repair"' in SRC)
    ck("批量按钮 5 个已绑定", '"all", "none", "invert", "undone", "repair"' in SRC)
    ck("按钮文案含“只选需修复”", "只选需修复" in SRC)
    ck("allow_redo_done 已初始化", "self.allow_redo_done" in SRC)
    ck("保底停留常量存在", "MIN_DWELL_WHEN_CAPPED" in SRC)
    ck("_capped_out 已定义", "_capped_out" in SRC)
    ck("crate 进了 read_lesson_state", '"crate": str(c.get("crate"' in SRC)
    ck("自检检查 crate=0", "平台侧正确率是 0" in SRC)

    # A3 是否还有把已完成节无条件丢掉的地方
    #    允许出现的三处（都是正当用途，不是"过滤掉不给跑"）：
    #      · _default_selection        默认勾选本来就是"只勾未完成"
    #      · 汇总文案里的 undone 计数   只是统计显示
    #      · "只选未完成"按钮          用户主动选择，不是悄悄丢掉
    ALLOW = ("_default_selection", "undone = sum(", 'elif kind == "undone"')
    off = []
    for i, ln in enumerate(SRC.splitlines(), 1):
        s = ln.strip()
        if "and not it.get(\"done\")" not in s:
            continue
        # 看这一行前后是否属于允许的上下文
        ctx = "\n".join(SRC.splitlines()[max(0, i - 3):i])
        if any(a in ctx or a in s for a in ALLOW):
            continue
        off.append((i, s[:90]))
    ck("除默认勾选/统计/按钮外，没有别处把已完成过滤掉", not off, off)
    # 关键：执行链上必须能放行已完成
    ck("执行链 _collect_lessons 提供 include_done 且被使用",
       "include_done=False" in SRC and "include_done=_allow_redo" in SRC)

    # A4 没有遗留的 TODO/占位
    for bad in ("TODO", "FIXME", "pass  # 待", "XXX"):
        if bad in SRC:
            ck(f"无遗留 {bad}", False)
    ck("无遗留 TODO/FIXME 标记",
       not any(b in SRC for b in ("TODO", "FIXME")))

    print()
    print("=" * 64)
    print("B. 行为审计")
    print("=" * 64)

    # B1 _needs_repair 全矩阵
    cases = [
        ({"done": True, "raw": {"crate": "0"}}, True, "已完成 crate=0"),
        ({"done": True, "raw": {"crate": "0.0"}}, True, "已完成 crate=0.0"),
        ({"done": True, "raw": {"crate": "88"}}, False, "已完成 crate=88"),
        ({"done": True, "raw": {"crate": ""}}, False, "已完成 crate 空"),
        ({"done": True, "raw": {"crate": "-"}}, False, "已完成 crate=-"),
        ({"done": False, "raw": {"crate": "0"}}, False, "未完成"),
        ({"done": True}, False, "老数据无 raw"),
    ]
    for it, want, label in cases:
        got = G._needs_repair(it)
        ck(f"_needs_repair: {label} → {want}", got is want, got)

    # B2 read_lesson_state 带回 crate / learncount
    les = {"id": "s", "iscomplete": "已完成", "learntime": "00:05:00",
           "completetime": "2026-12-23 22:47:22", "crate": "0", "learncount": "2"}
    st = G.welearn_read_lesson_state(sess(lesson=les), '1', '2', '9', 0, 's')
    ck("read_lesson_state 带回 crate", st and st.get('crate') == '0', st)
    ck("read_lesson_state 带回 learncount", st and st.get('learncount') == '2', st)

    # B3 自检四态
    cmi_ok = {'completion_status': 'completed', 'progress_measure': '1',
              'score': {'scaled': '88'}, 'interactions': [{'id': 'a'}, {'id': 'b'}],
              'total_time': '180'}
    s1 = sess(cmi_ok, {**les, 'iscomplete': '未完成', 'crate': ''})
    r1 = G.welearn_selfcheck(s1, '1', '2', 's', 2, 2, 'objective', 9, 0)
    ck("列表未完成 → 判失败", r1[0] is False, r1[1][:60])

    s2 = sess(cmi_ok, les)
    r2 = G.welearn_selfcheck(s2, '1', '2', 's', 2, 2, 'objective', 9, 0)
    ck("已完成但 crate=0 → 判失败", r2[0] is False, r2[1][:60])

    s3 = sess(cmi_ok, {**les, 'crate': '88'})
    r3 = G.welearn_selfcheck(s3, '1', '2', 's', 2, 2, 'objective', 9, 0)
    ck("已完成且 crate=88 → 通过", r3[0] is True, r3[1][:60])

    s4 = sess(cmi_ok, {**les, 'crate': '88'})
    r4 = G.welearn_selfcheck(s4, '1', '2', 's', 2, 2, 'subjective', 9, 0)
    ck("subjective 不按 crate 判失败", r4[0] is True, r4[1][:60])

    # B4 目标推导：学满重刷要有保底
    sig = inspect.signature(G.welearn_curriculum_submit)
    ck("submit 支持 adaptive/lesson_cap", 'lesson_cap' in sig.parameters)

    # B5 include_done 真的放行
    ck("_collect_lessons 有 include_done 形参",
       'include_done' in inspect.signature(G._collect_lessons).parameters)

    print()
    print("=" * 64)
    print("C. 回归审计（确认没改坏原有功能）")
    print("=" * 64)

    # C1 元素解析仍然完整
    html = ('<et-item uuid="U1" isscored>' + '<et-choice key="A">q</et-choice>' * 3 +
            '</et-item>')
    info = G.parse_sco(html)
    ck("解析器仍能识别元素", len(info['elements']) == 3, len(info['elements']))

    # C2 派生逻辑仍正确
    _i, _s, st2 = G.generate_interactions(info['elements'], 88)
    ck("progress 仍由元素派生", st2['progress'] == '1', st2['progress'])
    ck("scaled 仍在 0~100", 0 <= int(st2['scaled']) <= 100, st2['scaled'])
    ck("interaction id 仍是 u{uuid}_{n}", _i[0]['id'].startswith('u'), _i[0]['id'])

    # C3 空课件仍不谎报
    _i2, _s2, st3 = G.generate_interactions([], 88)
    ck("空课件 completion=not_attempted", st3['completion'] == 'not_attempted')
    ck("空课件 scaled=0", st3['scaled'] == '0')

    # C4 心跳常量没被改坏
    ck("心跳间隔 < 平台 60s", G.HEARTBEAT_MAX < 60, G.HEARTBEAT_MAX)
    ck("UI 阈值大于最长心跳", G.UI_HB_WAIT > G.HEARTBEAT_LONG, (G.UI_HB_WAIT, G.HEARTBEAT_LONG))

    # C5 时间窗口仍在
    ck("时段窗口常量存在", hasattr(G, 'in_active_window'))
    ck("08:00–23:00", G.DAY_START_HOUR == 8 and G.DAY_END_HOUR == 23)

    # C6 21 种元素清单没少
    ck("元素清单 21 种", len(G._SCO_ELEMENTS) == 21, len(G._SCO_ELEMENTS))

    print()
    print("=" * 64)
    print(f"审计结果：通过 {len(PASS)}，失败 {len(FAIL)}")
    print("=" * 64)
    if FAIL:
        for f in FAIL:
            print("  ✗", f)
        return 1
    print("全部通过")
    return 0


if __name__ == '__main__':
    sys.exit(main())
