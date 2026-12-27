# -*- coding: utf-8 -*-
"""v4.7.5 纯写作题官方 AI 批阅链路：离线回归自检（不联网、不写平台）。

覆盖：
  A. 真实课件 HTML 解析 writing 控件（id/agent/question/marking_count/marking_id）；
  B. 官方形状字段：writing1 / long_fill_in / writing_marking / cci.submit / cci.other；
  C. submitessay + getessayresultdetail 轮询语义（1 未完成、2 取整、3 失败、超时不写 0）；
  D. welearn_curriculum_submit 纯写作：解析闸门放行 → AI 批阅 → setscoinfo/savescoinfo
     载荷均为官方 shape，分数取官方 score 而非用户随机 crate；
  E. 失败/超时不落库；写作与录音混合、多写作控件、纯录音仍整节拒绝且零写请求；
  F. repair 修复已完成 0 分节：可用官方批阅任务落库并回读校验；已有效分数跳过。

跑法： python tools/selftest_v475.py
"""
import json
import os
import sys
from html import escape
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src'
sys.path.insert(0, str(SRC))
import welearn_gui as G   # noqa: E402

RAW = HERE.parent / 'docs' / 'recon' / 'record_zero_20261227_001744' / 'raw'
WRI_HTML = RAW / 'sco_m-1-2-27.html'
REC_HTML = RAW / 'sco_m-1-2-37.html'

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ((" | " + str(extra)) if extra else ""))


class Resp:
    def __init__(self, text):
        self.text = text
        self.encoding = 'utf-8'


class CaptureSession:
    def __init__(self, responder=None):
        self.posts = []
        self.responder = responder or (lambda data: '{"ret":0}')

    def post(self, url, data=None, **kw):
        self.posts.append(dict(data or {}))
        return Resp(self.responder(data or {}))

    def get(self, url, **kw):
        self.posts.append({'__GET__': url})
        return Resp('')


def with_patches(patches, fn):
    saved = {}
    try:
        for name, val in patches.items():
            saved[name] = getattr(G, name)
            setattr(G, name, val)
        return fn()
    finally:
        for name, val in saved.items():
            setattr(G, name, val)


def main():
    print("=" * 60)
    print("v4.7.5 selftest: 纯写作题官方 AI 批阅链路")
    have_real = WRI_HTML.exists() and REC_HTML.exists()
    print("真实课件样本:", "已找到" if have_real else "未找到（将用合成样本）")

    wri_html = WRI_HTML.read_text(encoding='utf-8', errors='replace') if WRI_HTML.exists() else (
        '<div data-controltype="writing" data-id="writing1" data-score="10" '
        'data-writingmarkingcount="3" data-writingmarkingid="lastwritingmarking" '
        'data-agent="qwen_cet4" data-question="Suppose you have received an email from '
        'your parents about your university life. Write an email to your parents about '
        'your friends and studies."></div>')
    rec_html = REC_HTML.read_text(encoding='utf-8', errors='replace') if REC_HTML.exists() else (
        '<div data-controltype="record" data-id="speaking_200" data-recordindex="0"></div>')

    # ── A. 解析 ──
    print("\n[A] pagecontrol writing 控件解析")
    ctrls = G.parse_pagecontrol_writing(wri_html)
    check("真实写作页解析出 1 个 writing 控件", len(ctrls) == 1, len(ctrls))
    c = ctrls[0] if ctrls else {}
    check("控件 id=writing1 / agent=qwen_cet4", c.get('id') == 'writing1' and c.get('agent') == 'qwen_cet4', c.get('id'))
    check("marking_count=3 / marking_id=lastwritingmarking",
          c.get('marking_count') == 3 and c.get('marking_id') == 'lastwritingmarking',
          (c.get('marking_count'), c.get('marking_id')))
    check("题干非空且已去 HTML 标签", len(c.get('question') or '') > 100
          and '<' not in (c.get('question') or ''), len(c.get('question') or ''))
    check("录音页不误识别为 writing", G.parse_pagecontrol_writing(rec_html) == [])
    ent = ('<div data-controltype="writing" data-id="writing2" data-agent="quanjing" '
           'data-question="Write about parents&#39; &lt;email&gt; &amp; life."></div>')
    c2 = G.parse_pagecontrol_writing(ent)
    check("HTML 实体已还原", len(c2) == 1
          and c2[0]['question'] == "Write about parents' <email> & life.", c2)
    check("空题干控件被忽略",
          G.parse_pagecontrol_writing('<div data-controltype="writing" data-id="x" data-question="  "></div>') == [])

    essay = G.generate_writing_essay(c.get('question'), c)
    check("实测题型生成原创英文邮件正文", len(essay.split()) >= 180
          and 'Subject:' in essay and 'Dear Mom and Dad' in essay
          and len(set(essay.split())) > 90, len(essay.split()))
    check("不是空格占位", essay.strip() == essay and len(essay.strip()) > 500)
    generic = G.generate_writing_essay('Write a short essay about online learning.', {})
    check("通用写作题干有英文兜底正文", len(generic.split()) >= 80 and generic.strip(), len(generic.split()))

    # ── B. 官方形状字段 ──
    print("\n[B] 官方形状载荷字段")
    fld = G.build_writing_submission_fields(c, essay, '654409', 93, '内容切题，表达清楚', 'm-1-2-27')
    check("分数 93 / passed", fld['score'] == 93 and fld['success_status'] == 'passed')
    inter = fld['interaction']
    check("interaction=writing1/long_fill_in/weighting=1/result=correct",
          inter['id'] == 'writing1' and inter['type'] == 'long_fill_in'
          and inter['weighting'] == '1' and inter['result'] == 'correct')
    check("interaction.learner_response 即作文原文", inter['learner_response'] == essay)
    wm = fld['cci_service_writing_marking']
    check("writing_marking 为 1 项官方对象",
          isinstance(wm, list) and len(wm) == 1
          and wm[0]['question'] == c['question'] and wm[0]['agent'] == 'qwen_cet4'
          and wm[0]['learner_response'] == essay and wm[0]['emp_eid'] == 654409, wm[0].keys() if wm else None)
    sub = json.loads(fld['cci_submit']['info'])
    check("cci.submit.info 为官方 5 值数组",
          isinstance(sub, list) and len(sub) == 1 and sub[0]['id'] == 'm-1-2-27|writing1'
          and sub[0]['values'] == [1, 1, 0, 100, 0] and sub[0]['s'] is True, sub)
    oth = json.loads(fld['cci_other']['info'])
    check("cci.other.info=lastwritingmarking + Score 93",
          oth.get('id') == 'lastwritingmarking' and oth.get('index') == 1
          and 'Score: 93' in oth.get('values', [''])[0], oth.get('id'))
    check("interactionInfo 以 0[]false[]false[] 开头、含转义正文",
          fld['interaction_info'].startswith('0[]false[]false[]%20Subject')
          or fld['interaction_info'].startswith('0[]false[]false[]Subject'))
    check("不足 60 分时 success_status=failed",
          G.build_writing_submission_fields(c, essay, '1', 50, '', 'x')['success_status'] == 'failed')
    check("Math.round 语义", (G._js_round_int(93.33), G._js_round_int(93.5), G._js_round_int(14.0)) == (93, 94, 14))

    # ── C. submitessay / wait ──
    print("\n[C] submitessay + 轮询状态机")

    def respond_submit(data):
        return '{"ret":0,"emp_eid":654409}'
    s = CaptureSession(respond_submit)
    out = G.welearn_writing_submit_essay(s, 4395, 'm-1-2-27', c, essay, index=0)
    d = s.posts[0] if s.posts else {}
    check("submitessay 成功返回 emp_eid", out.get('ok') is True and out.get('emp_eid') == '654409', out)
    check("请求字段 action/agent/eguid/essay 编码",
          d.get('action') == 'submitessay' and d.get('agent') == 'qwen_cet4'
          and d.get('eguid') == '4395_m-1-2-27_0' and d.get('essay') == G._js_escape(essay)
          and d.get('question') == G._js_escape(c['question']), d.keys())
    dbefore = len(s.posts)
    bad = G.welearn_writing_submit_essay(s, 4395, 'm-1-2-27', c, '   ')
    check("空作文拒绝提交且不发请求", bad.get('ok') is False and len(s.posts) == dbefore, bad.get('error'))
    s2 = CaptureSession(lambda data: '{"ret":-1,"msg":"bad"}')
    bad2 = G.welearn_writing_submit_essay(s2, 4395, 'm-1-2-27', c, essay)
    check("平台拒绝 → ok=False 带错误信息", bad2.get('ok') is False and 'bad' in (bad2.get('error') or ''), bad2.get('error'))

    detail_ok = json.dumps({'ret': 1, 'overview': {'score': 93.33, 'description': '内容切题'}},
                           ensure_ascii=False)
    seq = [json.dumps({'status': '1'}), json.dumps({'status': '2', 'detail': quote(detail_ok)})]
    box = {'i': 0}

    def wait_resp(data):
        i = box['i']
        box['i'] += 1
        return seq[min(i, len(seq) - 1)]
    ws = CaptureSession(wait_resp)
    wr = G.welearn_writing_wait_result(ws, '654409', 'qwen_cet4', timeout=3, poll_interval=0.01)
    check("status=1 继续、status=2 成功", wr.get('ok') is True and wr.get('score') == 93
          and abs(float(wr.get('score_float')) - 93.33) < 1e-6, (wr.get('ok'), wr.get('score')))
    check("轮询请求 action/emp_eid/agent 正确",
          len(ws.posts) == 2 and ws.posts[0].get('action') == 'getessayresultdetail'
          and ws.posts[0].get('emp_eid') == '654409' and ws.posts[0].get('agent') == 'qwen_cet4', len(ws.posts))
    check("批阅评语带回", wr.get('remark') == '内容切题', wr.get('remark'))
    ws3 = CaptureSession(lambda data: '{"status":"3"}')
    wr3 = G.welearn_writing_wait_result(ws3, '654409', 'qwen_cet4', timeout=1, poll_interval=0.01)
    check("status=3 是失败终态，不写 0 分",
          wr3.get('ok') is False and 'status=3' in (wr3.get('error') or '') and len(ws3.posts) == 1,
          wr3.get('error'))
    det_sim = json.dumps({'emp_eid': 1, 'similarity': 0.92,
                          'overview': {'score': 95.0, 'description': 'ok'}}, ensure_ascii=False)
    ws_sim = CaptureSession(lambda data: json.dumps({'status': '2', 'detail': quote(det_sim)}))
    wr_sim = G.welearn_writing_wait_result(ws_sim, '1', 'quanjing', timeout=1, poll_interval=0.01)
    check("雷同标记 → 0 分（对齐官方 wm_func）", wr_sim.get('ok') is True and wr_sim.get('score') == 0
          and '雷同' in (wr_sim.get('remark') or ''), wr_sim.get('score'))
    ws_to = CaptureSession(lambda data: '{"status":"1"}')
    wr_to = G.welearn_writing_wait_result(ws_to, '654409', 'qwen_cet4', timeout=0.08, poll_interval=0.02)
    check("超时返回失败", wr_to.get('ok') is False and '超时' in (wr_to.get('error') or ''), wr_to.get('error'))

    # ── D. submit 纯写作端到端 ──
    print("\n[D] welearn_curriculum_submit 纯写作端到端")
    checks = {'submit_args': None, 'wait_args': None, 'calls': []}
    sess = CaptureSession(lambda data: '{"ret":0}')

    def fake_submit(session, cid, scoid, control, essay_text, index=0, referer=None, timeout=45):
        checks['submit_args'] = (cid, scoid, control.get('id'), index, len(essay_text))
        return {'ok': True, 'emp_eid': '654409', 'eguid': '4395_m-1-2-27_0', 'agent': 'qwen_cet4'}

    def fake_wait(session, emp_eid, agent, referer=None, timeout=120, poll_interval=2.0, stop_check=None):
        checks['wait_args'] = (emp_eid, agent, timeout)
        return {'ok': True, 'score': 93, 'score_float': 93.33, 'remark': '内容切题',
                'emp_eid': emp_eid, 'agent': agent, 'status': '2', 'elapsed': 8.0}

    def fake_req(*a, **k):
        return {'ok': True, 'timelitsec': 0, 'use_seconds': 0, 'review': False, 'isscored': True}

    patches = {
        'welearn_get_sco_addr': lambda session, cid, scoid: ('https://example.test/main.html', ''),
        '_fetch_sco_template_detail': lambda session, url: (wri_html, ''),
        'welearn_sco_requirements': fake_req,
        'welearn_time_heartbeat': lambda *a, **k: True,
        'welearn_writing_submit_essay': fake_submit,
        'welearn_writing_wait_result': fake_wait,
        'welearn_verify_learntime': lambda *a, **k: 0,
        'welearn_selfcheck': lambda *a, **k: (True, 'objective · 列表=已完成 · scaled=93'),
        'welearn_end_sco': lambda *a, **k: True,
    }

    def run_submit():
        return G.welearn_curriculum_submit(sess, 4395, 13353306, 798296, 'm-1-2-27',
                                           77, learntime=0, unitidx=1, adaptive=False)
    r = with_patches(patches, run_submit)
    check("纯写作通过解析闸门并自动提交", r.get('note') == '' and r.get('writing_controls') == 1, r.get('note'))
    check("提交给官方 AI 的 index/正文长度正确",
          checks['submit_args'] == (4395, 'm-1-2-27', 'writing1', 0, len(essay)), checks['submit_args'])
    check("等待 AI 批阅 timeout=120、emp_eid/agent 正确",
          checks['wait_args'] == ('654409', 'qwen_cet4', 120), checks['wait_args'])
    check("最终分数取官方 93，不是用户随机 77",
          r.get('cmi_scaled') == '93' and r.get('writing_score') == 93
          and r.get('sco_type') == 'objective' and r.get('elements') == 1,
          (r.get('cmi_scaled'), r.get('writing_score'), r.get('sco_type')))
    check("writing_marking 成功、passed", r.get('way1') is True and r.get('way2') is True
          and r.get('selfcheck') is True,
          (r.get('way1'), r.get('way2'), r.get('selfcheck'), r.get('selfcheck_detail'), r.get('note')))
    posts = {p.get('action'): p for p in sess.posts}
    check("只发 setscoinfo + savescoinfo160928", set(posts) == {'setscoinfo', 'savescoinfo160928'}, list(posts))
    sd = posts.get('setscoinfo', {})
    check("setscoinfo tid=-1/isend=false", sd.get('tid') == '-1' and sd.get('isend') == 'false', sd.get('isend'))
    raw_data = sd.get('data', '')
    body, sep, interinfo = raw_data.partition('[INTERACTIONINFO]')
    check("setscoinfo data 带 [INTERACTIONINFO] 且为官方编码",
          bool(sep) and interinfo.startswith('0[]false[]false[]'), interinfo[:30])
    data_obj = json.loads(body) if body else {}
    cmi = data_obj.get('cmi', {})
    cci = data_obj.get('cci', {})
    check("cmi score scaled/raw=93，completed/progress=1/passed",
          cmi.get('score') == {'scaled': '93', 'raw': '93'}
          and cmi.get('completion_status') == 'completed' and cmi.get('progress_measure') == '1'
          and cmi.get('success_status') == 'passed', cmi.get('score'))
    its = cmi.get('interactions') or []
    check("interactions 只有 1 条真实写作记录（无空白占位）",
          len(its) == 1 and its[0].get('id') == 'writing1' and its[0].get('type') == 'long_fill_in'
          and its[0].get('learner_response') == essay and its[0].get('result') == 'correct', len(its))
    svc = (cci.get('service') or {})
    check("cci.service.writing_marking 落库 emp_eid/正文/agent/question",
          isinstance(svc.get('writing_marking'), list) and len(svc['writing_marking']) == 1
          and svc['writing_marking'][0].get('emp_eid') == 654409
          and svc['writing_marking'][0].get('learner_response') == essay
          and svc['writing_marking'][0].get('agent') == 'qwen_cet4'
          and svc['writing_marking'][0].get('question') == c['question'], svc.get('writing_marking') is not None)
    check("cci.submit / cci.other 为官方对象",
          isinstance(cci.get('submit'), dict) and 'info' in cci['submit']
          and isinstance(cci.get('other'), dict) and 'info' in cci['other'],
          (type(cci.get('submit')).__name__, type(cci.get('other')).__name__))
    sv = posts.get('savescoinfo160928', {})
    check("savescoinfo crate=93 / progress=100 / cstatus=completed",
          sv.get('crate') == '93' and sv.get('progress') == '100' and sv.get('cstatus') == 'completed',
          (sv.get('crate'), sv.get('progress'), sv.get('cstatus')))

    # D2. 失败路径不落库
    sess_fail = CaptureSession(lambda data: '{"ret":0}')
    pf = dict(patches)
    pf['welearn_writing_wait_result'] = lambda *a, **k: {'ok': False, 'error': '等待 AI 批阅超时（120s，最后状态=1）'}
    rf = with_patches(pf, lambda: G.welearn_curriculum_submit(
        sess_fail, 4395, 13353306, 798296, 'm-1-2-27', 77, learntime=0, unitidx=1, adaptive=False))
    check("AI 批阅超时 → note=writing_failed、way1/way2=False",
          rf.get('note') == 'writing_failed' and rf.get('way1') is False and rf.get('way2') is False,
          rf.get('note'))
    check("AI 批阅失败 → 零 setscoinfo/savescoinfo 写请求", sess_fail.posts == [], sess_fail.posts)
    check("失败时保留 emp_eid/错误说明", rf.get('writing_emp_eid') == '654409'
          and '超时' in (rf.get('writing_error') or ''), (rf.get('writing_emp_eid'), rf.get('writing_error')))

    # ── E. 混合/纯录音：整节拒绝且零写请求 ──
    print("\n[E] 不支持组合 → 解析闸门拦截，零 SCO 请求")

    def gate(html):
        calls = []

        class Boom:
            def post(self, url, **kw):
                calls.append(('POST', (kw.get('data') or {}).get('action')))
                raise RuntimeError('unexpected network POST')

            def get(self, url, **kw):
                calls.append(('GET', url))
                raise RuntimeError('unexpected network GET')
        gp = {
            'welearn_get_sco_addr': lambda session, cid, scoid: ('https://example.test/main.html', ''),
            '_fetch_sco_template_detail': lambda session, url: (html, ''),
        }
        rr = with_patches(gp, lambda: G.welearn_curriculum_submit(
            Boom(), 4395, 13353306, 798296, 'm-1-2-27', 88, learntime=60, unitidx=1))
        return rr, calls

    rrec, crec = gate(rec_html)
    check("纯录音页 → note=manual、零请求、日志含「录音」",
          rrec.get('note') == 'manual' and crec == []
          and '录音' in (rrec.get('manual_types') or []), (rrec.get('note'), crec))
    check("纯录音页 → 不生成任何 interaction", rrec.get('way1') is False and rrec.get('elements', 0) == 0)

    extra_rec = '<div data-controltype="record" data-id="speaking_201" data-recordindex="0"></div>'
    rmix, cmix = gate(wri_html + extra_rec)
    check("写作+录音混合 → unsupported / 零请求 / 说明混合",
          rmix.get('note') == 'unsupported' and cmix == [] and '混合' in (rmix.get('parse_err') or ''),
          (rmix.get('note'), rmix.get('parse_err'), cmix))
    extra_wri = ('<div data-controltype="writing" data-id="writing2" data-agent="qwen_cet4" '
                 'data-question="Write another essay."></div>')
    rmulti, cmulti = gate(wri_html + extra_wri)
    check("多写作控件 → unsupported / 零请求",
          rmulti.get('note') == 'unsupported' and cmulti == []
          and '多个写作控件' in (rmulti.get('parse_err') or ''), (rmulti.get('note'), rmulti.get('parse_err'), cmulti))

    # ── F. repair 既有 0 分节 ──
    print("\n[F] welearn_repair_writing_lesson 修复已完成 0 分节")

    class RepairSession(CaptureSession):
        def __init__(self):
            super().__init__()
            self.stored_inner = None

        def post(self, url, data=None, **kw):
            data = dict(data or {})
            self.posts.append(data)
            action = data.get('action')
            if action == 'setscoinfo':
                body, _, _ = str(data.get('data', '')).partition('[INTERACTIONINFO]')
                self.stored_inner = json.loads(body)
                return Resp('{"ret":0,"info":"true","lasttime":"2026/12/27 0:31:14"}')
            if action == 'savescoinfo160928':
                return Resp('{"ret":0,"seconds":0,"isAutoCommit":"false"}')
            return Resp('{"ret":0}')

    before = {
        'cmi': {'completion_status': 'completed', 'interactions': [
            {'id': 'uwriting1_0', 'type': 'essay', 'learner_response': ' ', 'result': 'neutral'}],
            'progress_measure': '1', 'score': {'scaled': '0', 'raw': '0'},
            'session_time': '43', 'total_time': '382', 'success_status': 'unknown'},
        'cci': {'service': {'writing_marking': []}},
    }
    rs = RepairSession()
    reads = {'n': 0}

    def fake_read(session, cid, uid, scoid, referer=None):
        reads['n'] += 1
        if session.stored_inner is not None:
            return session.stored_inner, {}
        return before, {'ret': 0}
    repair_patches = {
        '_read_sco_cmi_full': fake_read,
        'welearn_get_sco_addr': lambda session, cid, scoid: ('https://example.test/main.html', ''),
        '_fetch_sco_template_detail': lambda session, url: (wri_html, ''),
        'welearn_writing_submit_essay': fake_submit,
        'welearn_writing_wait_result': fake_wait,
        'welearn_read_lesson_state': lambda *a, **k: {'crate': '93', 'iscomplete': '已完成',
                                                       'done': True, 'learntime': '00:07:03'},
        'welearn_end_sco': lambda *a, **k: True,
    }
    ro = with_patches(repair_patches, lambda: G.welearn_repair_writing_lesson(
        rs, 4395, 13353306, 798296, 1, 'm-1-2-27', essay=None))
    check("repair 成功、旧分 0 → 新分 93",
          ro.get('ok') is True and ro.get('old_score') == 0 and ro.get('score') == 93
          and ro.get('skipped') is False, {k: ro.get(k) for k in ('ok', 'old_score', 'score', 'error')})
    check("repair 调用官方 submitessay + 等待批阅", checks['wait_args'] == ('654409', 'qwen_cet4', 120))
    check("repair 回读 cmi + 列表校验通过",
          ro.get('verified_cmi') is True and isinstance(ro.get('verified_list'), dict)
          and ro['verified_list'].get('done') is True and ro['verified_list'].get('crate') == '93'
          and ro.get('list_crate') == '93', (ro.get('verified_cmi'), ro.get('verified_list')))
    check("repair 只发 setscoinfo + savescoinfo，不发 startsco/心跳",
          [p.get('action') for p in rs.posts] == ['setscoinfo', 'savescoinfo160928'],
          [p.get('action') for p in rs.posts])
    sm = json.loads(str(rs.posts[0].get('data', '')).partition('[INTERACTIONINFO]')[0]) if rs.posts else {}
    cm = sm.get('cmi', {})
    cs = (sm.get('cci', {}).get('service', {}) or {})
    check("repair 保留原学习时长 session_time=43/total_time=382",
          cm.get('session_time') == '43' and cm.get('total_time') == '382',
          (cm.get('session_time'), cm.get('total_time')))
    check("repair 用真实正文替换旧空格占位",
          len(cm.get('interactions', [])) == 1
          and cm['interactions'][0].get('id') == 'writing1'
          and cm['interactions'][0].get('learner_response') == essay
          and cs.get('writing_marking', [{}])[0].get('emp_eid') == 654409,
          cm.get('interactions', [{}])[0].get('id'))

    # 已有效分数：跳过且零请求
    rs2 = RepairSession()
    already = {
        'cmi': {'score': {'scaled': '93', 'raw': '93'}, 'session_time': '43', 'total_time': '382'},
        'cci': {'service': {'writing_marking': [{'emp_eid': 654409, 'learner_response': essay}]}},
    }
    ro2 = with_patches({'_read_sco_cmi_full': lambda *a, **k: (already, {})},
                       lambda: G.welearn_repair_writing_lesson(rs2, 4395, 13353306, 798296, 1, 'm-1-2-27'))
    check("已有 93 分 → skipped=True 且零请求", ro2.get('ok') is True and ro2.get('skipped') is True
          and ro2.get('score') == 93 and rs2.posts == [], (ro2.get('skipped'), rs2.posts))

    # ── 汇总 ──
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for x in FAIL:
            print("  -", x)
        return 1
    print("全部通过")
    return 0


if __name__ == '__main__':
    sys.exit(main())
