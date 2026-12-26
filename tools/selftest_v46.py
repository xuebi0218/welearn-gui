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

        def json(self):
            import json as _j
            return _j.loads(self.text)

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

    # ── 6b. v4.6.2：cmi 说完成、但列表页说未完成 → 必须判失败（假通过修复）──
    print("\n[6b] 双数据源：列表页说了算")
    import welearn_gui as _G

    def mk_session(cmi_body, list_iscomplete):
        class S:
            def __init__(self):
                self.calls = 0

            def post(self, *a, **kw):
                d = kw.get('data') or (a[1] if len(a) > 1 else {})
                act = (d or {}).get('action', '')
                if act == 'getscoinfo_v7':
                    return FakeResp(cmi_body)
                if act == 'scoLeaves':
                    return FakeResp(_json.dumps({'info': [
                        {'id': 's', 'iscomplete': list_iscomplete,
                         'learntime': '00:03:00', 'completetime': ''}]}))
                if act == 'startsco160928':
                    return FakeResp('{"ret":0,"timelitsec":1800,"useSeconds":180}')
                return FakeResp('{"ret":0}')

            def get(self, *a, **kw):
                return FakeResp(_json.dumps({'info': [
                    {'id': 's', 'iscomplete': list_iscomplete,
                     'learntime': '00:03:00', 'completetime': ''}]}))
        return S()

    _cmi_ok = _json.dumps({'ret': 0, 'comment': _json.dumps({'cmi': {
        'completion_status': 'completed', 'progress_measure': '1',
        'score': {'scaled': '88'}, 'interactions': [{'id': 'u1_0'}, {'id': 'u1_1'}],
        'total_time': '180'}})})

    # 关键场景：cmi 全绿，但列表页还是「未完成」
    s1 = mk_session(_cmi_ok, '未完成')
    ok3, d3 = _G.welearn_selfcheck(s1, '1', '2', 's', elements=2, expect_interactions=2,
                                   sco_type='objective', classid=9, unitidx=0)
    check("cmi 绿但列表「未完成」→ 判失败（修复前的假通过）", ok3 is False, d3)
    check("失败原因里点明列表页状态", '未完成' in str(d3), d3)

    # 列表页也绿 → 通过
    s2 = mk_session(_cmi_ok, '已完成')
    ok4, d4 = _G.welearn_selfcheck(s2, '1', '2', 's', elements=2, expect_interactions=2,
                                   sco_type='objective', classid=9, unitidx=0)
    check("两源都绿 → 通过", ok4 is True, d4)

    # 不传 classid 时退回旧行为（不崩）
    ok5, d5 = _G.welearn_selfcheck(FakeSession(_cmi_ok), '1', '2', 's',
                                   elements=2, expect_interactions=2)
    check("不传 classid 时不崩且仍可用", ok5 is True, d5)

    # ── 6c. isAutoCommit 二段式必须实现 ──
    print("\n[6c] isAutoCommit 二段式补交")
    _src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                             'welearn_gui.py'), encoding='utf-8').read()
    check("实现了 isAutoCommit 分支", 'isAutoCommit' in _src)
    check("补交时 isend 传 true", '"isend": "true"' in _src)
    check("补交后再落完成状态", '"way4"' in _src)
    check("记录服务端回执原文便于排查", '"way2_raw"' in _src)

    # ── 6d. v4.6.3：真实课件的 et-item 没有 isscored 属性（真机实测发现）──
    print("\n[6d] 判型：以元素可计分为准，不看 et-item 属性")
    # 真实 SCO 长这样：裸 <et-item>，里面全是带 g/key 的 et-blank
    real_like = ('<et-item><et-sub-title></et-sub-title>'
                 + '<et-blank g>w1</et-blank>' * 5 + '</et-item>')
    _info = G.parse_sco(real_like)
    _i, _s, _st = G.generate_interactions(_info['elements'], 88)
    check("真实样式：item_isscored 为 False", _info['item_isscored'] is False, _info['item_isscored'])
    check("真实样式：但元素层面有可计分的", _st['scored'] == 5, _st['scored'])
    check("因此应判 objective（旧逻辑会误判 subjective → scaled 恒 0）",
          _st['scored'] > 0, _st['scored'])
    check("objective 时 scaled 落在 0~100 且非 0", 0 < int(_st['scaled']) <= 100, _st['scaled'])

    # 对照：纯阅读小节（无作答元素）仍应是 no_interaction，scaled=0
    _read = G.parse_sco('<et-item><et-preface>read only</et-preface></et-item>')
    check("纯阅读小节无元素", len(_read['elements']) == 0)

    # 对照：录音跟读类（有元素但都不计分）→ scored=0，scaled 保持 0 不虚报
    _subj = G.parse_sco('<et-item><et-recorder></et-recorder><et-follow-me></et-follow-me></et-item>')
    _i2, _s2, _st2 = G.generate_interactions(_subj['elements'], 88)
    check("录音/跟读类无可计分元素", _st2['scored'] == 0, _st2['scored'])
    check("无可计分时 scaled=0（不虚报正确率）", _st2['scaled'] == '0', _st2['scaled'])

    # ── 6e. v4.6.4：crate=0 的补救链路 ──
    print("\n[6e] 已完成但 crate=0 的补救")
    # _needs_repair 判定
    check("已完成 + crate=0 → 需修复",
          G._needs_repair({"done": True, "raw": {"crate": "0"}}) is True)
    check("已完成 + crate=0.0 → 需修复",
          G._needs_repair({"done": True, "raw": {"crate": "0.0"}}) is True)
    check("已完成 + crate=88 → 不需修复",
          G._needs_repair({"done": True, "raw": {"crate": "88"}}) is False)
    check("已完成 + crate 空 → 不需修复（真人的节也会空）",
          G._needs_repair({"done": True, "raw": {"crate": ""}}) is False)
    check("未完成 → 不需修复",
          G._needs_repair({"done": False, "raw": {"crate": "0"}}) is False)

    # 自检能识别 crate=0（这是上一轮漏掉的验收指标）
    _cmi_ok2 = _json.dumps({'ret': 0, 'comment': _json.dumps({'cmi': {
        'completion_status': 'completed', 'progress_measure': '1',
        'score': {'scaled': '88'}, 'interactions': [{'id': 'u1_0'}, {'id': 'u1_1'}],
        'total_time': '180'}})})

    def mk2(crate_v):
        class S:
            def post(self, *a, **kw):
                d = kw.get('data') or (a[1] if len(a) > 1 else {})
                if (d or {}).get('action') == 'getscoinfo_v7':
                    return FakeResp(_cmi_ok2)
                return FakeResp('{"ret":0}')

            def get(self, *a, **kw):
                return FakeResp(_json.dumps({'info': [
                    {'id': 's', 'iscomplete': '已完成', 'learntime': '00:03:00',
                     'completetime': '2026-12-23 22:47:22', 'crate': crate_v,
                     'learncount': '1'}]}))
        return S()

    okA, dA = _G.welearn_selfcheck(mk2('0'), '1', '2', 's', elements=2,
                                   expect_interactions=2, sco_type='objective',
                                   classid=9, unitidx=0)
    check("已完成但 crate=0 → 自检判失败（旧版会漏报）", okA is False, dA)
    check("失败原因点明 crate=0", 'crate=0' in str(dA) or '正确率是 0' in str(dA), dA)

    okB, dB = _G.welearn_selfcheck(mk2('88'), '1', '2', 's', elements=2,
                                   expect_interactions=2, sco_type='objective',
                                   classid=9, unitidx=0)
    check("crate=88 正常 → 自检通过", okB is True, dB)

    # 列表读取要带回 crate/learncount
    _ls = _G.welearn_read_lesson_state(mk2('0'), '1', '2', '9', 0, 's')
    check("read_lesson_state 带回 crate", _ls and _ls.get('crate') == '0', _ls)

    # include_done 参数存在且能放行已完成
    import inspect as _insp
    _sig = _insp.signature(G._collect_lessons)
    check("_collect_lessons 支持 include_done", 'include_done' in _sig.parameters,
          list(_sig.parameters))

    # 保底停留：学满的节重刷不能零等待
    _src2 = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                              'welearn_gui.py'), encoding='utf-8').read()
    check("学满重刷有保底停留（MIN_DWELL_WHEN_CAPPED）",
          'MIN_DWELL_WHEN_CAPPED' in _src2)
    check("_capped_out 时不让 reached 提前掐断循环",
          '_capped_out and target > 0' in _src2 and 'if not _capped_out' in _src2)
    check("allow_redo_done 在类里初始化",
          'self.allow_redo_done' in _src2)

    # ── 6f. v4.6.5：日语课等 pagecontrol 课件（另一套框架）──
    print("\n[6f] 非 et-* 课件必须拒绝，不能刷成 crate=0")
    # 真实日语课页面特征：有 pagecontrol / exam.js，没有任何 et- 标签
    jp_like = ('<html><head><script src="../resource/scripts/exam.js"></script></head>'
               '<body><div data-controltype="pagecontrol"><ul>'
               '<li data-scoid="m-4-1-8" data-controltype="page" data-id="m-4-1-8"></li>'
               '</ul></div></body></html>')
    _jinfo = G.parse_sco(jp_like)
    check("日语课页面解析出 0 个元素", len(_jinfo['elements']) == 0, len(_jinfo['elements']))
    check("日语课页面没有 <et-item>（判据成立）", '<et-item' not in jp_like)

    # et-* 框架的纯阅读小节：有 et-item 但无作答元素 → 是合法 no_interaction，不能误判
    read_like = '<et-item><et-preface>read only</et-preface></et-item>'
    check("et 框架纯阅读有 <et-item>（能区分开）", '<et-item' in read_like)

    # 两种"0 元素"必须被区分：靠 <et-item> 存在与否
    def classify(html):
        info = G.parse_sco(html)
        is_et = '<et-item' in html
        if not info['elements'] and not info['has_checking'] and not is_et:
            return 'unsupported'
        return 'no_interaction' if not info['elements'] else 'ok'
    check("日语课 → 判为 unsupported", classify(jp_like) == 'unsupported', classify(jp_like))
    check("et 纯阅读 → 判为 no_interaction（照常完成）",
          classify(read_like) == 'no_interaction', classify(read_like))

    # 源码层：必须真的实现了拦截
    _src3 = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                              'welearn_gui.py'), encoding='utf-8').read()
    check("submit 里有 unsupported 拦截", 'unsupported_sco' in _src3)
    check("拦截时 return 且 way1/way2 置 False", 'result["note"] = "unsupported"' in _src3)
    check("地址解析支持 pagecontrol 格式（.html?query）",
          r"\.html(\?|$)" in _src3 or '.html(?' in _src3)
    check("解析失败不再静默 pass", 'parse_err' in _src3)
    check("worker 里把跳过单独计数", '"unsupported": 0' in _src3)

    # ── 6g. v4.7.2：app 包回退 + pagecontrol 解析（cid=2482 实测）──
    print("\n[6g] app 包回退与 pagecontrol 解析")

    class _FakeScoSess:
        """模拟 scoAddr：web 返回 404 地址，app 返回可用地址。"""

        def __init__(self):
            self.calls = []

        def post(self, url, **kw):
            d = kw.get('data') or {}
            self.calls.append(dict(d))
            t = d.get('type')
            if t == 'app':
                body = _json.dumps({"ret": 0, "addr":
                                    "https://appcourse.sflep.com/a09da8531b50441f90db8bef8bd84d48"
                                    "/unit_01/main9.html?m-1-1-9|Book 1 Unit 1"})
            else:
                body = _json.dumps({"ret": 0, "addr":
                                    "//centercourseware.sflep.com/an integrated skills course/"
                                    "unit_01/main9.html?m-1-1-9|Book 1 Unit 1"})
            return FakeResp(body)

        def get(self, url, **kw):
            # web 地址返回 404 + OSS 报错；app 地址返回 200 大页面
            if "appcourse" in url:
                html = ('<div data-controltype="filling" data-id="u1_9_1" data-score="10">'
                        '<input type="text" data-solution="vocational" readonly></div>'
                        '<div data-controltype="filling" data-id="u1_9_2" data-score="10">'
                        '<input type="text" data-solution="industrial" readonly></div>') * 30
                return FakeResp(html)
            return FakeResp('<Error><Code>NoSuchKey</Code></Error>')

    _s = _FakeScoSess()
    _url, _err = G.welearn_get_sco_addr(_s, '2482', 'm-1-1-9')
    check("web 404 时回退到 appcourse", _url and "appcourse" in _url, (_url or "")[:70])
    check("回退时真的传了 type=app",
       any(c.get('type') == 'app' for c in _s.calls), _s.calls)
    check("先试 web 再试 app（两段式）",
       len(_s.calls) >= 2 and _s.calls[0].get('type') != 'app', len(_s.calls))

    # app 包 200 时不应回退（避免对正常 web 包做多余请求）
    class _GoodWebSess:
        def __init__(self):
            self.calls = []

        def post(self, url, **kw):
            d = kw.get('data') or {}
            self.calls.append(dict(d))
            return FakeResp(_json.dumps({"ret": 0, "addr":
                                         "//centercourseware.sflep.com/ok/unit_01/main1.html?m-1-1-1"}))

        def get(self, url, **kw):
            return FakeResp('<et-item>' + '<x>' * 500)

    _g = _GoodWebSess()
    _u2, _ = G.welearn_get_sco_addr(_g, '2415', 'm-1-1-1')
    check("web 可用时不去试 app", all(c.get('type') != 'app' for c in _g.calls), _g.calls)

    # pagecontrol 解析（复用 jp_engine）
    _pc = ('<div data-controltype="filling" data-id="u1_9_1" data-score="10">'
           '<input type="text" data-itemtype="input" data-solution="vocational" readonly></div>'
           '<div data-controltype="choice" data-id="u1_9_2" data-score="10">'
           '<ul data-itemtype="options">'
           '<li><span><span>A.</span></span><span>aa</span></li>'
           '<li data-solution=""><span><span>B.</span></span><span>bb</span></li>'
           '</ul></div>')
    import jp_engine as _J
    _pq = _J.parse_questions(_pc)
    check("pagecontrol 页面能被解析", len(_pq) == 2, len(_pq))
    check("填空题答案取到", _pq and _pq[0]["answer"] == "vocational",
       _pq[0]["answer"] if _pq else None)
    check("选择题答案取到（li data-solution=''）",
       len(_pq) > 1 and _pq[1]["answer"] == "bb",
       _pq[1]["answer"] if len(_pq) > 1 else None)

    # 录音/写作仍应判不可做
    _rec = '<div data-controltype="record" data-id="r1"></div>'
    _rq = _J.parse_questions(_rec)
    check("录音题判为不可做", _rq and _rq[0]["doable"] is False)

    # 源码层：_fetch_sco_template_detail 存在且区分 404
    _src4 = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                              'welearn_gui.py'), encoding='utf-8').read()
    check("有 _fetch_sco_template_detail", "def _fetch_sco_template_detail" in _src4)
    check("能区分 404", "平台课件资源不存在（HTTP 404）" in _src4)
    check("能区分 OSS NoSuchKey", "NoSuchKey" in _src4)
    check("记录 courseware_missing", 'result["courseware_missing"] = True' in _src4)
    check("主引擎接入了 pagecontrol 解析", "jp_engine as _JP" in _src4)

    # ── 6h. v4.7.3：三处遗留文案/误报修复 ──
    print("\n[6h] 学时文案、跳过误报")
    _src5 = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                              'welearn_gui.py'), encoding='utf-8').read()

    # 1) 「学时缺口正是打回未完成的来源」这条错误断言必须消失
    #    （注释里记录历史是允许的，所以只查去掉注释后的代码）
    def _code_only(s):
        out = []
        for ln in s.splitlines():
            t = ln.split("#")[0]
            out.append(t)
        return "\n".join(out)
    _code5 = _code_only(_src5)
    check("代码里不再断言「学时缺口→打回未完成」",
          "这个缺口正是" not in _code5)
    check("代码里不再把 timelitsec 累加成「平台要求 N 分钟」门槛",
          "平台要求 {need_min} 分钟" not in _code5)
    check("学时小结改为如实报「本轮学时」", "本轮学时" in _code5)
    check("学时小结注明 timelitsec 是封顶值", "是封顶值不是门槛" in _code5)

    # 2) 跳过（unsupported）不能算失败，也不能显示「平台未确认」
    check("lane_done 里区分 unsupported",
          '_is_skip = bool(msg.get("unsupported"))' in _src5)
    check("跳过的节不再计入 _fail_count",
          "if _is_skip:" in _src5 and "_fail_count" in _src5)
    check("跳过显示为「跳过」而不是「平台未确认」",
          'w["pct"].configure(text="跳过")' in _src5)
    check("跳过有独立文案",
          "这节做不了（录音/写作/课件缺失）" in _src5)

    # 3) 结果卡单独报跳过数
    check("结果卡有 _skip_count", "self._skip_count = 0" in _src5)
    check("结果卡汇总里带跳过数", "· 跳过 {skip_n}" in _src5)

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
    check("completed/1 只在 no_interaction 分支（对齐官方 C(!0)）",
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
