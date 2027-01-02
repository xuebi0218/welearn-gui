# -*- coding: utf-8 -*-
"""v4.7.4 刷录音/写作 0 分修复：离线回归自检（不联网、不写平台）。

覆盖：
  A. generate_interactions 不再产出任何空白占位 interaction / INTERACTIONINFO；
  B. 录音、跟读、口语、写作、翻译等主观题 → 整节需人工，不生成 interaction；
  C. 客观题缺答案 → 整节拒绝（不能补空格）；
  D. 被动元素（et-media / et-checking）不当作题目；
  E. welearn_curriculum_submit 在解析后、任何 SCO 写请求之前直接拦截
     （manual / 缺答案 / 404 / 解析异常 / 不认识的页面），全程零 POST；
  F. et 纯阅读保持 no_interaction（不误伤）；
  G. 源码级：计数/文案/日志路径存在。

跑法： python tools/selftest_v474.py
"""
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

import welearn_gui as G   # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name
          + ((" | " + str(extra)) if extra else ""))


def gate(html, fetch_url_error=None, exc_in_addr=False):
    """用假 session 调真实 submit；任何网络调用都会立刻抛错并被记录。"""
    calls = []

    class BoomSession:
        def post(self, url, **kw):
            calls.append(("POST", url, kw.get("data")))
            raise RuntimeError("unexpected network POST")

        def get(self, url, **kw):
            calls.append(("GET", url, None))
            raise RuntimeError("unexpected network GET")

    orig_addr = G.welearn_get_sco_addr
    orig_fetch = G._fetch_sco_template_detail
    try:
        if exc_in_addr:
            def _addr(session, cid, scoid):
                raise ValueError("simulated address parse failure")
            G.welearn_get_sco_addr = _addr
        else:
            G.welearn_get_sco_addr = lambda session, cid, scoid: (
                "https://example.test/main.html?x", "")
        if fetch_url_error is not None:
            G._fetch_sco_template_detail = lambda session, url: (None, fetch_url_error)
        else:
            G._fetch_sco_template_detail = lambda session, url: (html, "")
        r = G.welearn_curriculum_submit(
            BoomSession(), 4395, 13353306, 798296, "m-1-2-37", 88, learntime=60)
    finally:
        G.welearn_get_sco_addr = orig_addr
        G._fetch_sco_template_detail = orig_fetch
    return r, calls


def main():
    print("=" * 60)
    print("v4.7.4 selftest: 禁止空白占位 interaction")

    # ── A. generate_interactions 禁止空白占位 ──
    print("\n[A] generate_interactions 绝不产出空白作答")
    pc_rec = ('<div data-controltype="record" data-id="speaking_200" '
              'data-recordindex="0"></div>')
    pc_wri = ('<div data-controltype="writing" data-id="writing1" '
              'data-score="10" data-writingmarkingcount="3">'
              '<textarea></textarea></div>')
    rec_elements = G.parse_sco(pc_rec)['elements']
    # parse_sco 不解析 pagecontrol；用归一化函数直接测
    import jp_engine as J
    pc_qs = J.parse_questions(pc_rec + pc_wri)
    check("jp_engine 能认出录音 & 写作控件", len(pc_qs) == 2, [q['type'] for q in pc_qs])
    norm = G._normalize_pagecontrol_questions(pc_qs)
    check("归一化：录音/写作全部归为需人工",
          norm['manual'] == ['record', 'writing'] and not norm['questions'],
          norm)
    ij, info, st = G.generate_interactions(rec_elements, 88)
    check("空答案 et 元素直接调用 generate 也不产出 interaction",
          ij == [] and info == "" and st['total'] == 0, (ij, st))
    # 即使用一个被迫带空白答案的客观题，generate 也必须丢弃
    blank_q = [{'tag': 'et-blank', 'kind': 'fill-in', 'answer': '   ',
                'scored': True, 'progress': True, 'index': 0}]
    ij2, info2, st2 = G.generate_interactions(blank_q, 88)
    check("空白答案客观题被 generate 丢弃（不补空格）",
          ij2 == [] and info2 == "" and st2['total'] == 0, (ij2, st2))
    # 主观题带答案也不能自动提交
    manual_q = [{'tag': 'et-writing', 'kind': 'essay', 'answer': 'A real essay',
                 'scored': True, 'progress': True, 'index': 0},
                {'tag': 'et-recorder', 'kind': 'performance', 'answer': 'audio',
                 'scored': True, 'progress': True, 'index': 1}]
    ij3, info3, st3 = G.generate_interactions(manual_q, 88)
    check("主观题即使有非空 key 也不自动作答",
          ij3 == [] and st3['total'] == 0, (ij3, st3))

    # 混合列表：只保留真实客观题；输出下标 / [INTERACTIONINFO] 编号连续
    mixed = [
        {'tag': 'et-choice', 'kind': 'choice', 'answer': 'A', 'scored': True,
         'progress': True, 'uuid': 'u1', 'index': 0},
        {'tag': 'et-writing', 'kind': 'essay', 'answer': '', 'scored': False,
         'progress': True, 'uuid': 'u2', 'index': 1},
        {'tag': 'et-media', 'kind': 'performance', 'answer': '', 'scored': False,
         'progress': True, 'uuid': 'u3', 'index': 2},
        {'tag': 'et-blank', 'kind': 'fill-in', 'answer': 'hello', 'scored': True,
         'progress': True, 'uuid': 'u4', 'index': 3},
        {'tag': 'et-tof', 'kind': 'true-false', 'answer': 't', 'scored': True,
         'progress': True, 'uuid': 'u5', 'index': 4},
    ]
    random.seed(1)
    ij4, info4, st4 = G.generate_interactions(mixed, 88)
    check("混合列表只输出 3 个真实客观题", len(ij4) == 3, len(ij4))
    check("无任何空白 learner_response",
          all(str(x['learner_response']).strip() for x in ij4),
          [x['learner_response'] for x in ij4])
    check("interaction id 仍为真实 u{uuid}_{index}",
          [x['id'] for x in ij4] == ['uu1_0', 'uu4_3', 'uu5_4'],
          [x['id'] for x in ij4])
    _nums = [int(x.split('[]', 1)[0]) for x in info4.split('$$')]
    check("[INTERACTIONINFO] 编号与输出数组下标连续", _nums == [0, 1, 2], _nums)
    check("完成度只按可作答元素派生", st4['total'] == 3
          and st4['progress'] == '1' and st4['completion'] == 'completed', st4)
    check("scaled 不超过 100", 0 <= int(st4['scaled']) <= 100, st4['scaled'])
    # 错答路径也不得产生空白
    wrong = []
    for q in [{'tag': 'et-tof', 'kind': 'true-false', 'answer': 't', 'scored': True,
               'progress': True, 'index': 0},
              {'tag': 'et-choice', 'kind': 'choice', 'answer': 'A', 'scored': True,
               'progress': True, 'index': 1},
              {'tag': 'et-blank', 'kind': 'fill-in', 'answer': 'hello', 'scored': True,
               'progress': True, 'index': 2},
              {'tag': 'et-matching', 'kind': 'matching', 'answer': 'ABCD', 'scored': True,
               'progress': True, 'index': 3}]:
        wrong.append(G._guess_wrong_response(q, 0))
    check("所有客观题型错答都非空", all(str(x).strip() for x in wrong), wrong)

    # ── B. 分类器 ──
    print("\n[B] 分类器：主观题 / 客观题 / 被动元素")
    et_rec = '<et-item uuid="u"><et-choice key="A">q</et-choice><et-recorder></et-recorder></et-item>'
    c_rec = G.classify_submission_elements(G.parse_sco(et_rec)['elements'])
    check("et-choice+et-recorder：只保留 choice，recorder 归需人工",
          len(c_rec['questions']) == 1 and c_rec['manual'] == ['et-recorder'], c_rec)
    for tag in ['et-writing', 'et-follow-me', 'et-talk', 'et-translate',
                'et-camera', 'et-score-table', 'et-mindmap', 'et-crossword',
                'et-multi-noinput']:
        _h = f'<et-item uuid="u"><{tag}></{tag}></et-item>'
        _c = G.classify_submission_elements(G.parse_sco(_h)['elements'])
        check(f"{tag} → 需人工", _c['manual'] == [tag] and not _c['questions'], _c)
    _h_media = '<et-item uuid="u"><et-media></et-media><et-checking></et-checking></et-item>'
    _c_media = G.classify_submission_elements(G.parse_sco(_h_media)['elements'])
    check("et-media / et-checking 为被动元素",
          not _c_media['manual'] and not _c_media['questions']
          and set(_c_media['skipped']) == {'et-media', 'et-checking'}, _c_media)
    _h_missing = '<et-item uuid="u"><et-choice>no key</et-choice><et-blank>   </et-blank></et-item>'
    _c_missing = G.classify_submission_elements(G.parse_sco(_h_missing)['elements'])
    check("客观题无 key / 空白答案 → missing_answer",
          _c_missing['missing_answer'] == ['et-choice', 'et-blank']
          and not _c_missing['questions'], _c_missing)
    _h_notsc = ('<et-item uuid="u"><et-blank notscored></et-blank>'
                '<et-blank g>real answer</et-blank></et-item>')
    _c_notsc = G.classify_submission_elements(G.parse_sco(_h_notsc)['elements'])
    check("空 notscored 忽略，有答案的客观题保留",
          _c_notsc['skipped'] == ['et-blank']
          and len(_c_notsc['questions']) == 1, _c_notsc)

    # ── C. submit 闸门：零写请求 ──
    print("\n[C] submit 在发任何 SCO 写请求之前拦截")
    r, calls = gate(pc_rec)
    check("Speak 录音页 → note=manual", r.get('note') == 'manual', r.get('note'))
    check("Speak 录音页 → 零网络调用", calls == [], calls)
    check("Speak 录音页 → 未提交 way1/way2=False",
          r.get('way1') is False and r.get('way2') is False and r.get('selfcheck') is False)
    check("Speak 录音页 → 日志含题型「录音」",
          '录音' in (r.get('parse_err') or '') and '录音' in (r.get('manual_types') or []),
          (r.get('parse_err'), r.get('manual_types')))
    r, calls = gate(pc_wri)
    check("Writing 写作页 → note=manual / 零调用",
          r.get('note') == 'manual' and calls == [], (r.get('note'), calls))
    check("Writing 写作页 → 日志含题型「写作」",
          '写作' in (r.get('parse_err') or '') and '写作' in (r.get('manual_types') or []),
          (r.get('parse_err'), r.get('manual_types')))
    r, calls = gate(et_rec)
    check("et 混合 录音+客观题 → 整节需人工 / 零调用",
          r.get('note') == 'manual' and calls == [], (r.get('note'), calls))
    r, calls = gate('<et-item uuid="u"><et-writing>Write an essay</et-writing></et-item>')
    check("et-writing → 整节需人工 / 零调用",
          r.get('note') == 'manual' and calls == [] and '写作' in (r.get('parse_err') or ''),
          (r.get('note'), r.get('parse_err'), calls))
    r, calls = gate('<et-item uuid="u"><et-follow-me></et-follow-me></et-item>')
    check("et-follow-me → 整节需人工 / 零调用",
          r.get('note') == 'manual' and calls == [], (r.get('note'), calls))

    # 客观题缺答案
    pc_choice_missing = ('<div data-controltype="choice" data-id="q1" data-score="10">'
                         '<ul data-itemtype="options">'
                         '<li><span><span>A.</span></span><span>aa</span></li>'
                         '<li><span><span>B.</span></span><span>bb</span></li>'
                         '</ul></div>')
    r, calls = gate(pc_choice_missing)
    check("pagecontrol 选择无答案 → unsupported / 零调用",
          r.get('note') == 'unsupported' and calls == [], (r.get('note'), calls))
    check("pagecontrol 选择无答案 → 日志说明缺少答案",
          '缺少可提交答案' in (r.get('parse_err') or ''), r.get('parse_err'))
    r, calls = gate('<et-item uuid="u"><et-choice>no key</et-choice></et-item>')
    check("et 客观题缺 key → unsupported / 零调用",
          r.get('note') == 'unsupported' and calls == []
          and '缺少可提交答案' in (r.get('parse_err') or ''),
          (r.get('note'), r.get('parse_err'), calls))
    r, calls = gate(pc_choice_missing + pc_rec)
    check("客观题(缺答案)+录音混合 → manual 优先 / 零调用",
          r.get('note') == 'manual' and calls == [], (r.get('note'), calls))

    # 解析失败 / 404 / 不认识页面 / 解析异常
    r, calls = gate(None, fetch_url_error='平台课件资源不存在（HTTP 404）')
    check("课件 404 → unsupported / 零调用",
          r.get('note') == 'unsupported' and calls == []
          and r.get('courseware_missing') is True, (r.get('note'), calls))
    r, calls = gate('<html><body><p>hello</p></body></html>')
    check("不认识页面 → unsupported / 零调用",
          r.get('note') == 'unsupported' and calls == [], (r.get('note'), calls))
    r, calls = gate(None, exc_in_addr=True)
    check("解析异常 → unsupported / 零调用",
          r.get('note') == 'unsupported' and calls == []
          and '解析异常' in (r.get('parse_err') or ''), (r.get('note'), calls))

    # ── D. et 纯阅读不误伤（能过闸门；之后 fake 网络会抛错，说明已进入下一步）──
    # v4.8.3：startsco 的网络异常现在会被收敛为 note=transport_error（不再向上抛），
    # 因此用「是否发出了 startsco 请求 + note 是否为传输错误」判断已通过解析闸门。
    print("\n[D] et 纯阅读保持 no_interaction，不被误杀")
    pure_read = '<et-item uuid="u"><et-preface>read only</et-preface></et-item>'
    _r, _calls = gate(pure_read)
    _passed_gate = (j_ok := any(
        c[0] == "POST" and isinstance(c[2], dict)
        and c[2].get("action") == "startsco160928" for c in _calls
    )) and _r.get("note") == "transport_error"
    _err = (f"note={_r.get('note')!r} parse_err={_r.get('parse_err')!r} "
            f"transport={_r.get('transport_kind')!r} calls={[c[0] for c in _calls]}")
    check("et 纯阅读通过解析闸门（未被标为需人工）",
          _passed_gate, _err)
    _info = G.parse_sco(pure_read)
    _cls = G.classify_submission_elements(_info['elements'])
    check("et 纯阅读无元素、无 manual、无 missing",
          _info['elements'] == [] and not _cls['manual'] and not _cls['missing_answer'],
          (_info, _cls))

    # ── E. 源码级加固 ──
    print("\n[E] 源码级")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src',
                            'welearn_gui.py'), encoding='utf-8').read()
    check("存在提交前闸门函数 classify_submission_elements",
          "def classify_submission_elements" in src)
    check("存在 pagecontrol 归一化/分流函数",
          "def _normalize_pagecontrol_questions" in src)
    _sub_start = src.find("def welearn_curriculum_submit(")
    _gate_pos = src.find('result["note"] = _block_note', _sub_start)
    _req_pos = src.find("req = welearn_sco_requirements(", _sub_start)
    check("submit 闸门在解析后直接 return（早于 welearn_sco_requirements）",
          0 <= _gate_pos < _req_pos, (_gate_pos, _req_pos))
    check("generate_interactions 里再没有 learner_response = ... or ' '",
          "learner_response = q.get('answer') or ' '" not in src)
    check("_guess_wrong_response 不再以空格兜底",
          "return ' '" not in src[src.find("def _guess_wrong_response"):
                                   src.find("def generate_interactions")])
    check("worker 区分 note=manual",
          'r.get("note") in ("unsupported", "manual")' in src)
    check("worker counters 有 manual / manual_list",
          '"manual": 0' in src and 'manual_list' in src)
    check("汇总日志显示需人工题型",
          '含录音/写作等需人工题型' in src)
    check("UI 仍把 unsupported 记录为跳过而非失败",
          '_is_skip = bool(msg.get("unsupported"))' in src)

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  ✗", f)
        return 1
    print("全部通过")
    return 0


if __name__ == '__main__':
    sys.exit(main())
