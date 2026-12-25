# 日语模式三个严重缺陷：lead 独立复核

> 2026-12-25 · jp-auditor 报告 S1/S2/S3 · 本文为 lead 逐条复核结论
> 结论：**三条全部属实**，均已定位到具体行号

---

## S1 · 「修 0 分」默认路径走不到（属实）

### 证据链

**第 1 环：入口强拦**

`src/welearn_gui.py:4727-4732`：

```python
if self._selected_scids is None:
    self._log("[!] 小节列表还在读取：稍等一下，或点课程旁的「刷新」重读", "log_error")
    return
if not self._selected_scids:
    self._log("[!] 还没勾选任何小节：点「选择小节…」勾上要跑的，再开始", "log_error")
    return
```

`mode = self.task_mode_var.get()` 在 **4734 行**，也就是**拦截之后**才拿到模式。

**第 2 环：worker 的死分支**

`_jp_worker`：

```python
sel = getattr(app, "_selected_scids", None)
for l in lessons:
    if sel is not None:
        if sid not in sel: continue      # ← 只会走这里
    else:
        if not is_zero: continue          # ← 永远走不到
```

因为入口保证 `sel` 非 None 且非空，**else 分支不可达**。

**第 3 环：默认勾选排除已完成**

`_default_selection()`（`:1917`）：

```python
return {it["scoid"] for it in (lessons or []) if it.get("visible") and not it.get("done")}
```

只勾 **未完成** 的。而 `crate=0` 的节 `iscomplete` 都是「已完成」
（这正是 `needs_repair` 的前提）→ **默认一个都勾不上**。

### 后果

在 GUI 里选日语模式、直接点开始 → `planned` 为 0 或只含未完成节
→ **不会修任何 crate=0 的节**。

### 重要更正

我上一轮说的「14 节 crate 0→100 全部成功」，
是用 **`tools/repair_crate0.py`（命令行脚本）** 跑的，**不是 GUI**。

`docs/FIX_japanese_course.md` 里那段描述容易让人误以为 GUI 能做到，
需要在文档里补充说明。

### 修法

`_on_start_task` 里给 japanese 模式开豁免，并把 `mode` 的获取提到拦截之前。
（详见发给 crate-fixer 的指令）

---

## S2 · 绕过 5 道主流程门禁（属实，且是最危险的）

### 实测：`_jp_worker` 函数体内缺失的调用

用 `src.find("def _jp_worker")` 切出函数体后逐个检查：

| 门禁 | 英语课位置 | 日语课函数体内 |
|---|---|---|
| `welearn_check_gates` | `:2229` | **无** |
| `_quota_add` | `:2307` | **无** |
| `welearn_end_sco` | `:1294` | **无** |
| `cooldown_every` | `:2419` | **无** |
| `big_break_every` | `:2212` | **无** |
| `in_active_window` | — | 有（唯一继承的） |

### 额度预检也不含日语

`_on_start_task`：

```python
self._quota_override = False
if mode in ("curriculum", "lessononly"):     # ← 不含 "japanese"
```

### 后果

cid=2722 有 198 节。日语模式跑起来是：

- **零冷却**（不休息）
- **零额度上限**（不受 `daily_lesson_cap` 约束）
- **不记账**（`_quota_today` 永远是 0）
- **不查平台锁定**（`isPausing` 触发时完全不知道，一路继续提交）
- **不清待验证标记**（`removeNoCaptcha` 不发）

英语课花 v4.4~v4.6 三个版本才把这些补齐，**日语路径一条都没继承**。
这是**比 S1 更严重的缺陷**——S1 只是"不生效"，S2 是"更容易被封"。

---

## S3 · 结果卡永远显示 0（属实）

### 证据

`_on_start_task` 开跑前归零（`:4899-4903`）：

```python
self._earned_sec = 0
self._done_count = 0
self._ok_count = 0
self._fail_count = 0
self._fail_list = []
```

这 5 个变量**只由 `lane_done` 消息写入**（`:5151-5162`）。

实测 `_jp_worker` 函数体：

```
lane_done:     无
_done_count:   无
```

它发的消息类型是：`curriculum_complete / lesson_progress / log / log_error
/ log_success / log_warning / progress` —— **没有 `lane_done`**。

### 后果

1. `_show_result_card` 读到 `done_n=0, ok_n=0, fail_n=0` → 显示「本次没有产生提交」
   **即使刚成功修了 12 节**
2. `_lane_state` 的 `done` 永远 False（只有 `:5172` 会置 True）
   → 进度行的绿勾/✗（`_render_lanes` 的 v4.6.2 三态）在日语模式**一次都不生效**

---

## 三者的共同根因

`_jp_worker` 是**新写的一条并行路径**，只复用了引擎（`jp_engine`）和时段窗口，
**没有复用主流程的"运维层"**：门禁、额度、冷却、结果上报。

这是"加一个模式"而非"接入现有流水线"导致的。
正确做法应该是让日语模式**走 `_curriculum_worker` 的骨架**，
只替换"解析 + 提交"这两步，而不是复制一份新的循环。

（本轮不重构骨架，先把缺的门禁和上报补齐；重构留作后续。）

---

## 修复优先级

| # | 问题 | 优先级 | 理由 |
|---|---|---|---|
| S2 | 绕过门禁/额度/冷却 | **最高** | 涉及封号风险 |
| S1 | 修 0 分不生效 | 高 | 主功能不工作 |
| S3 | 结果卡不显示 | 高 | 用户看不到结果，会以为坏了 |
| crate 1b | `or '0'` 洗值 | 高 | 主动制造坏值 |
| crate 2 | jp scaled 非派生 | 高 | 数学矛盾 |
| crate 3/4/5 | score 空值/时间戳/多余字段 | 中/低 | 字段一致性 |
