# -*- coding: utf-8 -*-
"""v4.7.5 Phase3：旧版空格占位 0 分清理 helper 的离线自检（不联外网）。

覆盖：dry-run 零写入、占位清理成功、非 0 分跳过、真实作答拒绝、失败自动回滚。
"""
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / 'src'
sys.path.insert(0, str(SRC))
import welearn_gui as G  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK   ' if cond else '  FAIL ') + name + ((' | ' + str(extra)) if extra else ''))


class Resp:
    def __init__(self, text):
        self.text = text
        self.encoding = 'utf-8'


BASE_CMI = {
    'cmi': {
        'completion_status': 'completed', 'progress_measure': '1',
        'score': {'scaled': '0', 'raw': '0', 'min': '0', 'max': '100'},
        'success_status': 'unknown', 'session_time': '0', 'total_time': '368',
        'mode': 'normal',
        'interactions': [{'id': 'uspeaking_200_0', 'type': 'performance',
                          'student_response': ' ', 'learner_response': ' ',
                          'result': 'neutral', 'weighting': '1'}],
    },
    'cci': {'submit': [], 'other': []},
}
BASE_LIST = {'done': True, 'iscomplete': '已完成', 'learntime': '00:08:04',
             'completetime': '2026-12-26 21:30:00', 'crate': '0', 'learncount': '1'}


class StateSession:
    def __init__(self, fail_cleanup=False, fail_first_save=False, revert_on_rollback=True):
        self.inner = copy.deepcopy(BASE_CMI)
        self.lst = copy.deepcopy(BASE_LIST)
        self.orig = copy.deepcopy(BASE_CMI)
        self.posts = []
        self.fail_cleanup = fail_cleanup
        self.fail_first_save = fail_first_save
        self.save_count = 0
        self.revert_on_rollback = revert_on_rollback
        self.ended = False

    def post(self, url, data=None, **kw):
        data = dict(data or {})
        self.posts.append(data)
        action = data.get('action')
        if action == 'setscoinfo':
            inner = json.loads(data['data'])
            cmi = inner.get('cmi') or {}
            is_orig = cmi.get('interactions') and cmi['interactions'][0].get('learner_response') == ' '
            if not is_orig:
                self.inner = inner
            elif self.revert_on_rollback:
                self.inner = inner
                self.lst['crate'] = '0'
            return Resp('{"ret":0,"isAutoCommit":"false"}')
        if action == 'savescoinfo160928':
            self.save_count += 1
            if self.fail_first_save and self.save_count == 1:
                return Resp('{"ret":1,"msg":"save rejected"}')
            if data.get('crate') == '':
                if not self.fail_cleanup and self.inner['cmi']['interactions'] == []:
                    self.lst['crate'] = '无'
            elif data.get('crate') == '0':
                if self.revert_on_rollback and self.inner['cmi']['interactions']:
                    self.lst['crate'] = '0'
            return Resp('{"ret":0,"isAutoCommit":"false"}')
        return Resp('{"ret":0}')


def patch_and_run(session, dry_run=False):
    saved = {}
    patches = {
        '_read_sco_cmi_full': lambda s, cid, uid, sco, ref: (copy.deepcopy(session.inner), ''),
        'welearn_read_lesson_state': lambda s, cid, uid, classid, unitidx, sco: copy.deepcopy(session.lst),
        '_rand_delay': lambda a=0.3, b=0.5: 0,
        'welearn_end_sco': lambda s, uid: setattr(session, 'ended', True),
        '_build_headers': lambda ref: {'Referer': ref, 'User-Agent': 'selftest'},
    }
    import welearn_gui as mod
    orig_sleep = mod.time.sleep
    mod.time.sleep = lambda x: None
    try:
        for k, v in patches.items():
            saved[k] = getattr(mod, k)
            setattr(mod, k, v)
        return mod.welearn_cleanup_placeholder_lesson(
            session, '4395', '13353306', '798296', 1, 'm-1-2-37', dry_run=dry_run)
    finally:
        mod.time.sleep = orig_sleep
        for k, v in saved.items():
            setattr(mod, k, v)


def main():
    print('=' * 60)
    print('v4.7.5 Phase3 cleanup helper selftest')

    s = StateSession()
    out = patch_and_run(s, dry_run=True)
    check('dry-run 返回 ok=True/dry_run=True', out.get('ok') is True and out.get('dry_run') is True, out.get('error'))
    check('dry-run 批准载荷 interactions=[] score 空', len(out['planned_data']['cmi']['interactions']) == 0
          and out['planned_data']['cmi']['score'] == {'scaled': '', 'raw': ''})
    check('dry-run 不发任何写请求', len(s.posts) == 0, len(s.posts))
    check('dry-run planned_crate 为空字符串', out.get('planned_crate') == '', out.get('planned_crate'))

    s = StateSession()
    out = patch_and_run(s)
    check('占位清理成功 ok=True/error 空', out.get('ok') is True and not out.get('error'), out.get('error'))
    check('回读 verified_cmi/verified_list 都为 True', out.get('verified_cmi') is True and out.get('verified_list') is True)
    check('列表 crate 0→无、learntime 不变', s.lst.get('crate') == '无' and s.lst.get('learntime') == '00:08:04', s.lst)
    check('CMI interactions 为空、score 空、时长保留', s.inner['cmi']['interactions'] == []
          and s.inner['cmi']['score'] == {'scaled': '', 'raw': ''}
          and s.inner['cmi']['total_time'] == '368', s.inner['cmi'])
    check('只发 setscoinfo + savescoinfo 两包', len(s.posts) == 2
          and [p['action'] for p in s.posts] == ['setscoinfo', 'savescoinfo160928'], [p['action'] for p in s.posts])

    s = StateSession()
    s.lst['crate'] = '93'
    s.inner['cmi']['score'] = {'scaled': '93', 'raw': '93', 'min': '0', 'max': '100'}
    out = patch_and_run(s)
    check('非 0 分已有效 → skipped 且零写入', out.get('ok') is True and out.get('skipped') is True and len(s.posts) == 0,
          (out.get('error'), len(s.posts)))

    s = StateSession()
    s.inner['cmi']['interactions'][0]['learner_response'] = 'real answer'
    out = patch_and_run(s)
    check('真实作答内容 → 拒绝清理且零写入', out.get('ok') is False and '真实作答' in out.get('error', '') and len(s.posts) == 0,
          out.get('error'))

    s = StateSession()
    s.inner['cmi']['interactions'] = []
    out = patch_and_run(s)
    check('空 interactions 仍 0 分 → 拒绝非占位清理且零写入', out.get('ok') is False and len(s.posts) == 0, out.get('error'))

    s = StateSession(fail_first_save=True)
    out = patch_and_run(s)
    check('setscoinfo 成功但 savescoinfo 失败 → 触发回滚', out.get('ok') is False and out.get('rolled_back') is True,
          (out.get('error'), out.get('rolled_back')))
    check('部分写入失败回滚后状态/时长恢复', s.lst.get('crate') == '0' and s.lst.get('learntime') == '00:08:04'
          and len(s.inner['cmi']['interactions']) == 1 and len(s.posts) == 4
          and len(out.get('rollback_cmi', {}).get('cmi', {}).get('interactions', [])) == 1, s.lst)

    s = StateSession(fail_cleanup=True)
    out = patch_and_run(s)
    check('回读仍 crate=0 → ok=False 并触发回滚', out.get('ok') is False and out.get('rolled_back') is True, out.get('error'))
    check('回滚后列表 crate=0、learntime 不变', s.lst.get('crate') == '0' and s.lst.get('learntime') == '00:08:04', s.lst)
    check('回滚后 interactions 数量恢复为 1', len(s.inner['cmi']['interactions']) == 1, len(s.inner['cmi']['interactions']))
    check('回滚共 4 包（2 清理 + 2 回滚）', len(s.posts) == 4, [p['action'] for p in s.posts])

    print('-' * 60)
    print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
    if FAIL:
        print('FAILED:', FAIL)
    return 0 if not FAIL else 1


if __name__ == '__main__':
    raise SystemExit(main())
