# -*- coding: utf-8 -*-
"""日语课引擎自检（合并进主项目后，不联网）。

覆盖 2026-12-25 实测确认的全部结构：
  1. 填空题答案在 input[data-solution="..."]
  2. **选择题答案在 li[data-solution=""]，值为空串**（踩过的坑）
  3. 题型判定（能做 / 做不了）
  4. isvisible 校验（未开放时平台回 ret:1002）
  5. 地址解析（pagecontrol 格式）
  6. GUI 集成：模式存在、上下文注入、needs_repair 判定

跑法： python tools/selftest_jp.py
"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import jp_engine as J   # noqa: E402

PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  OK   " if cond else "  FAIL ") + name + ((" | " + str(extra)) if extra != "" else ""))


# ── 真实页面片段（取自 cid=2722 实测）──
REAL_FILLING = '''
<div data-controltype="filling" data-score="10" data-showresult="errormiss"
     data-restoremodel="first" data-required="" data-id="u4_8_1" data-iscorrect="na">
  <span data-itemtype="sn"></span>
  <div><input type="text" data-itemtype="input" data-solution="結婚したくない"
       autocapitalize="off" readonly></div>
</div>
<div data-controltype="filling" data-score="10" data-id="u4_8_2">
  <div><input type="text" data-itemtype="input" data-solution="なんて" readonly></div>
</div>
<div data-controltype="filling" data-score="10" data-id="u4_8_3">
  <div><input type="text" data-itemtype="input" data-solution="言い出して" readonly></div>
</div>
'''

# 选择题：答案在 <li data-solution="">（值为空）
REAL_CHOICE = '''
<div data-controltype="choice" data-score="10" data-required="" data-id="u1_9_1">
  <div><span data-itemtype="sn">1.</span>
       <span data-itemtype="stem">冬洋君は何に迷っているか。</span></div>
  <ul data-itemtype="options">
    <li><span><span>A.</span></span><span>ゼミのこと</span></li>
    <li data-solution=""><span><span>B.</span></span><span>就職のこと</span></li>
    <li><span><span>C.</span></span><span>卒業のこと</span></li>
    <li><span><span>D.</span></span><span>授業内容</span></li>
  </ul>
</div>
<div data-controltype="choice" data-score="10" data-id="u1_9_2">
  <ul data-itemtype="options">
    <li><span><span>A.</span></span><span>締め切りが迫っているから</span></li>
    <li><span><span>B.</span></span><span>実際の仕事につながるから</span></li>
    <li><span><span>C.</span></span><span>企業研究をするから</span></li>
    <li data-solution=""><span><span>D.</span></span><span>点数が必要だから</span></li>
  </ul>
</div>
'''

REAL_MIXED = '''
<div data-controltype="record" data-score="10" data-id="u4_9_1"><div class="recorder"></div></div>
<div data-controltype="writing" data-score="20" data-id="u4_9_2"><textarea></textarea></div>
'''

REAL_READONLY = '''
<div data-controltype="group" data-id="__autoid_1">
  <article class="block_white">
    <div class="part_title"><span>课文1</span></div>
    <p>ゼミの選択はどうしようかな…</p>
  </article>
</div>
'''


def main():
    print("=" * 62)
    print("日语课引擎自检（Welearn-Gui 内嵌版）")
    print("=" * 62)

    # ── 1. 填空题 ──
    print("\n[1] 填空题：input[data-solution]")
    qs = J.parse_questions(REAL_FILLING)
    ck("解析出 3 道填空题", len(qs) == 3, len(qs))
    ck("答案 1 正确", qs and qs[0]["answer"] == "結婚したくない",
       qs[0]["answer"] if qs else None)
    ck("答案 2 正确", len(qs) > 1 and qs[1]["answer"] == "なんて")
    ck("答案 3 正确", len(qs) > 2 and qs[2]["answer"] == "言い出して")
    ck("题目 id 正确", qs and qs[0]["id"] == "u4_8_1", qs[0]["id"] if qs else None)
    ck("score 解析", qs and qs[0]["score"] == "10", qs[0]["score"] if qs else None)

    # ── 2. 选择题（关键坑）──
    print("\n[2] 选择题：li[data-solution=''] 值为空")
    qc = J.parse_questions(REAL_CHOICE)
    ck("解析出 2 道选择题", len(qc) == 2, len(qc))
    ck("第1题正确项 B", len(qc) > 0 and qc[0]["correct_label"] == "B",
       qc[0]["correct_label"] if qc else None)
    ck("第1题答案文本", len(qc) > 0 and qc[0]["answer"] == "就職のこと",
       qc[0]["answer"] if qc else None)
    ck("第2题正确项 D", len(qc) > 1 and qc[1]["correct_label"] == "D",
       qc[1]["correct_label"] if len(qc) > 1 else None)
    ck("第2题答案文本", len(qc) > 1 and qc[1]["answer"] == "点数が必要だから",
       qc[1]["answer"] if len(qc) > 1 else None)
    ck("选项数量 4", len(qc) > 0 and len(qc[0]["options"]) == 4,
       len(qc[0]["options"]) if qc else 0)
    ck("空值的 data-solution 也算有答案",
       len(qc) > 0 and qc[0]["answer"] not in (None, ""),
       qc[0]["answer"] if qc else None)

    # ── 3. 题型判定 ──
    print("\n[3] 题型判定")
    ck("filling 可做", "filling" in J.DOABLE)
    ck("choice 可做", "choice" in J.DOABLE)
    ck("record 不可做", "record" in J.UNDOABLE)
    ck("writing 不可做", "writing" in J.UNDOABLE)
    ck("mmd 不可做", "mmd" in J.UNDOABLE)
    ok, why = J.classify(qs)
    ck("全填空 → can_do", ok is True, why)
    ok2, why2 = J.classify(qc)
    ck("全选择 → can_do", ok2 is True, why2)
    qm = J.parse_questions(REAL_MIXED)
    ok3, why3 = J.classify(qm)
    ck("录音+写作 → 拒绝", ok3 is False, why3)
    ck("拒绝原因点明题型", "record" in str(why3) or "写作" in str(why3), why3)

    # ── 4. 纯阅读 ──
    print("\n[4] 纯阅读页")
    qr = J.parse_questions(REAL_READONLY)
    ok4, why4 = J.classify(qr)
    ck("纯阅读无题目", len(qr) == 0, len(qr))
    ck("纯阅读 → 拒绝", ok4 is False, why4)

    # ── 5. isvisible ──
    print("\n[5] isvisible 校验（ret:1002 的根因）")
    okv, whyv = J.check_visible({"isvisible": "false"})
    ck("false → 拒绝", okv is False, whyv)
    ck("原因点明未开放", "未开放" in whyv, whyv)
    ck("true → 允许", J.check_visible({"isvisible": "true"})[0] is True)
    ck("缺字段默认允许", J.check_visible({})[0] is True)
    ck("大小写不敏感", J.check_visible({"isvisible": "False"})[0] is False)

    # ── 6. needs_repair ──
    print("\n[6] needs_repair（crate=0 判定）")
    ck("已完成+crate=0 → 需修",
       J.needs_repair({"iscomplete": "已完成", "crate": "0"}) is True)
    ck("已完成+crate=0.0 → 需修",
       J.needs_repair({"iscomplete": "已完成", "crate": "0.0"}) is True)
    ck("已完成+crate=100 → 不需修",
       J.needs_repair({"iscomplete": "已完成", "crate": "100"}) is False)
    ck("已完成+crate=空 → 不需修",
       J.needs_repair({"iscomplete": "已完成", "crate": ""}) is False)
    ck("未完成 → 不需修",
       J.needs_repair({"iscomplete": "未完成", "crate": "0"}) is False)

    # ── 7. interactions 构造 ──
    print("\n[7] SCORM interactions 构造")
    inter, info = J.build_interactions(qs, crate=100)
    ck("interactions 条数 = 题数", len(inter) == 3, len(inter))
    ck("interaction id 用题目 id",
       inter and inter[0]["id"] == "u4_8_1", inter[0]["id"] if inter else None)
    ck("填空题 type=fill-in", inter and inter[0]["type"] == "fill-in")
    ck("result=correct", inter and inter[0]["result"] == "correct")
    ck("[INTERACTIONINFO] 非空", bool(info), info[:40])
    ck("INTERACTIONINFO 用 $$ 分隔", info.count("$$") == len(inter) - 1,
       info.count("$$"))

    inter_c, _ = J.build_interactions(qc, crate=100)
    ck("选择题 type=choice", inter_c and inter_c[0]["type"] == "choice",
       inter_c[0]["type"] if inter_c else None)

    # ── 8. GUI 集成 ──
    print("\n[8] GUI 集成")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src",
                            "welearn_gui.py"), encoding="utf-8").read()
    ck("GUI 里有 japanese 模式单选", 'value="japanese"' in src)
    ck("GUI 有 thread_jp_execute", "def thread_jp_execute" in src)
    ck("GUI 有 _jp_worker", "def _jp_worker" in src)
    ck("启动分发有 japanese 分支", 'if mode == "japanese":' in src)
    ck("正确率面板对 japanese 也显示", '"curriculum", "lessononly", "japanese"' in src)
    ck("有 jp_learn_sec 配置", "self.jp_learn_sec" in src)
    ck("注入上下文 set_context", "JP.set_context" in src)

    # ── 9. 合并未破坏主流程 ──
    print("\n[9] 合并未破坏主流程")
    import ast as _ast
    try:
        _ast.parse(src)
        ck("主文件语法正确", True)
    except SyntaxError as e:
        ck("主文件语法正确", False, f"line {e.lineno}")
    for fn in ("thread_curriculum_execute", "thread_time_execute",
               "_curriculum_worker", "_time_worker"):
        ck(f"{fn} 仍存在", f"def {fn}" in src)
    ck("thread_time_execute 未重复", src.count("def thread_time_execute") == 1,
       src.count("def thread_time_execute"))
    ck("thread_jp_execute 未重复", src.count("def thread_jp_execute") == 1,
       src.count("def thread_jp_execute"))

    # worker 里确实用了引擎的关键函数
    import re as _re
    m = _re.search(r"def _jp_worker.*?(?=\ndef )", src, _re.S)
    body = m.group(0) if m else ""
    for k in ("check_visible", "submit_one", "read_state", "needs_repair"):
        ck(f"_jp_worker 用到 {k}", k in body)

    print("\n" + "=" * 62)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    print("=" * 62)
    if FAIL:
        for f in FAIL:
            print("  ✗", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
