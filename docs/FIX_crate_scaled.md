# crate / scaled 字段一致性修复 + 日语模式 S1/S2/S3

> 2026-12-25 · 实施：crate-fixer
> 依据：`docs/AUDIT_crate_result.md`（683 行）、`docs/AUDIT_crate_ab_test.md`、
> `docs/AUDIT_jp_result.md`（884 行）、`docs/AUDIT_jp_S1S2S3_verified.md`
> 改动文件：`src/welearn_gui.py`、`src/jp_engine.py`、`tools/selftest_jp.py`（只加断言）
> **未提交 git**（按要求留给 lead）

---

## 一、总览

| # | 改动 | 优先级 | 状态 | 真机验证 |
|---|---|---|---|---|
| S2 | 日语模式补 5 道门禁（闸门/额度/冷却/长休/EndSCO） | 最高 | ✅ 完成 | 结构+stub 行为 |
| S1 | 日语「修 0 分」默认路径打通 | 高 | ✅ 完成 | stub 行为 |
| S3 | 日语模式发 `lane_done`，结果卡不再显示 0 | 高 | ✅ 完成 | stub 行为 |
| 1b | `_time_one` 不再把平台空值洗成 `"0"` | 最高 | ✅ 完成 | **真机** |
| 2 | jp_engine 的 scaled/raw/progress/completion 由 interactions 派生 | 高 | ✅ 完成 | **真机** |
| 3 | 主引擎非 objective 分支 score 改空串 | 中 | ✅ 完成 | **真机** |
| 4 | `cci.submit_time` 补/改为毫秒时间戳 | 中 | ✅ 完成 | **真机** |
| 5 | 删除 `score.min`/`max`、`cmi.timestamp` | 低 | ✅ 完成 | **真机逐个试** |

三套自检：**selftest_v46 74/74 · audit_v464 44/44 · selftest_jp 79/79**（原 59 + 新增 20）。

---

## 二、S2 · 日语模式绕过 5 道门禁（最高优先，封号风险）

**问题**（`docs/AUDIT_jp_result.md:101-124`，lead 已复核）：`_jp_worker` 是新写的并行路径，
只复用了引擎和时段窗口，**运维层一条都没继承**。日语课 132~198 节，跑起来是
零冷却、零额度、不记账、不查平台锁定、不清待验证标记的纯串行循环。

**改动**（`welearn_gui.py` `_jp_worker` 内，照抄英语课 `_curriculum_worker` 的写法）：

| 门禁 | 位置 | 做法 |
|---|---|---|
| `welearn_check_gates` | 每节循环开头 | `isPausing` 锁定 + `checkNoCaptcha` 滑块；blocked 时 `log_error` + `stop_requested=True` + `break` |
| `welearn_end_sco` | 每节提交后 | 清「待人工验证」标记（官方 `EndSCO(true)` 的 `removeNoCaptcha`） |
| `_quota_add` | 每节成功后 | `lessons=1`，与英语课同一本账；每 5 节报一次累计 |
| `cooldown_every` | 循环尾 | `_sleep_interruptible(rest, ...)`，范围取 `app.cooldown_range` |
| `big_break_every` | 循环尾 | 长休息，范围取 `app.big_break_range` |

`_on_start_task` 的额度预检条件：
```python
if mode in ("curriculum", "lessononly"):          # 改前
if mode in ("curriculum", "lessononly", "japanese"):   # 改后
```

**验证**：`selftest_jp [10]` 用 stub app 真跑 `_jp_worker`，断言
`gate`/`quota`/`end_sco` 的调用次数**等于处理节数**；另有一项断言「平台锁定时
一节都不提交且 `stop_requested=True`」。

---

## 三、S1 · 「修 0 分」默认路径走不到

**问题**（`docs/AUDIT_jp_result.md:37-97`）：三环叠加导致死路——

1. `_on_start_task:4727-4732` 强拦 `_selected_scids` 为 None 或空 → worker 里
   `sel is None` 的 `else` 分支**永不可达**；
2. `_default_selection()` 只勾「未完成」的节，而 `crate=0` 的节**都是已完成** →
   默认一个都勾不上；
3. `units_loaded` / `lessons_refreshed` 还会**主动把已完成的节从勾选里剔掉**。

**改动**（采用 lead 推荐的方案 A + 修第 3 环）：

1. **`mode` 的获取提到拦截之前**，并加 `_is_jp_auto` 豁免：
   ```python
   mode = self.task_mode_var.get()
   _is_jp_auto = (mode == "japanese")
   if self._selected_scids is None:
       if not _is_jp_auto: ... return
       self._selected_scids = set()      # 日语模式：交给 worker 自己挑
   if not self._selected_scids and not _is_jp_auto: ... return
   ```
2. **worker 的选题口径改为「勾选 ∪ crate=0」**（原来是二分，后者是死代码）：
   ```python
   if _sel_set:
       if sid not in _sel_set:
           if not is_zero: continue
           _auto_added += 1      # 没勾但 crate=0 → 自动补进来
   else:
       if not is_zero: continue
   ```
   **勾了的节照常处理，不会被 crate=0 的自动补入挤掉** —— 这是原方案的坑，已避开。
3. **`planned` 的日语分支同步口径**，否则会算出 0 并提前 return，用户根本走不到 worker：
   ```python
   elif mode == "japanese":
       planned = sum(1 for it in _lessons
                     if (it["scoid"] in _sel or _is_jp_zero(it)) and it.get("visible"))
   ```
4. **`units_loaded` / `lessons_refreshed` 的剔除条件排除 `japanese`**（像 `timeonly` 那样）。

**验证**：`selftest_jp [10]` 三项 stub 行为断言——
空集合时挑出 `['m-4-1-1']`、`None` 时同样；勾选 B 时 `{'A','B'}` 都处理；
且不碰「已完成+crate=100」的节。另有独立 AST 校验（11 项）确认
`mode` 赋值行(4848) < 两处拦截行(4851/4856)、两处剔除都改了、非日语模式的拦截仍在。

---

## 四、S3 · 结果卡永远显示「0 节 · 成功 0 · 失败 0」

**问题**（`docs/AUDIT_jp_result.md:127-153`）：`_on_start_task` 开跑前把
`_done_count/_ok_count/_fail_count/_earned_sec/_fail_list` 归零，这 5 个变量
**只由 `lane_done` 写入**，而 `_jp_worker` 从不发 `lane_done`。

**改动**：

1. `_jp_worker` 每节结束发 `lane_done`，字段照 `welearn_gui.py:2278-2290` 抄。
   `selfcheck` 判据 = 回读 `crate` 不在 `("0", "0.0")`。
2. **附带修正（这是我在写断言时发现的真问题）**：旧代码在「提交成功但回读
   `crate` 仍是 0」时，**仍然打 `log_success` 绿勾**，等于假报成功。现在改成
   `log_warning` + 明确的「这一节没修好」，并计入 `fail_n`。
3. `jp_engine.submit_one` 现在回填 `res["elapsed"]`（真实停留秒数），
   `lane_done` 的 `elapsed` 用它而不是拿 `learn_sec` 硬顶 —— 结果卡的「计入 Ns」
   才是真值。

**验证**：`selftest_jp [10]` 五项——消息类型集合含 `lane_done`、条数=处理节数、
带 `selfcheck`/`way1`/`way2`/`loc`、以及「回读 crate 仍为 0 时 selfcheck=False
且算失败」。

---

## 五、改动 1b · `_time_one` 把平台空值洗成 `"0"`（真机验证）

**问题**（`AUDIT_crate_result.md:549-580`）：

```python
_crate = cmi.get('crate') or '0'          # 平台的 '' 被 or 吞掉 → "0"
...  _clamp(int(float(_crate)), 0, 100)   # 再原样发出去
```

这是**主动把平台原有的空值改坏**——比刷课路径更根本。

**改动**：区分「字段不存在(None)」与「值为空('')」，空值不再参与夹取。

**真机验证**（`m-4-1-3` 课文3，`isscored=false`）：
```
置空后 L2: {'scaled': '', 'progress': '1', 'cstatus': 'completed'}
[执行] 真实 _time_one（45s，3 次心跳）
[发给 savescoinfo] {'progress': '1', 'crate': '', 'cstatus': 'completed'}
[提交后 L2]     {'scaled': '', 'progress': '1', 'cstatus': 'completed'}
✓ crate 参数 = '' （没有被洗成 '0'）
```

归一化矩阵（含边界）：`''→''`、`None→''`、`'0'→'0'`、`'900'→'100'`、
`'88'→'88'`、`'-'→'0'`、`'无'→'0'`、`100→'100'`、`88.0→'88'`。

---

## 六、改动 2 · jp_engine 的 scaled 由 interactions 派生（真机验证）

**问题**（`AUDIT_crate_result.md` Q6）：`:336` 传 `scaled=str(crate)`，
而传 `crate=88` 但本节只有 5 题时，官方 `T()` 只可能算出 `0/20/40/60/80/100`
—— **88 在 5 题分母下数学上算不出来**。`:332`/`:335` 的 `completed`/`"1"` 也是硬编码。

**改动**：按官方公式派生（注释里写明 `sco_main.js` 的 `T()`/`C(e)` 与 AUDIT 行号）：
```python
_weight  = len(inter)                     # weighting 恒为 "1"
_correct = sum(1 for it in inter if it["result"] == "correct")
_scaled  = str(int(round(_correct / _weight * 100))) if _weight > 0 else ""
# progress = 已完成元素数 / 元素总数；completion 按 c==1 / c>0 / else 三态
```
并让 `savescoinfo` 的 `progress`/`crate`/`cstatus` 全部改用派生值（原来是写死
`"100"`/`str(crate)`/`"completed"`，与 `cmi` 里那套脱节）。

**`classify` 守卫未动**——纯阅读节仍拒刷。

**真机验证**（`m-4-1-7` 练习1，12 题全对）：
```
[实发] interactions 12 条，correct 12 条
[实发] score = {'scaled': '100', 'raw': '100'}
[按官方公式应得] scaled = '100'   ✓ 完全一致
[实发] cci = {'data': [], 'service': {}, 'retry_count': '0', 'submit_time': '1798177762531'}
[实发] savescoinfo = {'progress': '100', 'crate': '100', 'cstatus': 'completed', 'trycount': '0'}
[回读 L1] crate='无' iscomplete='已完成'
```
另在 stub 层验证 `crate=88` + 5 题时实发 `scaled` 落在合法值域内（不再发 88）。

> ⚠️ 这次真机验证把该节 L2 的 `scaled` 从空写成了 `100`（该节 `isscored=false`，
> L1 恒显示「无」，未改变可见状态）。**已用同一脚本把它写回空值**，恢复了原状：
> `恢复后 L2: {'scaled': '', 'progress': '1', 'cstatus': 'completed'}`。

---

## 七、改动 3 / 4 / 5 · 主引擎字段一致性（真机逐个验证）

**改动 3**：非 objective 分支 `scaled_val`/`raw_val` 改为空串。官方 `C(e)` 里
`score.raw`/`score.scaled` 两行都被 `"objective"===R.type &&` 短路，
`GetValue('cmi.score.scaled')` 返回 `""` → `savescoinfo` 的 `crate=` 是空参。
**objective 分支一个字没动。**

**改动 4**：`cci.submit_time` → `str(int(time.time() * 1000))`（官方
`Date.now().toString()`）。jp_engine 里**原本没有这个键**，已补。

**改动 5**：删 `score.min`/`max`（官方 0 次出现）与 `cmi.timestamp`（官方 0 次出现）。
按 lead 要求**逐个试**，每删一个发一次真实提交：

| 变体 | setscoinfo | savescoinfo | L2.scaled | L2 里 min/max | L2 里 timestamp |
|---|---|---|---|---|---|
| V0 基线（全保留） | ret:0 | ret:0 | `'0'` | 有 | True |
| V1 只删 min/max | ret:0 | ret:0 | `'0'` | **无** | True |
| V2 只删 timestamp | ret:0 | ret:0 | `'0'` | 有 | **False** |
| V3 只改 submit_time 为毫秒 | ret:0 | ret:0 | `'0'` | 有 | True |
| V4 最终形态（全删 + scaled=''） | ret:0 | ret:0 | `''` | **无** | **False** |

**服务端没有拒绝任何一个变体**，所以按计划全部删除，不需要回滚。
同时 V0→V4 也再次印证了 L2 原样保存提交值（传 `'0'` 存 `'0'`，传 `''` 存 `''`）。

改动 3/4/5 的端到端真机验证（`m-4-1-3`，通过真实 `welearn_curriculum_submit`）：
```
sco_type = no_interaction, way1=True, way2=True, selfcheck=True
[实发] score = {'scaled': '', 'raw': ''}
[实发] savescoinfo = {'progress': '100', 'crate': '', 'status': 'unknown',
                      'cstatus': 'completed', 'trycount': '0'}
[实发] cmi 键 = [... 无 timestamp]
[实发] cci.submit_time = 1798177712802   (13 位毫秒)
[回读 L2] scaled='' raw='' progress='1' cstatus='completed' min=None ts=False
```

---

## 八、自检

三条命令，全部通过（完整输出见文末附录）：

```
python tools/selftest_v46.py     →  通过 74 项，失败 0 项
python tools/audit_v464.py       →  通过 44，失败 0
python tools/selftest_jp.py      →  通过 79 项，失败 0 项
```

**关于既有断言：一条都没有放宽、没有删除。**
原有 74/44/59 项在改动后**全部原样通过**，原因是这些断言针对的是
`generate_interactions` 的派生层（objective 分支），而不是非 objective 分支的
传输值 —— 改动 3 只动了后者，所以不冲突。`audit_v464` 的
「空课件 scaled=0」等也仍在派生层，不受影响。

**新增 20 项**全部在 `selftest_jp.py` 的 `[10]` 节，是**行为级**断言
（用 stub app 真跑 `_jp_worker`，不看字符串）：
- S1：3 项（空集合 / None / 勾选∪crate=0）
- S2：8 项（5 个门禁真的被调用 + 次数 = 节数 + 冷却生效 + 锁定时停手）
- S3：6 项（消息含 lane_done + 条数 + 字段 + 回读 0 时 selfcheck=False）
- 另有 3 项 misc（不影响旧断言）

> 审计员指出 `[8]/[9]` 里 16 项 `in src` 是假断言。我**保留了它们**（按要求不删），
> 另外用 `[10]` 补了真正的行为验证。这两层现在是互补的：
> 字符串断言证"代码存在"，行为断言证"代码跑起来是那样"。

---

## 九、真机测试的副作用与恢复

| 节 | 做了什么 | 是否改动可见状态 | 恢复情况 |
|---|---|---|---|
| `m-4-1-3` 课文3 | 改动 5 的 V0~V4 五个变体 + 改动 3 端到端 + 改动 1b 真机 | `isscored=false`，L1 恒「无」 | ✅ L1 仍「无」，L2 `scaled=''` |
| `m-4-1-7` 练习1 | 改动 2 真机（12 题全对 → scaled=100） | 会写 L2 `scaled=100` | ✅ 已写回 `''` |
| 全课 132 节 | 只读扫描（`crate=0` 的 0 节） | 未写入 | — |

实验前后 `crate=0` 的节数都是 **0**，没有新增坏数据。

---

## 十、没做的 / 留给后续

1. **`_jp_worker` 的骨架重构**（审计员 S 节共同根因）：现在是把门禁一条条补进去，
   正确做法是让日语模式走 `_curriculum_worker` 的骨架、只替换解析+提交两步。
   `docs/AUDIT_jp_S1S2S3_verified.md:156` 也写明"本轮不重构"。
2. **S4（`q0`/`q1` 退化 id）、S5（`read_state` 失败当成功）、S6（计时恒 40 秒无抖动）**
   —— lead 只确认了 S1/S2/S3 属实并要求本轮修这三条，S4~S6 未动。
3. **M1~M9 / L1~L7**（审计报告的中等与轻微问题）未动。
4. **英语课侧的验证**：本轮所有真机验证都在日语课（cid=2722）做。
   `AUDIT_crate_result.md` 的「我不确定的部分」第 7 条提醒英语课（cid=4393）
   账号密码失效，未能在英语课复验改动 1/3。**改动 1b/3/4/5 上线前建议在英语课补一次单节验证。**
5. **`docs/FIX_japanese_course.md` 需要加更正**：lead 已核实，那里面
   「14 节 crate 0→100 全部成功」是 `tools/repair_crate0.py`（命令行脚本）跑的，
   **不是 GUI**，文档措辞会让读者误以为 GUI 当年就能修。本轮修好 S1 之后 GUI 才真的能修。
   该文档不在我的改动授权范围内（只改 2 个源码文件 + selftest_jp），故未动。
6. **`tools/_exp_l2_scaled.py`** 是 lead 的实验脚本，未清理（不是我的授权范围）。

---

## 附录：三套自检完整输出

见交付消息中的完整贴出内容（`selftest_v46` 74 项、`audit_v464` 44 项、
`selftest_jp` 79 项，均已 `[EXIT=0]`）。
