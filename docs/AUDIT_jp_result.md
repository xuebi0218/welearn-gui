# 日语课引擎审计报告

> 审计对象：Welearn-Gui v4.7.0「日语课引擎并入 GUI」
> 审计范围：`src/jp_engine.py`（442 行）、`src/welearn_gui.py` 的 `japanese` 相关分支、`tools/selftest_jp.py`（59 项）
> 审计方式：**只读**。所有结论均由实际运行验证（注入 stub Session/headers 跑真实代码路径），不采信注释。
> 审计时间：2026-12-25 13:07–13:40
> 版本基线：commit `7b12ad5`（v4.7.0）。**审计期间工作区被并发改动**（见「我不确定的部分」§0），本报告全部行号与行为以 **13:39 时的工作区内容**为准（`jp_engine.py` 442 行，`welearn_gui.py` 5360 行，md5 `89f7b475…` / `ebfc373b…`）。

---

## 结论摘要

**代码能跑，但「按注释理解它」会得出错误结论。** 59 项自检全绿，但自检里 16 项是读源码字符串、9 项是读常量集合，真正的执行路径（`submit_one` / `heartbeat` / `read_state` 失败分支 / `stop_check` 中断）一项都没跑过。

| 维度 | 判定 |
|---|---|
| A 代码正确性 | 🟡 有 2 处会静默交错误数据的路径；计时循环本身不死循环 |
| B 与主流程一致性 | 🔴 **日语模式绕过 5 道主流程门禁**（额度、isPausing/滑块、end_sco、冷却、长休息），且绕过了默认勾选逻辑，导致「修 0 分」这个主功能默认不生效 |
| C 自检有效性 | 🔴 59 项里 **16 项是 `in src` 字符串包含**，无一项执行网络/失败分支；声称的 59 项实测为 55 次 `ck()` |
| D 潜在缺陷 | 4 个被点名风险 → **2 个是真 BUG（#2 不成立，#4 有实测依据但做法错）**，详见下 |

**严重问题 6 个，中等问题 9 个，轻微问题 7 个。**

被点名 4 个风险的逐一裁定：

| # | 风险描述 | 裁定 |
|---|---|---|
| 1 | `headers=_build_headers` 函数对象 vs `_ctx["headers"](ref, ajax=True)` 签名对不上 | ✅ **能对上**，不是 BUG。`_build_headers(referer=None, extra=None, ajax=False)` → `_ctx["headers"](ref, ajax=True)` 走关键字，正确。已实测 |
| 2 | `_last_json` 是哪来的？和 `jp_engine._last_json` 是同一个吗？ | ✅ **不是同一个，但行为完全一致**。`welearn_gui.py:700` 与 `jp_engine.py:88` 是两份独立实现，实测 6 组输入输出全等。属重复代码，不是 BUG |
| 3 | `read_state` 里 `_ctx["course_info_url"]` 拼接对吗？ | ✅ **拼对了**，且与主流程 `welearn_get_lessons`（`welearn_gui.py:642`）逐字一致。已实测 Referer = `https://welearn.sflep.com/student/course_info.aspx?cid=2722` |
| 4 | 日语课 `interactions` 用 `q["id"]`（`u4_8_1`）而英语课用 `u{uuid}_{n}`，对吗？ | ⚠️ **有实测依据但形状可疑**——`u4_8_1` 恰好长得像 `u{uuid}_{n}` 的退化形式，无法证伪；但 `q["id"]` 缺失时会退化成 `q0`/`q1`，那是明确伪造痕迹。见 S4 |

---

## 严重问题（会出错/已出错）

### S1 · 「修 0 分记录」这个主功能，默认路径根本走不到

**位置**：`src/welearn_gui.py:2554-2568`（worker 选题）+ `src/welearn_gui.py:5115-5117`（units_loaded 时剔除已完成）

**现在会怎样**：

`_jp_worker` 的选题逻辑是：

```python
sel = getattr(app, "_selected_scids", None)
for l in lessons:
    if sel is not None:
        if sid not in sel: continue      # ← 只按勾选
    else:
        if not is_zero: continue         # ← 只挑 crate=0
```

而 `_on_start_task` 在 `welearn_gui.py:4727-4732` 已经强拦：

```python
if self._selected_scids is None:
    self._log("[!] 小节列表还在读取…"); return
if not self._selected_scids:
    self._log("[!] 还没勾选任何小节…"); return
```

→ **`sel is None` 永远不成立，`else: if not is_zero: continue` 是死代码。**

同时默认勾选来自 `_default_selection`（`welearn_gui.py:2006-2008`）：

```python
return {it["scoid"] for it in (lessons or []) if it.get("visible") and not it.get("done")}
```

**只勾「未完成」**，crate=0 的节都是「已完成」，所以默认勾选里一个都没有。

更糟的是 **`units_loaded`（`welearn_gui.py:5115-5117`）与 `lessons_refreshed`（`welearn_gui.py:5138-5140`）两处**，在用户自定义过勾选后，会**主动把已完成的节从勾选里剔掉**：

```python
if sel is not None and self.task_mode_var.get() != "timeonly":
    done_ids = {it["scoid"] for it in lessons if it.get("done")}
    self._selected_scids = {s for s in sel if s not in done_ids}
```

实测推演（3 节样本：A=已完成/crate=0，B=未完成，C=已完成/crate=100）：

```
首次加载默认勾选: {'B'}
点「修复」后 pending: {'A'} → _confirm 写入 _selected_scids
刷新后保留: set()          ← done 节被剔除
```

**应该怎样**：日语模式应在 `welearn_gui.py:5138` 的剔除条件里把 `japanese` 排除（像 `timeonly` 那样），或 `_jp_worker` 改成「勾选 ∪ crate=0」：

```python
if sel is not None:
    if sid not in sel and not is_zero:   # 勾了按勾选；此外 crate=0 一律补进来
        continue
```

否则用户点「日语课 · 自动识别并修复 0 分记录」这个按钮（`welearn_gui.py:3503-3505` 的标签原文），**默认什么都不修**。

---

### S2 · 日语模式绕过 5 道主流程门禁，其中 2 道是防封号的关键

**位置**：`src/welearn_gui.py:2504-2671`（整个 `_jp_worker`）对比 `welearn_gui.py:2229 / 2283 / 2395 / 2583 / 1270`

实测 `_jp_worker` 函数体内是否出现这些关键调用：

| 门禁 | 英语课位置 | `_jp_worker` 是否调用 |
|---|---|---|
| `welearn_check_gates`（`isPausing` 平台锁定 + `checkNoCaptcha` 滑块） | `welearn_gui.py:2229` | ❌ 无 |
| `_quota_add`（单日额度记账） | `welearn_gui.py:2307` | ❌ 无 |
| `welearn_end_sco`（清「待人工验证」标记） | `welearn_gui.py:1294` | ❌ 无 |
| `cooldown_every`（每 N 节休息 2~5 分钟） | `welearn_gui.py:2419-2423` | ❌ 无 |
| `big_break_every`（每 12 节长休 20~40 分钟） | `welearn_gui.py:2212` / `:3854` | ❌ 无 |

而且 `_on_start_task` 的额度预检条件（`welearn_gui.py:4738`）是：

```python
if mode in ("curriculum", "lessononly"):   # ← 不含 "japanese"
```

**现在会怎样**：日语课节数多（cid=2722 有 198 节），跑起来是**零冷却、零额度上限、不记账、不查平台锁定**的纯串行循环。平台判 `isPausing` 锁定时我们完全不知道，会一路继续提交——这比英语课路径更容易触发风控。

**应该怎样**：`_jp_worker` 每节开头加 `welearn_check_gates`，节尾加 `_quota_add`，`for` 循环里按 `cooldown_every` 插入 `_sleep_interruptible`。这些函数在主文件里都是现成的。

---

### S3 · 结果卡永远显示「0 节 · 成功 0 · 失败 0」

**位置**：`src/welearn_gui.py:4899-4903`（归零）→ `_jp_worker` 不写 → `src/welearn_gui.py:5282-5310`（读数）

`_on_start_task` 开跑前把 5 个计数器归零：

```python
4899: self._earned_sec = 0
4900: self._done_count = 0
4901: self._ok_count = 0
4902: self._fail_count = 0
4903: self._fail_list = []
```

这 5 个变量**只由 `lane_done` 消息写入**（`welearn_gui.py:5151-5162`）。而实测 `_jp_worker` 发出的消息类型是：

```
['curriculum_complete', 'lesson_progress', 'log', 'log_error', 'log_success', 'log_warning', 'progress']
```

**没有 `lane_done`。**

→ `_show_result_card` 读出 `done_n=0, ok_n=0, fail_n=0`，走到 `welearn_gui.py:5308` 的 `else` 分支，显示 **「本次没有产生提交」**——即使刚刚成功修了 12 节。

→ 附带后果：`_lane_state` 里 `done` 永远是 `False`（`welearn_gui.py:5172` 才写 `st["done"]=True`），所以进度行的绿勾/✗ 判定（`_render_lanes`，`welearn_gui.py:3133-3152`）在日语模式下**一次都不会生效**，只会停在「等下次心跳」。

**应该怎样**：`_jp_worker` 每节结束发一条 `lane_done`（字段照 `welearn_gui.py:2278-2290` 抄），或至少直接写 `app._done_count += 1` 等计数器。前者更好——能顺带复用 v4.6.2 的「平台未确认」三态显示。

---

### S4 · `q["id"]` 缺失时退化成 `q0` / `q1`，这是最直接的伪造痕迹

**位置**：`src/jp_engine.py:137`

```python
qid = _attr(attrs, "data-id") or f"q{idx}"
```

**现在会怎样**：实测两种情况都退化成占位 id：

```
无 data-id              → [('q0', 'filling', 'お')]
属性含 > 且无 data-id    → [('q0', 'filling', 'あ')]
```

主文件对这件事的态度正好相反（`welearn_gui.py:1823-1835` `_interaction_id` 的 docstring）：

> 「绝不使用 `interaction_0` 这类课程包里不存在的名字——那是最直接的伪造痕迹。」

而在 `welearn_gui.py:1834-1835`，缺 uuid 时它会退到 `u{15位数字}_{idx}` 的形状合法 id。`jp_engine` 却直接吐 `q0`。

**关于你问的「日语课用 `u4_8_1` 对不对」**：`u4_8_1` = `u` + `4_8` + `_` + `1`，形状上恰好等价于英语课的 `u{uuid}_{n}`（uuid=`4_8`）。selftest 的 `REAL_FILLING`（`tools/selftest_jp.py:33`）写着 `data-id="u4_8_1"`，注释标「取自 cid=2722 实测」。所以**这个形状可信**——它是课包自己给的 id，不是我们编的。

问题只在**兜底路径**：一旦某节课件没写 `data-id`，`q0` 就会被当成 interaction id 交上去。

**应该怎样**：兜底改成与主文件同形状，或直接让该题不可做：

```python
qid = _attr(attrs, "data-id")
if not qid:
    continue          # 没有课包给的 id 就不提交，宁缺毋滥
```

---

### S5 · `read_state` 失败被当成成功，`crate` 判据太窄

**位置**：`src/welearn_gui.py:2651-2660`

```python
st = JP.read_state(app.session, cid, uid, classid, unit, sid) or {}
after = str(st.get("crate"))
...
if after not in ("0", "0.0"):
    ok_n += 1
else:
    fail_n += 1
```

`JP.read_state` 在**任何异常**下返回 `None`（`jp_engine.py:430-432` 的 `except Exception: pass`），包括 JSON 解析失败、网络失败、平台返回错误页。实测：

```
read_state 返回: None
worker 里 after = 'None' → after not in ('0','0.0') = True → 计为成功 ok_n+=1  ← 假通过
```

即：**回读彻底失败时，日语课报「✓ 成功」。**

判据本身也窄。实测 `crate` 各种取值的判定：

```
crate='0'      → 判成功=False
crate='0.0'    → 判成功=False
crate='0.00'   → 判成功=True   ← 漏
crate=''       → 判成功=True   ← 漏（平台对空值节返回空串）
crate=None     → 判成功=True   ← 漏（read_state 失败）
crate='0.0000' → 判成功=True   ← 漏
```

对比主流程 `_needs_repair`（`welearn_gui.py:2011`）也只认 `("0","0.0")`，所以这是**同一个缺陷被复制了第二份**。

**应该怎样**：

```python
if st:                                     # 回读成功才判
    try:
        ok_n += 1 if float(after or 0) > 0 else 0
    except ValueError:
        ok_n += 1                          # 非数值（空/None）按"无正确率"处理
else:
    app.message_queue.put({"type":"log_warning","text":"  回读失败，无法确认"})
```

---

### S6 · 计时恒为 40 秒、无抖动，且界面显示的时长与执行时长不符

**位置**：`src/welearn_gui.py:2584`（取值）+ `src/jp_engine.py:302-304`（用值）+ `src/welearn_gui.py:4934-4937`（显示）

`jp_learn_sec` 全项目只有一处赋值（`welearn_gui.py:3028`：`self.jp_learn_sec = 40`），**界面上没有任何输入框能改它**——这正是你问的「单独定义 `jp_learn_sec` 但界面没有对应输入框」。实测三处取值：

```
curriculum_rate=100        → 日语实际 crate=100
curriculum_rate=[80, 92]   → 日语实际 crate=100   ← 随机区间被丢弃
```

`submit_one` 里（`jp_engine.py:302-304`）：

```python
remain = max(0, timelitsec - use_seconds) if timelitsec else learn_sec
target = min(learn_sec, remain) if remain else learn_sec
```

→ 无论平台 `timelitsec` 是 1800 还是 60，`target` 恒等于 `min(40, remain)`；`learn_sec` 是常量 40，**没有 `random`**。而英语课是 `dur = random.randint(duration[0], duration[1])`（`welearn_gui.py:2236`）。

实测耗时：

```
learn_sec=40, use_seconds=0, timelitsec=0    → 41.08s
learn_sec=40, use_seconds=0, timelitsec=5    →  6.09s
learn_sec=40, use_seconds=1800, timelitsec=1800 → 41.08s
learn_sec=0                                  →  0.66s
```

**每节一秒不差 40 秒**——这本身是比「随机 3~7 分钟」更强的机器特征。

而且界面在 `welearn_gui.py:4934-4937` 打印：

```python
dur = self.time_duration                       # 默认 [600, 900]
self._log(f"📘 日语课 | 每题在线 {dur_str} | ...")
```

**日志承诺「每题在线 600~900s」，实际每节 40s。** 用户按日志理解会以为跑得慢，实际快 15 倍。

另外你问的 `int(getattr(app,"curriculum_rate",100) if not isinstance(...) else 100)`：**用户设了随机区间 `[80,92]` 时，日语模式静默变成 100%**（实测确认）。而 `welearn_gui.py:3927` 明确把 `japanese` 列进「显示正确率面板」的名单（`if mode in ("curriculum","lessononly","japanese")`），面板显示了但值被丢弃。

**应该怎样**：`learn_sec` 改成随机区间（复用 `time_duration`），`crate` 支持列表：

```python
crate = random.randint(*app.curriculum_rate) if isinstance(app.curriculum_rate, list) else int(app.curriculum_rate)
dur   = random.randint(*app.time_duration) if isinstance(app.time_duration, list) else int(app.time_duration)
```

界面日志改用真正生效的值。

---

## 中等问题（影响可维护性/用户体验）

### M1 · `progress_cb` 首次心跳不回调，进度条开头 12~18 秒不动

**位置**：`src/jp_engine.py:306-322`

```python
nxt = 12 + random.random() * 6      # 首次心跳在 12~18s 后
while elapsed < target:
    ...
    if elapsed >= nxt:
        heartbeat(...)
        nxt = elapsed + 12 + random.random() * 6
        if progress_cb: progress_cb(...)    # ← 只在心跳后才回调
```

英语课在 `welearn_gui.py:983-992` 是**循环开始前先发一次心跳 + 一次 `progress_cb`**（注释写明「v4.6：开头先发一次心跳…不再有开头空窗」）。日语课把这条修过的经验丢掉了。

`_jp_worker` 在 `welearn_gui.py:2595-2597` 发了一次 `elapsed=0` 的 `lesson_progress`，所以进度条至少会建出来，但 40 秒的目标下前 12~18 秒一直是 0%。

---

### M2 · `heartbeat` 的返回值三处全丢弃，`ret:1`（计时被复位）照旧上报

**位置**：`src/jp_engine.py:315 / 323`，`heartbeat()` 定义在 `:221-239`

`heartbeat` 返回 `{"ok": bool, "seconds": int}`，实测 `ret:1` 时 `ok=False`。但 `submit_one` 里：

```python
315: heartbeat(session, cid, uid, scoid, str(int(elapsed)), ...)          # 返回值丢弃
323: heartbeat(session, ..., endcaltime="true")                          # 返回值丢弃
```

实测（`keepsco...` 恒回 `{"ret":1}`）：

```
心跳次数=1  ok=True  仍有 setscoinfo 提交=True
→ 服务端说"这段计时作废"，我们照旧上报 session_time/total_time
```

主流程 `welearn_time_heartbeat`（`welearn_gui.py:1403-1417`）明确处理了这件事：

> 「`ret==1`（计时被复位）也算失败——它不是"正常响应"，而是本段计时被服务端丢掉，继续按原目标等下去会白等」

---

### M3 · `stop_check` 中断时不落库，与主流程行为相反

**位置**：`src/jp_engine.py:307-309`

```python
while elapsed < target:
    if stop_check and stop_check():
        res["reason"] = "用户停止"
        return res           # ← 直接返回，不 heartbeat、不 setscoinfo
```

实测：`stop_check=lambda: True` → 耗时 0.00s，`ok=False`，`setscoinfo` 次数 **0**。

主流程相反（`welearn_gui.py:1034-1043`）：

```python
if stop_check and stop_check():
    result["stopped"] = True
# 结束时补一次心跳，把最后一段时长落库（停止时也要落库，已学的时间不能白等）
```

**现在会怎样**：用户在日语课跑到第 30 秒时点停止，那 30 秒白等——平台侧一秒都不会记。而英语课同样操作是记账的。

---

### M4 · `learn_sec=0` 时 `startsco → setscoinfo` 墙钟仅 0.65 秒，没有主流程的 40 秒保底

**位置**：`src/jp_engine.py:302-307`

实测 `learn_sec=0`：

```
耗时 0.90s, 心跳 1 次, ok=True
startsco→setscoinfo 的墙钟 ≈ 0.65 秒（全部是两次 post 的网络时间）
```

主流程对此有明确防护（`welearn_gui.py:962-965`）：

```python
MIN_DWELL_WHEN_CAPPED = 40
if _capped_out and target < MIN_DWELL_WHEN_CAPPED:
    target = MIN_DWELL_WHEN_CAPPED
```
注释原文：「否则 startsco→setscoinfo 之间墙钟≈0，会被判「学习数据不正确」」。

`jp_learn_sec` 当前是 40 所以默认不会触发，但 `learn_sec` 是 `int(... or 40)`，**若用户配置里写入 `jp_learn_sec: 0` 则 `or 40` 生效变回 40**——这条还好。但负值不设防：实测 `learn_sec=-30` → 耗时 0.65s 直接提交。建议 `target = max(40, target)`。

---

### M5 · `_jp_worker` 拉小节时单元数上限硬编码 `or 20`

**位置**：`src/welearn_gui.py:2537`

```python
for u in range(len(units) or 20):
```

`units` 为空（读单元失败）时盲目按 20 个单元扫。实测 cid=2722 是 198 节 / 多单元，若 `units` 读失败就只扫前 20 个单元，**静默漏节**且不报任何错（`welearn_gui.py:2536` 只 `log_error` 一行就继续）。主流程 `fetch_course_lessons`（`welearn_gui.py:788-817`）会收集 `failed_units` 并上报——日语路径丢了这个信息。

---

### M6 · 解析器的块边界靠「下一个可做/不可做题块」，会跨块吞答案

**位置**：`src/jp_engine.py:127-134`

```python
starts = []   # 只收集 DOABLE + UNDOABLE 的 div
...
end = starts[idx + 1][0] if idx + 1 < len(starts) else len(html)
block = html[e:end]
```

`group`、`pagecontrol` 等其它 `data-controltype` 不进入 `starts`，所以**块会一直延伸到下一个题块或文件尾**。实测三种后果：

```
1) 无答案的 filling 紧跟带 data-solution 的 group（最后一个块）
   输入: <div ...filling data-id="u1"><input type="text"></div>
         <div ...group data-id="g1"><input data-solution="无关内容"></div>
   输出: [('u1', 'filling', '无关内容')]
   → 把 group 里的 data-solution 当成了 u1 的答案；classify 判 can_do=True 并提交它

2) choice 后跟 group，group 里的 li 被当成选项
   输出: 选项 [('A','真答案'), ('B','段落里的列表项')]  answer='段落里的列表项'
   → 正确答案被改写成段落里的列表项

3) 两个选择题紧邻 → 边界正常（end 落在下一个题块）
   u1 answer='答1' options=1 ; u2 answer='答2' options=2   ✅
```

第 3 种是真实形态（一节课连排多题），是安全的。第 1、2 种取决于课包里 `group` 里是否含 `data-solution`——**我没有真实页面可验证**（见「不确定的部分」§2），但一旦命中就是**静默交错误答案**，且 `classify` 会放行。

**应该怎样**：给 `starts` 也收集非题目块作为**边界哨兵**，或至少限制 `block` 长度、要求 `data-solution` 出现在 `<input`/`<textarea`/`<li` 标签内。

---

### M7 · `[INTERACTIONINFO]` 编号与 interactions 数组下标错位

**位置**：`src/jp_engine.py:244-260`

```python
for i, q in enumerate(questions):
    if not q.get("doable") or not q.get("answer"):
        continue                       # ← 跳过了，但 i 已消耗
    ...
    info.append(f'{i}[]false[]false[]...')
```

实测混排（filling / record / choice）：

```
题目: [('filling','u1',True), ('record','u2',False), ('choice','u3',True)]
interactions 条数: 2  ids: ['u1','u3']
[INTERACTIONINFO] 编号: ['0','2']   ← 编号 1 缺失
```

而平台侧 `GetInteractionInfo`（`tools/studycourse.html`，已核对源码）是：

```js
for (var i = 0; i < cmiInterCount; i++) { ... interactionsInfo += '$$' + i + '[]' + ... }
```

→ **平台永远发 0,1,2… 连续编号**。我们发 `0,2` 与服务端返回的条数（2）对不上。

不过：本节的 `record` 题不可做时 `classify` 会整体拒绝（`jp_engine.py:186-188` 只看 `doable` 列表，record 不进 doable，但 `filling`+`choice` 都在）。所以**只有「部分题拿不到答案」时才会触发**——此时 `classify` 的 `missing` 检查（`:189-191`）会拦住整节。**实测确认这条路径当前不可达**，属潜在缺陷。

---

### M8 · `multichoice` 只取第一个正确项，多选答案必错

**位置**：`src/jp_engine.py:144-161`

```python
if "data-solution" in li_attrs:
    val = _attr(li_attrs, "data-solution")
    correct_label = label or "A"
    answer = (...)                    # ← 每次覆盖，只留最后一个
```

实测：

```
输入: <li data-solution="">A.甲</li><li data-solution="">B.乙</li><li>C.丙</li>
解析: [('multichoice', 'B', '乙')]
提交: 1 条 → learner_response='乙'，correct_responses=[{'pattern':'乙'}]
→ 多选只交了一个选项
```

`multichoice` 在 `DOABLE`（`jp_engine.py:77`）里，`classify` 会放行。

---

### M9 · `choice` 的答案提取依赖 `span>span` 两层结构，退化时把选项字母吞进答案

**位置**：`src/jp_engine.py:149-155`

```python
m_lab = re.search(r'<span>\s*<span>\s*([A-Za-z]+)[.．、]?\s*</span>', body)
```

实测五种写法：

```
标准(span>span)     → label='B' answer='就職'          ✅
单层span+class      → label='A' answer='B. 就職'       ← 答案含 "B. "
em标签             → label='A' answer='B. 就職'       ← 同上
无标签裸文本         → label='A' answer='就職のこと'     ← 无 label 时硬编 'A'
单引号值            → label='B' answer='就職'          ✅（_attr 不支持单引号，但 <li> 属性用双引号）
```

注意 `correct_label = label or "A"`（`:159`）——**拿不到 label 时硬编码 "A"**，即使正确项实际是 C。

同时 `_attr` 只认双引号（`jp_engine.py:84`）：

```python
m = re.search(re.escape(name) + r'\s*=\s*"([^"]*)"', s or "")
```

实测单引号 `data-solution='答え'` → `answer=None` → `classify` 判「拿不到答案」→ 整节拒绝（**保守，不算错**，但会误拒本可做的节）。

---

## 轻微问题（代码风格/注释）

### L1 · `submit_one` docstring 声明的 `crate_after` 永远不被赋值

**位置**：`src/jp_engine.py:269`（声明）vs `:271-272`（初始化）、全函数无赋值

```
返回键: ['crate_after','ok','questions','raw1','raw2','reason','submitted','way1','way2']
crate_after = None   ← 永远 None
```

`_jp_worker` 没有读它（用 `read_state` 单独回读），所以无实际影响，但文档骗人。

### L2 · `classify` 的错误文案对 `tf` 题型不适用

`jp_engine.py:188`：`f"题型做不了：{', '.join(sorted(types))}（需录音/写作）"` —— 若 types 里是 `mmd`（人机对话）也会被说成「需录音/写作」。

### L3 · `_esc` 与主文件 `_js_escape` 是逐字复制

`jp_engine.py:101-112` vs `welearn_gui.py:1597-1609`，两函数体完全相同（仅变量名 `c`/`code` 不同）。`_last_json` 同理（`jp_engine.py:88` / `welearn_gui.py:700`）。

你问的「`_last_json` 是哪来的」→ 答案是**各自实现了一份**，实测 6 组输入输出全等：

```
'{"ret":-1}{"ret":0,"x":1}'      jp={'ret':0,'x':1}          main 同  ✅
'{"ret":0}[INTERACTIONINFO]0[]' jp={}                       main 同  ✅
'{"ret":0,"m":"}"}'             jp={'ret':0,'m':'}'}        main 同  ✅
```

属可提取的重复代码，非缺陷。

### L4 · `check_visible` 与主流程 `_lesson_visible` 默认值相反

**位置**：`jp_engine.py:195-200` vs `welearn_gui.py:758-759`

```
isvisible=''    jp=False  主流程=True
isvisible='1'   jp=False  主流程=True
isvisible=None  jp=False  主流程=True
isvisible=0     jp=False  主流程=True
缺字段          jp=True   主流程=True
```

`jp_engine` 用 `str(...).lower() != "true"`（白名单），主流程用 `!= "false"`（黑名单）。字段为空/数字时结论相反。

**jp 的写法更保守**（宁可不做也不被平台拒），我认为**是对的**，但两处不一致本身是可维护性问题。selftest 的「缺字段默认允许」（`tools/selftest_jp.py:146`）测的正是这个不一致点，却没标注它与主流程不同。

### L5 · `submit_one` 的 HTML 重试：非 200 时不停顿

**位置**：`src/jp_engine.py:282-289`

```python
for _ in range(3):
    try:
        r = session.get(url, ...)
        if r.status_code == 200:
            html = _ctx["text"](r); break
    except Exception:
        time.sleep(2)          # ← 只在异常时睡
```

`status_code != 200`（如 403/502）时不睡，3 次连打，共约 0.1 秒。反而更像机器。

### L6 · `heartbeat` 里 `except Exception: pass` 吞掉一切

`jp_engine.py:237-238`。返回值有 `ok` 字段可以表达失败，`pass` 让「网络断了」和「服务端拒绝」在调用侧无法区分。与 M2 是同一条线的两个问题。

### L7 · 模块 docstring 与实现已脱节（v4.6.6 改动后）

**位置**：`src/jp_engine.py:28-30`

> 「提交链路和英语课共用同一套后端。setscoinfo + savescoinfo160928，格式一致。实测把 14 节 crate=0 刷成 100，全部成功。」

但 `build_interactions` 在 `crate<100` 时会故意答错（`:247-251`），而 12/25 12:40 的实测记录（`docs/FIX_japanese_course.md:260-275`）写的是 `crate=100`。**「14 节全刷成 100」只在 crate=100 下成立**，若用户设了 88% 就不是 100 了。注释没写这个前提。

---

## 逐条证据（文件:行号 + 原文）

### E1 · `_build_headers` 签名匹配（D1 裁定：无问题）

`welearn_gui.py:335`：
```python
def _build_headers(referer=None, extra=None, ajax=False):
```

`welearn_gui.py:2509`（注入）：
```python
JP.set_context(headers=_build_headers, text=_text, ...)
```

`jp_engine.py:424-425`（调用）：
```python
headers=_ctx["headers"](
    _ctx["course_info_url"] + f"?cid={cid}", ajax=True), timeout=30)
```

AST 解析实测：
```
_build_headers args=['referer','extra','ajax'] defaults=[None,None,False]
read_state 调用 headers 实参: [{'referer':'https://welearn.sflep.com/student/course_info.aspx?cid=2722',
                                'extra':None,'ajax':True}]
```
→ **位置参数给 `referer`，关键字给 `ajax`，完全正确。**

### E2 · `read_state` URL 拼接（D3 裁定：无问题）

`jp_engine.py:421-425` 实测请求：
```
URL:    https://welearn.sflep.com/ajax/StudyStat.aspx
params: {'action':'scoLeaves','cid':2722,'uid':999,'unitidx':4,'classid':'cls'}
Referer: https://welearn.sflep.com/student/course_info.aspx?cid=2722
```
主流程同款（`welearn_gui.py:642`）：
```python
headers=_build_headers(COURSE_INFO_URL + f"?cid={cid}", ajax=True), timeout=20)
```
→ **逐字一致。**

### E3 · `_last_json` 双实现（D2 裁定：行为一致，重复代码）

`welearn_gui.py:700` / `jp_engine.py:88` 两份独立实现，实测 6 组输入全等（见 L3）。

### E4 · 死代码（S1）

`welearn_gui.py:4727-4732` 强拦 `_selected_scids is None`：
```python
if self._selected_scids is None:
    self._log("[!] 小节列表还在读取：稍等一下，或点课程旁的「刷新」重读", "log_error")
    return
```
`welearn_gui.py:2564-2566`：
```python
else:
    if not is_zero:
        continue
```
→ `else` 分支不可达。

### E5 · 剔除已完成（S1 加剧）

`welearn_gui.py:5138-5132`：
```python
if sel is not None and self.task_mode_var.get() != "timeonly":
    done_ids = {it["scoid"] for it in lessons if it.get("done")}
    self._selected_scids = {s for s in sel if s not in done_ids}
```
→ `japanese` 不在豁免名单，crate=0 的节（都是 done）被剔除。

### E6 · 缺门禁（S2）

`welearn_gui.py:4738`：
```python
if mode in ("curriculum", "lessononly"):
```
→ 不含 `japanese`。

`welearn_gui.py:2504-2671` 全文无 `welearn_check_gates` / `_quota_add` / `welearn_end_sco` / `cooldown` / `big_break`。

### E7 · 缺 lane_done（S3）

`_jp_worker` 消息类型实测：
```
['curriculum_complete','lesson_progress','log','log_error','log_success','log_warning','progress']
```
`welearn_gui.py:5172`：
```python
st["done"] = True      # 只在 lane_done 分支
```

### E8 · `crate` 判据（S5）

`welearn_gui.py:2657`：
```python
if after not in ("0", "0.0"):
```
实测 `'0.00'` / `''` / `None` 全部判成功。

### E9 · 计时常量（S6）

`welearn_gui.py:3028`：`self.jp_learn_sec = 40` —— 全项目唯一赋值点。
`jp_engine.py:302-304`：无 `random`。
`welearn_gui.py:4934-4937`：日志用 `self.time_duration`（默认 `[600,900]`）。
`welearn_gui.py:2585-2586`：
```python
crate = int(getattr(app, "curriculum_rate", 100) if not isinstance(
    getattr(app, "curriculum_rate", 100), list) else 100)
```
实测 `[80,92]` → `crate=100`。

### E10 · 块边界（M6）

`jp_engine.py:128-135`：`starts` 只收 `DOABLE`/`UNDOABLE`。
实测输出见 M6 三种场景。

### E11 · INFO 编号（M7）

`jp_engine.py:244,260`：`enumerate(questions)` 的 `i` 与 `inter` 长度脱钩。
平台侧 `tools/studycourse.html` 的 `GetInteractionInfo`：
```js
for (var i = 0; i < cmiInterCount; i++) { interactionsInfo += '$$' + i + '[]' + isshared + '[]'; ... }
```
→ 平台恒发连续编号。

### E12 · `tf` 提交类型（M8 相关）

`jp_engine.py:254`：
```python
"type": "fill-in" if q["type"] in ("filling", "fillinglong") else "choice",
```
实测 `tf` → `type=choice`、`learner_response='〇 正しい'`。SCORM 1.2 规范 `true-false` 要 `'true'/'false'`。主流程 `_SCO_ELEMENTS`（`welearn_gui.py:1702`）对 `et-tof` 映射的是 `'true-false'`。

### E13 · 自检的字符串断言（C 维度）

`tools/selftest_jp.py:180-211` 整节都是 `in src`：
```python
ck("GUI 里有 japanese 模式单选", 'value="japanese"' in src)
ck("GUI 有 thread_jp_execute", "def thread_jp_execute" in src)
ck("GUI 有 _jp_worker", "def _jp_worker" in src)
ck("启动分发有 japanese 分支", 'if mode == "japanese":' in src)
ck("有 jp_learn_sec 配置", "self.jp_learn_sec" in src)
ck("注入上下文 set_context", "JP.set_context" in src)
ck("主文件语法正确", True)          # ← ast.parse 成功就恒定 True
```
`tools/selftest_jp.py:119-123` 测常量集合：
```python
ck("filling 可做", "filling" in J.DOABLE)     # 读自己刚定义的常量
ck("record 不可做", "record" in J.UNDOABLE)
```
`tools/selftest_jp.py:210-211` 测「函数体里出现字符串」：
```python
for k in ("check_visible", "submit_one", "read_state", "needs_repair"):
    ck(f"_jp_worker 用到 {k}", k in body)      # 注释里写也算通过
```

### E14 · 自检项数与覆盖缺口

实测 `ck()` 调用 **55 次**（报告与文档均声称 59 项，`tools/selftest_jp.py:10` 与 `docs/FIX_japanese_course.md:234`）。

从未出现的被测符号：
```
heartbeat        → False
get_sco_url      → False
stop_check 中断  → False
_jp_worker 执行  → False（只做字符串匹配）
multichoice 多正确项 → False
单引号属性        → False
单日额度          → False
isAutoCommit      → False
```

### E15 · 测试 HTML 是片段，非真实抓取

`tools/selftest_jp.py:30-80` 四个 fixture 全部是**手写的三行片段**，原作者标注「取自 cid=2722 实测」。但仓库里**没有任何真实页面存档**：

```
grep -rl "data-controltype" . --include=*.html → 只有 tools/studycourse.html（英语课框架）
docs/recon/ 目录 → 全部是英语课 recon（20261213~20261214）
```

`tools/selftest_v46.py:311-314` 里的「日语课页面」是**凭猜构造的**：
```python
jp_like = ('<html><head><script src="../resource/scripts/exam.js"></script></head>'
           '<body><div data-controltype="pagecontrol"><ul>'
           '<li data-scoid="m-4-1-8" data-controltype="page" data-id="m-4-1-8"></li>'
           '</ul></div></body></html>')
```
注意：这里构造的是 `data-controltype="pagecontrol"` 的**外层容器**，而 `jp_engine.parse_questions` 认的是 `data-controltype="filling|choice|..."` 的**题目块**。两者结构层级完全不同——selftest_v46 用猜的 HTML 证明「日语课解析出 0 个元素」，`selftest_jp` 用手写的 HTML 证明「能解析 3 题」，**两个 fixture 描述的页面结构互相不支持**。

---

## 建议改动清单（按优先级）

| P | 问题 | 文件:行号 | 改法 |
|---|---|---|---|
| **P0** | S1 修 0 分功能默认不生效 | `welearn_gui.py:5138`、`:2561-2566` | 剔除条件加 `and mode != "japanese"`；worker 改成 `if sid not in sel and not is_zero: continue` |
| **P0** | S2 绕过 5 道门禁 | `welearn_gui.py:2504-2671` | 每节加 `welearn_check_gates`；节尾 `_quota_add`；循环内按 `cooldown_every` 插入 `_sleep_interruptible`；额度预检条件加 `"japanese"` |
| **P0** | S3 结果卡恒为 0 | `welearn_gui.py:2638-2662` | 每节发 `lane_done`，字段抄 `welearn_gui.py:2278-2290` |
| **P0** | S4 `q0` 兜底 id | `jp_engine.py:137` | `data-id` 缺失直接 `continue`（该题不可做） |
| **P1** | S5 回读失败判成功 | `welearn_gui.py:2651-2660` | `if st is not None:` 再判；`crate` 用 `float()` 转换，非数值按无正确率处理 |
| **P1** | S6 计时固定 40s + 界面谎报 | `welearn_gui.py:2584,4935`；`jp_engine.py:302` | `learn_sec` 用 `random.randint(*time_duration)`；界面日志改用实际值；`crate` 支持列表 |
| **P1** | M6 块边界吞答案 | `jp_engine.py:127-134` | `starts` 收录所有 `data-controltype` 作为边界哨兵 |
| **P1** | M8 多选只交一项 | `jp_engine.py:157-161` | 收集所有 `data-solution` 的 li，`answer` 存数组并拼接 |
| **P1** | M2 心跳返回值丢弃 | `jp_engine.py:315,323` | 检查 `ok`，`ret:1` 时重新 `startsco` 或中止本节 |
| **P1** | M3 停止不落库 | `jp_engine.py:307-310` | 返回前补一次 `heartbeat(endcaltime="true")` |
| **P2** | M1 开头 12~18s 空窗 | `jp_engine.py:305-306` | 循环前先 `heartbeat` + `progress_cb`（照 `welearn_gui.py:982-992`） |
| **P2** | M4 无 40s 保底 | `jp_engine.py:304` | `target = max(40, target)` |
| **P2** | M5 单元上限 `or 20` | `welearn_gui.py:2537` | `units` 为空直接报错返回；收集 `failed_units` |
| **P2** | M7 INFO 编号空洞 | `jp_engine.py:244,260` | `info` 编号改用 `len(inter)-1` |
| **P2** | M9 选项字母吞答案 | `jp_engine.py:149,159` | label 解析失败时 `answer` 用 `text` 原值并去掉行首字母；`correct_label` 别硬编 "A" |
| **P2** | C 自检是字符串匹配 | `tools/selftest_jp.py:180-211` | 改成 `import` 主文件并实际调用（像 `welearn_gui` 那样注入 stub session 跑 `submit_one`） |
| **P2** | C 缺关键路径测试 | `tools/selftest_jp.py` | 补：`submit_one` 失败分支、`stop_check` 中断、`read_state` 失败、`crate<100`、`multichoice` |
| **P3** | L1 `crate_after` 永不赋值 | `jp_engine.py:269` | 删掉 docstring 里的声明，或真赋值 |
| **P3** | L3 重复函数 | `jp_engine.py:88,101` | 从主文件注入 `_last_json` / `_esc`（`set_context` 已有位置） |
| **P3** | L4 `isvisible` 默认值不一致 | `jp_engine.py:197` | 保持现状（更保守），但在 docstring 里注明与主流程不同 |
| **P3** | L5 非 200 不停顿 | `jp_engine.py:283-289` | `except` 之外的分支也加 `time.sleep(2)` |
| **P3** | E15 fixture 无真实来源 | `tools/selftest_jp.py:30-80` | 把抓到的真实 HTML 存 `docs/recon/jp_*.html`，fixture 从文件读 |

---

## 我不确定的部分

### 0 · 审计期间工作区被并发改动（影响最大的一条）

审计开始时（13:07）`jp_engine.py` 是 401 行，13:39 变成 **442 行**；`welearn_gui.py` 从 5326 行变成 **5360 行**。`git status` 显示两个文件都是 `M`（已修改未提交），`git diff` 含大量 `★ v4.6.6` 注释，涉及：

- `jp_engine.py:331-377`：`score.scaled` 从 `str(crate)` 改成派生值（`_correct/_weight*100`），`progress_measure` / `completion_status` 也从硬编码改成派生，补 `cci.submit_time`
- `jp_engine.py:393-403`：`savescoinfo` 的 `progress` / `crate` / `cstatus` 改用派生值
- `welearn_gui.py:1118-1150`：非 objective 分支 `scaled_val` / `raw_val` 从 `"0"` 改成 `""`

**我最初的实测捕获了改动前的行为**（`crate=88` → `scaled='88'` 但实际答对 5/5=100%，账不平）。**改动后再测已自洽**：

```
crate= 88: 实际答对 4/5=80%  cmi.scaled='80' saves.crate='80' progress='100'  ✅ 账平
crate= 33: 实际答对 1/5=20%  cmi.scaled='20' saves.crate='20' progress='100'  ✅ 账平
```

所以**原来的「scaled 与 interactions 矛盾」问题已经被别人修掉了**，不在本报告的严重清单里。但这也意味着：本报告的部分实测结论依赖「13:39 那一刻的快照」，若工作区继续变化需重跑。

### 1 · `multichoice` 的真实 DOM 结构

我只知道 `data-controltype="multichoice"` 这个值存在于 `DOABLE` 集合里（`jp_engine.py:77`），但**没见过真实页面**。多个正确项在真实课包里可能不是「多个 `<li data-solution>`」，而是 `<li data-solution="A,C">` 之类。若是后者，M8 的判断要改。

### 2 · 真实页面里 `group` / `pagecontrol` 块是否含 `data-solution`

M6 的三种场景里，第 1、2 种都假设「非题目块里出现了 `data-solution`」。这在日语课里是否成立，**我没有真实 HTML 可验证**。如果课包的 `group` 块只放阅读文本（不含 input/li[data-solution]），M6 就只是理论风险。

### 3 · `u4_8_1` 与平台期望的 `u{uuid}_{n}` 是否真的兼容

`docs/FIX_japanese_course.md:260-275` 记录了一次真机成功：

```
startsco ret=0  useSeconds=1734
墙钟 37s  ok=True  题 6/6
回读: crate=100  iscomplete=已完成  学时 1701→1734
```

如果这次成功是真的，说明 `u4_8_1` 形状被平台接受了。但**这次运行的日志/存档不在仓库里**（`docs/recon/` 全是英语课的），我无法复核。所以我只能判「有实测依据但无法独立验证」。

### 4 · `isAutoCommit` 二段式在日语课上是否也会触发

实测 `jp_engine.submit_one` 在服务端回 `{"isAutoCommit":"true","seconds":3}` 时，后续动作只有 `['setscoinfo','savescoinfo160928']`，**没有**英语课 `welearn_gui.py:1239-1260` 那段「`isend=true` 补交 + 再落一次完成状态」。

但英语课这段是 v4.6 才加的，注释说「服务端回 isAutoCommit=true 表示它没有直接接受这次完成状态」。日语课后端是同源的（`jp_engine.py:28-30` 自称），**理论上也该有**。我没法确认日语课服务端会不会回 `isAutoCommit`，所以没列进严重问题，但这是个应该补的对称性缺口。

### 5 · `docs/FIX_japanese_course.md` 的数字与代码对不上

`docs/FIX_japanese_course.md:264-265` 写：

```
crate=0 的 14 节 → 逐节重刷 → 全部变 100
成功 12 · 失败 0 · 跳过 0（前 2 节在验证阶段已修）
```

「全部变 100」+「成功 12」+「前 2 节已修」= 14。但同一文档 `:281` 又写「`selftest_jp.py`：59 项」，而我实测 `ck()` 调用是 **55 次**。文档与实测的一致性有问题，我倾向于相信实测（55），但不确定是否有别的断言方式我没数到。

### 6 · 未验证：`_jp_worker` 在真实会话下能否跑通

我全部用 stub `Session`（返回构造的 JSON/HTML）验证。真实网络下 `startsco160928` 的 `useSeconds` / `timelitsec` 类型、`scoLeaves` 的字段名，我按主流程代码推断是对的，但**没有在线验证**（审计要求只读，且我不持有 cookie）。

---

*审计员：jp-auditor ｜ 只读审计，未修改任何源码。*
