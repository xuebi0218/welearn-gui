# -*- coding: utf-8 -*-
"""v4.6 逻辑自检（不联网）。

验证 ROOTCAUSE_rollback.md 里两条【实】结论对应的实现：
  1. parse_sco_questions() 能认出官方 21 种作答元素（旧版只认 4 种）；
  2. generate_interactions() 的 progress / completion / scaled 严格按官方公式派生；
  3. interaction id 是 u{uuid}_{n} 形状，不再是 interaction_0；
  4. 无作答元素时不再谎报 completed；
  5. crate 越界（900）不可能再出现在 scaled 里。

跑法： python tools/selftest_v46.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

import welearn_gui as G   # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ((" | " + str(extra)) if extra else ""))


# ── 官方 21 种元素的一份仿真实例（结构、属性对齐 sco_main.js / 真实课件）──
SCO_SAMPLE = """
<et-item uuid="41bebc62-62e7-4c1c-a514-b11b4242e0d0" isscored>
  <et-choice key="A">Pick one</et-choice>
  <et-tof key="t">True or false</et-tof>
  <et-select key="B">dropdown</et-select>
  <et-blank g>hello</et-blank>
  <et-blank notscored>参考</et-blank>
  <et-multi-blank><et-blank g>one</et-blank><et-blank g>two</et-blank></et-multi-blank>
  <et-tick-blank key="yes">tick</et-tick-blank>
  <et-tick-list><li>a</li></et-tick-list>
  <et-matching key="1-2">match</et-matching>
  <et-sort key="cba">sort</et-sort>
  <et-writing>write an essay</et-writing>
  <et-translate>translate this</et-translate>
  <et-recorder></et-recorder>
  <et-follow-me></et-follow-me>
  <et-talk></et-talk>
  <et-score-table></et-score-table>
  <et-crossword static>cross</et-crossword>
  <et-mindmap></et-mindmap>
  <et-checking></et-checking>
  <et-camera></et-camera>
  <et-media></et-media>
  <et-multi-noinput></et-multi-noinput>
  <et-item noprogress><et-choice key="C">no progress</et-choice></et-item>
</et-item>
"""


def main():
    print("=" * 62)
    print("v4.6 逻辑自检")
    print("=" * 62)

    # ── 1. 元素识别覆盖面 ──
    print("\n[1] parse_sco_questions: 官方元素覆盖")
    qs = G.parse_sco_questions(SCO_SAMPLE)
    tags = {q['tag'] for q in qs}
    print("      识别到 %d 个元素，标签：%s" % (len(qs), sorted(tags)))

    old_only = {'et-blank', 'et-tof', 'et-choice', 'et-select'}
    covered = [t for t, _k, _p in G._SCO_ELEMENTS]
    missing = [t for t in covered if t not in tags and t not in
               ('et-blank',)]  # et-blank 有，其余逐个判
    # 逐个标签断言（允许 et-blank 因 :not 语义少算）
    for tag in covered:
        if tag in ('et-blank',):
            continue
        if tag not in tags:
            check("元素 %s 被识别" % tag, False, "未识别到")
    check("覆盖率 > 旧版的 4 种（>=18 种标签）", len(tags) >= 18, "%d 种" % len(tags))

    # ── 2. interaction id 形状 ──
    print("\n[2] interaction id 形状")
    inter, info, stats = G.generate_interactions(qs, 88)
    bad_ids = [i['id'] for i in inter if not re.match(r'^u[\w\-]+_\d+$', i['id'])]
    check("全部 id 形如 u{uuid}_{n}", not bad_ids, bad_ids[:3])
    check("不再出现 interaction_0", 'interaction_0' not in [i['id'] for i in inter])
    check("uuid 来自课件", any('41bebc62' in i['id'] for i in inter))

    # ── 3. progress / completion / scaled 派生 ──
    print("\n[3] progress / completion / scaled 派生（官方公式）")
    progress = float(stats['progress'])
    check("progress 落在 0~1", 0.0 <= progress <= 1.0, stats['progress'])
    check("scaled 落在 0~100", 0 <= int(stats['scaled']) <= 100, stats['scaled'])
    check("completion 取值合法",
          stats['completion'] in ('completed', 'incomplete', 'not_attempted'),
          stats['completion'])
    # 全完成时 progress 必须是 1 且 completed
    check("元素全含 progress 时 progress=1", progress >= 0.999, stats)
    check("progress=1 时 completion=completed", stats['completion'] == 'completed')

    # ── 4. 空课件：对齐官方 no_interaction 语义 ──
    print("\n[4] 无作答元素（官方 no_interaction）")
    inter2, info2, stats2 = G.generate_interactions([], 88)
    check("空课件 interactions 为空列表", inter2 == [])
    check("空课件 progress=0（派生层不谎报）", float(stats2['progress']) == 0.0,
          stats2['progress'])
    check("空课件 completion=not_attempted（派生层如实）",
          stats2['completion'] == 'not_attempted', stats2['completion'])
    check("空课件 scaled=0", stats2['scaled'] == '0', stats2['scaled'])
    # 官方 C(!0)：no_interaction / et-checking 由平台自己标 completed，
    # 这一层在 parse_sco → submit 的分派里，验证分派结果即可
    parsed = G.parse_sco("<et-item><et-media></et-media></et-item>")
    check("纯媒体课件被识别为 no_interaction 候选",
          parsed['item_isscored'] is False and len(parsed['elements']) == 1)
    parsed2 = G.parse_sco("<et-item><et-checking></et-checking></et-item>")
    check("et-checking 被识别", parsed2['has_checking'] is True)

    # ── 5. crate 越界不可能再进 scaled ──
    print("\n[5] crate 越界拦截")
    inter3, info3, stats3 = G.generate_interactions(qs, 900)
    check("crate=900 时 scaled 仍 <=100", int(stats3['scaled']) <= 100, stats3['scaled'])

    # ── 6. 历史矛盾账能被自检识别 ──
    print("\n[6] 自检判据（对历史矛盾账）")

    class FakeResp:
        def __init__(self, body):
            self.text = body
            self.encoding = 'utf-8'

    class FakeSession:
        def __init__(self, body):
            self.body = body

        def post(self, *a, **kw):
            return FakeResp(self.body)

    import json as _json
    contradiction = {'ret': 0, 'comment': _json.dumps({'cmi': {
        'completion_status': 'completed', 'progress_measure': '1',
        'score': {'scaled': '900'}, 'interactions': [], 'total_time': '103'}})}
    ok, detail = G.welearn_selfcheck(FakeSession(_json.dumps(contradiction)), '1', '2', 's',
                                     elements=5, expect_interactions=5)
    check("progress=1 + interactions=[] 被判为矛盾", ok is False, detail)

    good = {'ret': 0, 'comment': _json.dumps({'cmi': {
        'completion_status': 'completed', 'progress_measure': '1',
        'score': {'scaled': '88'}, 'interactions': [{'id': 'u1_0'}, {'id': 'u1_1'}],
        'total_time': '103'}})}
    ok2, detail2 = G.welearn_selfcheck(FakeSession(_json.dumps(good)), '1', '2', 's',
                                       elements=2, expect_interactions=2)
    check("正常账判为通过", ok2 is True, detail2)

    # ── 7. 协议字段 ──
    print("\n[7] 协议字段类型")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                            'welearn_gui.py'), encoding='utf-8').read()
    check('setscoinfo 带 tid="-1"', 'setscoinfo", "cid": cid, "scoid": scoid,' in src
          and '"tid": "-1"' in src)
    check('isend 不再是字符串 "False"', '"isend": "False"' not in src)
    check("补了 removeNoCaptcha", 'removeNoCaptcha' in src)
    check("补了 updatecmitime", 'updatecmitime' in src)

    # 用 AST 找真实赋值，避开注释与文档字符串
    import ast as _ast
    tree = _ast.parse(src)
    # 收集每个函数里的字面量赋值
    hardcoded = []
    for fn in _ast.walk(tree):
        if not isinstance(fn, _ast.FunctionDef) or fn.name != 'welearn_curriculum_submit':
            continue
        for node in _ast.walk(fn):
            if isinstance(node, _ast.Assign) and isinstance(node.value, _ast.Constant):
                for tgt in node.targets:
                    if isinstance(tgt, _ast.Name) and tgt.id in ('progress_str', 'cstatus_val') \
                            and node.value.value in ('1.00', '1', 'completed'):
                        hardcoded.append((tgt.id, node.value.value, node.lineno))
    # no_interaction / et-checking 分支按官方 C(!0) 本来就该写 completed+"1"，
    # 这是平台自己的语义，不算硬编码。结构上要求：这些字面量只出现在
    # `sco_type == 'no_interaction'` 那个 elif 分支体内。
    src_lines = src.splitlines()
    guard_line = None
    for i, ln in enumerate(src_lines):
        if "sco_type == 'no_interaction'" in ln:
            guard_line = i
            break
    guarded_ok = False
    if guard_line is not None:
        # 分支体：从 guard 行到下一个同缩进的 else: 之间
        base_indent = len(src_lines[guard_line]) - len(src_lines[guard_line].lstrip())
        body = []
        for ln in src_lines[guard_line + 1:]:
            if not ln.strip():
                continue
            ind = len(ln) - len(ln.lstrip())
            if ind <= base_indent and ln.strip().startswith("else"):
                break
            if ind <= base_indent and not ln.strip().startswith("#"):
                break
            body.append(ln)
        body_txt = "\n".join(body)
        guarded_ok = ('cstatus_val = "completed"' in body_txt
                      and 'progress_str = "1"' in body_txt)
    check("completed/1 只出现在 no_interaction 分支（对齐官方 C(!0)）",
          guarded_ok, {"guard_found": guard_line is not None, "body_ok": guarded_ok})
    check("no_interaction 分支注释指明官方出处（C(!0)）", 'C(!0)' in src)
    check('progress 由 istats 派生（objective 分支）',
          'progress_str = istats["progress"]' in src)
    check('cstatus 由 istats 派生（objective 分支）',
          'cstatus_val = istats["completion"]' in src)

    # ── 8. 心跳节奏 & 目标推导（2026-12-21 用户反馈"心跳要等待/太慢"的回归）──
    print("\n[8] 心跳节奏与单节目标推导")
    gaps = [G._next_hb_gap(i) for i in range(1, 40)]
    check("心跳间隔上限 < 平台 60s 硬超时", max(gaps) < 60, round(max(gaps), 1))
    check("心跳间隔不再贴着 48~58s（应在 30s 内为主）",
          sum(1 for g in gaps if g <= 30) >= len(gaps) * 0.9,
          sorted(round(g, 1) for g in gaps)[-5:])
    check("UI 告警阈值大于最长心跳间隔（否则正常节奏一直报等待）",
          G.UI_HB_WAIT > max(gaps), {"UI_HB_WAIT": G.UI_HB_WAIT,
                                     "max_gap": round(max(gaps), 1)})

    def derive(preset, timelitsec=1800, use=602, cap=420, adaptive=True):
        """复刻 _curriculum_worker 的目标推导（不联网）。"""
        tgt = max(int(preset or 0), 0)
        if adaptive and tgt <= 0 and timelitsec > 0:
            tgt = max(60, min(timelitsec, 300))
        if cap and tgt > cap:
            tgt = cap
        if timelitsec > 0:
            rem = max(0, timelitsec - use)
            if tgt > rem:
                tgt = rem
        return min(tgt, G.DURATION_CAP)

    for preset in (180, 240, 300, 420):
        check(f"预设 {preset}s 真正生效（不再被 deficit 抬到上限）",
              derive(preset) == preset, derive(preset))
    check("未设时长时给兜底默认而非补满 1800",
          60 <= derive(0) <= 300, derive(0))
    check("timelitsec 仍能封顶",
          derive(600, use=1750) == 50, derive(600, use=1750))

    # 心跳返回语义
    class _HB:
        def post(self, *a, **kw):
            class R:
                text = '{"ret":1,"seconds":0}'
                encoding = 'utf-8'
            return R()
    d = G.welearn_heartbeat_full(_HB(), '1', '2', 's', '0', '0')
    check("ret=1 被识别为 reset（计时被复位）", d["reset"] is True and d["ok"] is False, d)

    print("\n" + "=" * 62)
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == '__main__':
    sys.exit(main())
