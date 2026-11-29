# Welearn-Gui v4.2 代码审计报告

- 审计对象：`src/welearn_gui.py`（单文件 CustomTkinter）
- 审计快照：**3284 行 / 156329 B / mtime 2026-11-29 11:40:53**
- 快照 SHA256：`ECD6988DB0A0D9185C288988503D651EE731C3E2D32A21730CB25BC3A92224BF`
- 审计时间：2026-11-29 11:37 — 11:41（Asia/Shanghai）
- 方法：全文分段通读 + 关键路径逐行核对 + 与 `docs/AUDIT_v36.md` / `docs/RISK_ANALYSIS.md` / `docs/v4.0_notes.md` / `docs/v4.1_notes.md` 去重

> ⚠️ 审计期间源码正被 `tools/patch26.py`（版本号单源）、`patch27.py`（lane 级 Session 修复 + 单实例锁 + 配额账本）、`patch28.py`（结果卡重跑按钮 + 额度显示）连续改写，行号会漂。**本报告所有行号以上述 SHA256 快照为准**；若源码已再次变更，请按每条给出的「锚点文本」`grep` 定位（例如 `grep -n '"base": r.get' src/welearn_gui.py`）。
>
> 已确认在快照中**已被修掉、故不再列为缺陷**的项：`_time_one` 心跳/收尾误用 `app.session`（patch27 已改为 lane 私有 session）；版本号散落（patch26 已收敛到 `APP_VERSION`，行 54-55）；`_poll_queue` 无逐条保护（v3.6 blocker B3 已修，行 3060-3075 有 try/finally）。

---

## 0. 结论速览

| 等级 | 条数 | 编号 |
|------|------|------|
| blocker | 0 | — |
| high | 5 | T1、T3、D1、S1、E1 |
| medium | 15 | T5、S2、S3、S4、S5、S6、E2、E3、D2、D3、D4、R1、R3、B1、B2 |
| low | 14 | T4、E4、E5、E6、D5、D6、D7、R2、R4、R5、B3、B4、B5（含 2 条「待验证」注记） |

没有发现「一跑就崩/一用就错账」的 blocker：v3.6 的三个 blocker 与 v4.0/v4.1 的架构改动确实落地了。真正会伤到用户的是 **重入导致的并行任务**、**刷时长模式结束后界面卡在「运行中」**、**结果卡时长统计口径错误**、**多线程并发写配置/配额账本**、**响应编码未归一导致刷时长整节失败**。

---

## 一、线程与并发

### T1 · high · 允许重入：运行中再触发一次「开始」会起第二个 worker

- **位置**：`src/welearn_gui.py:2805`（`def _on_start_task`）、`src/welearn_gui.py:1731`（快捷键绑定）、`src/welearn_gui.py:2912`-`2933`（重入后的重置）、`src/welearn_gui.py:2951`、`src/welearn_gui.py:2957`（起线程）
- **现象**：任务运行中按 `Ctrl+Enter`，会再走一遍完整的 `_on_start_task()`：
  1. `2912: self.stop_requested = False` —— 把上一轮的停止请求**清掉**；
  2. `2914: self._done_count = 0`、`2913: self._earned_sec = 0` —— 统计归零；
  3. `2931-2933: self._lane_state.clear(); self._render_lanes()` —— 清空进度卡；
  4. `2951/2957` 再起一个 `thread_curriculum_execute` / `thread_time_execute`。
  结果：两个 worker 同时抢 `all_lessons`、同时提交答题与时长，`_lane_state` 被后一个覆盖，`_on_stop` 只能停掉「看到的那一份」，另一份跑到自然结束。
- **根因**：`_on_start_task` 只校验了 `selected_cid/uid`（`2806`），**没有 `if self.running: return`**；按钮被 `_set_running(True)` 置灰（`2724`），但 `1731` 的快捷键与 `3237` 的「↻ 重跑未完成的节」都直接调 `_on_start_task()`，绕过了按钮状态。
  注：`_retry_unfinished`（`3237`-`3250`）自己有 `if getattr(self, "running", False): return`，所以重跑按钮是安全的，**唯一入口就是 `Ctrl+Enter`**。
- **建议修法**：在函数入口加幂等守护，并把快捷键也纳入判断：

```python
def _on_start_task(self):
    if getattr(self, "running", False):          # 幂等：运行中直接忽略
        self._log("[!] 任务正在运行，忽略重复开始", "log_warning")
        return
    if not self.selected_cid or not self.uid:
        ...
```

```python
# 1731 行
self.root.bind("<Control-Return>",
               lambda _e: None if self.running else self._on_start_task())
```

补充：确认框 `messagebox.askyesno` 在 `running` 时会再次阻塞主线程，若任务已在跑，用户还可能在这个框里点两次「是」——加守护后一并消失。

---

### T2 · low · 克隆 Session 丢 Cookie 域信息，凭据被发往非目标站点

- **位置**：`src/welearn_gui.py:1644`-`1648`（`_clone_session`）、调用点 `1403`（curriculum lane）、`1476`（time lane）
- **现象**：`s.cookies.update(src.cookies.get_dict())` 只拷贝 `name→value`，`domain`/`path`/`secure` 全丢，requests 会把它们当作「无域 Cookie」，按默认策略附加到这个 Session 的**每一个**请求上。后果有三层：① `path` 限制失效——本该只发往 `/curriculum/...` 的票据会被发到 `/ajax/authCourse.aspx`、`/student/StudyCourse.aspx` 等所有路径；② `secure` 标记丢失，HTTP 端点（若平台有跳转）也会带上；③ 一旦将来有人复用这个克隆 Session 去请求第三方域（如检查更新、SSO 跳转），凭据会跟着外发。
- **根因**：`RequestsCookieJar.get_dict()` 是有损导出；`dict_from_cookiejar` 同理。
- **建议修法**：逐条拷贝并保留域/路径：

```python
for c in src.cookies:
    s.cookies.set(c.name, c.value,
                  domain=c.domain, path=c.path,
                  secure=c.secure, expires=c.expires)
```

（当前 lane 只请求 welearn 域，短期无实际危害，属于「架构上不该有的凭据扩散」，顺手修即可。）

---

### T3 · high · 配额账本在 4 条 lane 线程里并发写配置文件，无锁

- **位置**：`src/welearn_gui.py:1356`-`1365`（`_quota_add` 调用，位于 `process_one` 内、`stats_lock` 之外）、`1605`-`1615`（`_quota_add`）、`1627`-`1642`（`_save_config`）
- **现象**：每成功一节就 `_quota_add(app._config, lessons=1, seconds=r["learned_total"])`，内部 `_save_config()` 走 `tmp = CONFIG_PATH + ".tmp"` → `os.replace`。4 条 lane 线程各自调用：
  - 读-改-写 `cfg["daily_quota"]` 无锁 → 丢更新（4 路同时完成，账本只 +1）；
  - 同一个固定 tmp 文件名被多线程同时打开写 → 后写覆盖前写，甚至 `os.replace` 时源文件已被别人换走 → `FileNotFoundError`（被 `1613: except Exception: pass` 吞掉）；
  - 与 UI 线程的 `_save_prefs`（`1744` 附近写 `self._config["daily_cap"]` 后 `_save_config`）竞争 → 用户偏好被账本快照覆盖，或反之。
- **根因**：把「持久化配置」当成了线程安全的共享计数器；`_save_config` 只做了「防半写文件」，没做「防并发逻辑更新」。
- **建议修法**：模块级锁 + 内存累加、批次落盘：

```python
_cfg_lock = threading.Lock()

def _quota_add(cfg, lessons=0, seconds=0):
    with _cfg_lock:
        q = _quota_today(cfg)
        q["lessons"] += int(lessons)
        q["seconds"] += int(seconds)
        if cfg is not None:
            cfg["daily_quota"] = q
        return q
```

落盘改为运行结束（`curriculum_complete` 之前）在 worker 里 `with _cfg_lock: _save_config(app._config)` 一次；或 tmp 名带 pid+线程 id：`CONFIG_PATH + f".{os.getpid()}.{threading.get_ident()}.tmp"`。

---

### T4 · medium · 运行中拒绝关窗且无强制退出，卡在请求时用户只能杀进程

- **位置**：`src/welearn_gui.py:2959`-`2965`（`_on_close`）
- **现象**：`if self.running: log + return`，窗口关不掉。而 lane 线程是 `daemon=True`，真正卡住的点是 `welearn_curriculum_submit` 里的 `setscoinfo/savescoinfo`（每次 `timeout=15`，失败还会重试）与 `welearn_time_heartbeat`（`timeout=15`）。用户点了「停止」以后仍要等到当前请求超时才退出，最长可达数十秒；如果平台侧一直不回包，用户没有任何出口（任务管理器除外）。
- **根因**：把「避免半途丢时长」写成了硬阻塞，没有提供「二次点击=强退」的逃生门。
- **建议修法**：

```python
def _on_close(self):
    if self.running:
        if getattr(self, "_close_warned", False) and messagebox.askyesno(
                "强制退出", "任务仍在收尾，强退可能丢失本节时长。确定退出？"):
            self.stop_requested = True
            release_singleton()
            self.root.destroy()
            return
        self._close_warned = True
        self._log("[!] 任务运行中，请先点「停止」；再点关闭可强制退出", "log_warning")
        return
    release_singleton()
    self.root.destroy()
```

---

### T5 · low · 采集阶段与 lane 共用 `app.session`，`_clone_session` 只覆盖提交阶段

- **位置**：`src/welearn_gui.py:1255`（`_collect_lessons(app, ...)` 内部 `1216` 用 `app.session`）、`1460`（time 模式同样）、`1403`/`1476`（lane 才克隆）
- **现象**：采集是串行单线程，本身安全；但 T1 的重入一旦发生，两个采集线程会同时对同一个 `requests.Session` 发 `getlesson`，CookieJar 与连接池被并发改写。
- **根因**：同 T1 的根因（无重入守护）；`_clone_session` 的设计意图只覆盖了「并发跑课」，没覆盖「并发的两个 worker」。
- **建议修法**：修掉 T1 即可闭环；若还想加固，把 `_collect_lessons` 的第一行改成 `session = _clone_session(app.session)` 并在内部复用。

---

## 二、状态机（开始 / 停止 / 完成三态一致性）

### S1 · high · 刷时长结束后界面永远停在「运行中」，且没有结果卡

- **位置**：`src/welearn_gui.py:3171`-`3178`（`time_complete` 分支）、对比 `3129`-`3166`（curriculum 分支）、`2920`-`2921`（启动时置「运行中」）、`3207`-`3230`（`_show_result_card` 里才把 badge 改掉）
- **现象**：刷时长跑完，`time_complete` 只做了三件事：改 `task_stats_label`、写日志、`_set_running(False, "就绪")`。于是：
  - 顶部徽标 `prog_badge` 仍是 `2921` 设的「运行中」；
  - `task_progress_bar` / `prog_pct` 停在最后一帧（通常是 `n-1/n`，见 S3）；
  - 不调用 `_show_result_card`，用户看不到「本次入账多少 / 成功几节 / 失败在哪」；
  - `_tick_progress` 因为 `running=False` 停止自续期，但下一次启动会再挂一条（S2）。
- **根因**：v4.0 重做「总览卡 + 对账卡」时只接了刷课模式的完成分支，刷时长分支沿用了 v3.x 的三行收尾。
- **建议修法**：把 `time_complete` 补成与 `curriculum_complete` 同构：

```python
elif t == "time_complete":
    self.task_stats_label.configure(text=f"完成 | 错误: {msg['errors']} 个")
    if hasattr(self, "task_progress_bar"):
        self.task_progress_bar.set(1.0)
        self.prog_pct.configure(text="100%")
    self.task_progress_label.configure(
        text=("⏹ 已停止" if msg["stopped"] else "✅ 刷时长完成"), text_color="#27ae60")
    self._show_result_card(msg)          # 内部会置「已完成 / 已停止」并显示对账
    self._set_running(False, "就绪")
```

注意 `_show_result_card` 依赖 `_earned_sec/_ok_count/_fail_count/_fail_list`，刷时长路径目前**从不写这些字段**（`_time_worker` 里没有任何 `_ok_count` 更新），所以要么在 `time_complete` 消息里带上 `ok/fail/earned`，要么在 `_time_worker` 里补齐统计——否则结果卡会显示「0 节 · 本次没有产生提交」。

---

### S2 · medium · `_tick_progress` 重复注册，重入后 N 条定时链并存

- **位置**：`src/welearn_gui.py:1865`-`1872`（自续期）、`2925`（每次开始再挂一条）
- **现象**：`_tick_progress` 自己 `after(2000, self._tick_progress)`；`_on_start_task` 里又 `after(2000, self._tick_progress)`。正常节奏下前一条在 `running=False` 时自然断掉，所以单次运行看不出来；一旦发生 T1 的重入（或用户在 2 秒内点两次开始），第一条链还没判断到 `running` 就已被 `running=True` 覆盖 → 两条链永久并行，每 2 秒渲染两遍（叠加 R1 的开销）。
- **根因**：定时器没有句柄，无法取消；注册点分散在「启动」与「自续期」两处。
- **建议修法**：统一成单一拥有者：

```python
def _start_ticker(self):
    self._cancel_ticker()
    self._tick_id = self.root.after(2000, self._tick)

def _cancel_ticker(self):
    if getattr(self, "_tick_id", None):
        try: self.root.after_cancel(self._tick_id)
        except Exception: pass
        self._tick_id = None

def _tick(self):
    if not getattr(self, "running", False):
        self._tick_id = None
        return
    self._render_lanes()
    self._tick_id = self.root.after(2000, self._tick)
```

`_on_start_task` 调 `_start_ticker()`，`_set_running(False, ...)` 与 `_on_stop` 调 `_cancel_ticker()`。

---

### S3 · medium · `_task_total` 恒为 0，「待处理」永远是 0

- **位置**：`src/welearn_gui.py:2356`（`self._task_total = 0`，全文件唯一赋值）、`1761`（`waiting = max(0, _task_total - done - running)`）、`3134`-`3143`（`progress` 分支拿到 `total` 却没存）
- **现象**：状态行固定显示 `已完成 n · 进行中 m · 待处理 0`；`progress` 消息里明明带了 `total`，只用于进度条与 ETA。
- **根因**：v4.0 把「总览卡」改成按节数算进度时，新增了 `_task_total` 字段但没接到消息处理里。
- **建议修法**：`progress` 分支补一行 `self._task_total = int(total or 0)`（放在 `3135` 之后），并在 `_on_start_task` 的重置段（`2914` 附近）保留 `self._task_total = 0`。

---

### S4 · medium · 新一轮开始不清上一轮的 lane 行控件，界面残留旧「已完成/100%」

- **位置**：`src/welearn_gui.py:2931`-`2933`（只 `clear()` 字典）、`1777`-`1801`（`_ensure_lane_row` 只建不删）、`1804`-`1827`（`_render_lanes` 只遍历 `_lane_state` 里还存在的 lane）
- **现象**：上一轮 8 路跑完 → 8 个 `row` 控件留在 `lane_area` 里，全部「已完成 / 100%」；下一轮设 3 路 → `_lane_state` 只有 0/1/2，`_render_lanes` 只刷新这三行，**第 4~8 行的旧「已完成」原样留着**；同时 `1862-1863` 因为 `n_lane != 0` 不会显示占位提示。用户会以为还有 5 路在跑或已跑完。多轮之后控件还会一直累积（最多 8 行，泄漏有上界但不回收）。
- **根因**：`lane_rows` 被当作「缓存」，但生命周期是「每次运行一份」。
- **建议修法**：

```python
# 2931 行处
if hasattr(self, "_lane_state"):
    self._lane_state.clear()
if hasattr(self, "lane_rows"):
    for w in self.lane_rows.values():
        try:
            w["dot"].master.destroy()      # row 是这些控件的父
        except Exception:
            pass
    self.lane_rows.clear()
    self._render_lanes()
```

---

### S5 · medium · 点击「停止」后徽标不变，异常路径没有终态消息

- **位置**：`src/welearn_gui.py:2967`-`2974`（`_on_stop`）、`1440`-`1447`（`thread_time_execute` 的兜底）、`1232`-`1241`（`thread_curriculum_execute`）
- **现象**：`_on_stop` 只把停止键置灰、写日志，`prog_badge` 保持「运行中」。若 worker 在发出 `*_complete` 之前被异常打断，兜底会补一条 `time_complete`/`curriculum_complete`（好），但**如果异常发生在 `_collect_lessons` 之后、线程创建之前**（例如 `int(getattr(app,'curriculum_max_threads'))` 抛 `ValueError`），`except` 里打日志后仍会走到 `finally` 的 `task_finished`，`_set_running(False)` 生效，badge 却停在「运行中」——因为刷课模式的 badge 只在 `_show_result_card` 里改。
- **根因**：badge 的写点分散在「启动」和「结果卡」两处，停止与失败路径都没有覆盖。
- **建议修法**：`_set_running(False, ...)` 里统一兜底：

```python
if not running and hasattr(self, "prog_badge"):
    cur = self.prog_badge.cget("text")
    if cur == "运行中":
        self.prog_badge.configure(text="已停止" if self.stop_requested else "已完成",
                                  text_color=("#b45309", "#e0b070") if self.stop_requested
                                  else ("#0e7490", "#5bd3e3"))
```

---

### S6 · medium · 单元列表读取失败后，下拉框永久停在「加载中...」

- **位置**：`src/welearn_gui.py:1190`-`1200`（`thread_fetch_units`）、`2759`-`2768`（选中课程先写死「加载中...」）
- **现象**：`_on_course_selected` 立刻把 `unit_menu` 设成 `["加载中..."]` 并起线程；`thread_fetch_units` 失败分支只 `message_queue.put({"type": "log_error", ...})`，**不改回**菜单。用户看到的是一行永远加载中的下拉框，而 `_set_running(False)` 还会把它置回 `normal`，可以选中那个假值「加载中...」，随后 `_on_unit_selected` 找不到匹配项静默返回。
- **根因**：失败路径没有终态（对比 `thread_refresh_courses` 会重填课程菜单）。
- **建议修法**：`except` 分支里补

```python
app.message_queue.put({"type": "unit_failed", "text": str(e)})
# _handle_message:
elif t == "unit_failed":
    self.unit_menu.configure(values=["(读取失败，请点刷新重试)"])
    self.unit_menu.set("(读取失败，请点刷新重试)")
    self.unit_menu.configure(state="disabled")
```

---

## 三、异常处理

### E1 · high · `welearn_time_init` 用 `resp.text` 判中文并直接 `json.loads`，编码不对就整节失败

- **位置**：`src/welearn_gui.py:890`、`897`、`900`
- **现象**：

```python
890: if '学习数据不正确' in resp.text:
897:     if '学习数据不正确' in resp.text:
900: back = json.loads(resp.text)['comment']
```

  平台响应头常常不带 `charset`，requests 会按 RFC 2616 退化为 ISO-8859-1 解码，`resp.text` 里的中文变成乱码 → 第 890/897 行的判定**永远为假**（本该重新 `startsco160928` 的分支不执行），第 900 行 `json.loads` 抛 `JSONDecodeError` → `_time_one` 的 `except` 记「初始化学习数据失败」，本节直接跳过。v3.6 审计 M3 就是这个模式，**在 v4.x 重写后又回到代码里了**。
- **根因**：项目里已有 `_text(resp)`（`337`，显式按 `resp.content.decode('utf-8', errors='ignore')` 取文本），但这条路径没走。
- **建议修法**：

```python
body = _text(resp)
if '学习数据不正确' in body:
    ...
    body = _text(resp)
    if '学习数据不正确' in body:
        return None
try:
    back = json.loads(body)['comment']
except (ValueError, KeyError, TypeError) as e:
    return None          # 或返回 {"_err": f"响应解析失败: {e}"}，让上层打更准的日志
```

同时把 `900` 的 `['comment']` 换成 `.get('comment')` 并判空。

### E2 · medium · `iscomplete` 为 `null` 时 `"已" in None` 直接抛 TypeError（待验证）

- **位置**：`src/welearn_gui.py:1222`（`_collect_lessons`）、`1464`（`_time_worker` 统计已完成）
- **现象**：`done = ("已" in c.get('iscomplete', '')) and ("未" not in c.get('iscomplete', ''))`。`dict.get` 的默认值只在 **键不存在** 时生效；服务端返回 `"iscomplete": null` 时取到 `None`，`in` 操作抛 `TypeError: argument of type 'NoneType' is not iterable`，`_collect_lessons` 整体崩 → 采集阶段直接失败，用户只看到一条「任务异常终止」。
- **根因**：v3.6 的 H5「布尔/空值未归一」只修了 `_as_bool` 的使用点，这两处字符串包含判断没走归一化。
- **建议修法**：`s = str(c.get('iscomplete') or '')`，再判 `"已" in s`。
- **验证方式**：抓一次 `getlesson` 响应，检查是否有小节的 `iscomplete` 为 `null`：
  `grep -o '"iscomplete":[^,]*' tools/*.json`（或临时在 `1216` 后打印 `lessons[0]`）。若确认服务端恒返回字符串，本条降级为 low（健壮性）。

### E3 · medium · 闸门检测把网络异常当成「没有闸门」

- **位置**：`src/welearn_gui.py:915`-`950`（`welearn_check_gates`，两处 `except Exception: pass`）
- **现象**：`isPausing` 与 `checkNoCaptcha` 两段各自包 `try/except/pass`；请求超时、Cookie 失效、返回非 JSON 时全部被吞，函数继续往后走并返回 `(False, "")` → 主流程认为「平台没有拦」，直接开始提交。等真正被拦时表现为答题记录提交失败，日志里却看不到「闸门没查到」的原因。
- **根因**：把「字段不存在」（正常）与「请求失败」（异常）混在同一个静默分支里。
- **建议修法**：分别处理——解析成功但字段缺失 → 视为无闸门；请求/解析异常 → 返回 `(True, f"闸门检测失败：{e}")` 或至少 `log_warning` 后继续，让用户在日志里看到风险。

### E4 · low · `GradientBar._render` 整体 `except Exception: pass`，黑条无从排查

- **位置**：`src/welearn_gui.py:190`-`256`（末尾 `except Exception: pass`）
- **现象**：进度条渲染（PIL 逐像素 + `ImageTk.PhotoImage`）任何异常都被吞，控件静默保持上一次画面或空白；配合 R1 的高频调用，一旦出错就是「进度条不动」这种最难查的症状。
- **根因**：v4.1 为了避免 `_w` 属性冲突导致的崩溃，选择了最宽的兜底。
- **建议修法**：保留兜底，但至少 `print(..., file=sys.stderr)` 或写一个模块级 `_RENDER_ERRORS` 计数，首次出错时 log 一次（避免每帧刷屏）。

### E5 · low · `_quota_add` 吞掉保存失败，账本静默失效

- **位置**：`src/welearn_gui.py:1610`-`1614`
- **现象**：`try: cfg["daily_quota"]=q; _save_config(cfg)` / `except Exception: pass` → 磁盘满、配置被占用、`cfg` 为 `None` 时都无声失败；用户以为「今日已跑 N 节」在记账，实际每次开都是满额度，日上限形同不存在（并与 T3 的并发写叠加）。
- **建议修法**：失败时 `app.message_queue.put({"type":"log_warning","text":f"⚠ 额度记账失败：{e}，今日上限本次不生效"})`，或至少计数并在结果卡里提示。

### E6 · low（待验证）· 题目解析正则过严，属性顺序/引号一变就漏题

- **位置**：`src/welearn_gui.py:1088`（`r'<et-tof\s+key="([tf])"'`）、`1092`、`1096`（`key="([^"]*)"`）
- **现象**：`et-tof` 要求 `key` 紧跟标签名、值为单个小写 `t/f`；`et-choice`/`et-select` 只认双引号。模板若写成 `<et-tof id="1" key="T">`、`key='t'`、单引号属性，一律漏掉 → `questions=[]`，`interactions` 里没有题目信息，提交照常发出（v3.6 H3 的变种：不报错，只是少做题）。
- **验证方式**：`grep -o '<et-tof[^>]*>' tools/studycourse.html | head`，看真实属性顺序与大小写；或用一段真实模板跑 `parse_sco_questions()` 断言题目数 > 0。
- **建议修法**：`r'<et-tof\b[^>]*\bkey=["\']([tfTF])["\']'`，并对 `m.group(1).lower()` 归一；`et-choice/et-select` 同样放宽引号。

---

## 四、数据正确性

### D1 · high · `lane_done` 的 `base` 恒为 0，结果卡把「服务端累计时长」当成「本次入账」

- **位置**：`src/welearn_gui.py:715`-`717`（`welearn_curriculum_submit` 的 result 字典**没有 `base` 键**）、`1337`-`1338`（`"verified": r.get("verified"), "base": r.get("base", 0)`）、`3090`-`3092`（`gain = max(0, verified - base)`）、`3114`（`_earned_sec += gain`）、`3211`-`3215`（结果卡显示 `mm:ss` 与「平均 Xs/节」）
- **现象**：`verified` 是**回读到的该课时累计学习秒数**（服务端 `useSeconds`），`base` 本应是「本节开始前该课时的累计值」，但 result 字典里根本没这个字段 → 恒取默认值 0 → `gain == verified`。于是：
  - 一节原本已学 900s、本次补 200s，卡片会记 **1100s**；
  - 同一课时分两次跑，第二次又把历史时长加一遍 → 总量随重跑线性膨胀；
  - 「平均 Xs/节」与日志里逐节的 `回读 Ns` 对不上，用户据此判断「今天刷了多久」是错的。
  日志侧 `1367`-`1371` 用的是 `r["target"]`/`r["verified"]`，所以**日志正确、卡片错误**，更容易让人误判。
- **根因**：v3.9 加回读校验时，`welearn_curriculum_submit` 内部算出了 `base_total`（心跳里作为 `"base": base_total` 回传，见 `781`），却没有放进 return 的 result 字典；`lane_done` 与 `_handle_message` 两侧都按「有 base」写好了。
- **建议修法**：两行补齐（`700` 起的 result 构造处 + 赋值处）：

```python
result = {"way1": False, ..., "learned_total": 0, "base": 0, "capped": False}
...
result["base"] = base_total        # 与 781 行心跳用的同一个值
result["learned_total"] = max(0, (verified or 0) - base_total) if verified is not None else elapsed
```

并在 `_handle_message` 里把 `gain` 的来源改成 `msg.get("learned_total")`，`base` 只做兜底：

```python
gain = int(msg.get("learned_total") or 0)
if not gain and msg.get("verified") is not None:
    gain = max(0, int(msg["verified"]) - int(msg.get("base") or 0))
```

---

### D2 · medium · 学习时长与平台缺口的关系只处理了一半

- **位置**：`src/welearn_gui.py:1541`-`1549`（`_time_one`）
- **现象**：

```python
1542: deficit = max(0, req["timelitsec"] - req["use_seconds"])
1543: if deficit and deficit < learntime:
1544:     learntime = deficit      # 只需补齐差额，不空等
1545: if req["use_seconds"] >= req["timelitsec"]:
```

  只有当「缺口 < 用户设定」时才压缩到缺口；当「缺口 > 用户设定」（例如还差 1500s，用户只设 120s）时按 120s 学，学完这节仍不达标，但没有任何提示说明「本次只补了 8%，还要再来十几次」。另外 `1545` 达标就 `return`，此刻 CMi 里可能还有未 flush 的数据（前面已发心跳，问题不大，但这条早退路径没有 `log`，用户在日志里找不到「本节跳过」的原因）。
- **根因**：v3.6 的「按缺口补齐」只做了「别多学」，没做「别白学」。
- **建议修法**：

```python
if deficit:
    if deficit > learntime:
        app.message_queue.put({"type": "log_warning",
            "text": f'  本节还差 {deficit}s，本次只学 {learntime}s（约 {learntime*100//deficit}%），需再跑 { -(-deficit//learntime)} 次'})
    else:
        learntime = deficit
if req["use_seconds"] >= req["timelitsec"]:
    app.message_queue.put({"type": "log", "text": f'  本节已达平台要求 {req["timelitsec"]}s，跳过'})
    return
```

---

### D3 · medium · 收尾保存沿用 CMi 里的旧 `completion_status`

- **位置**：`src/welearn_gui.py:1570`-`1573`
- **现象**：`welearn_time_finalize(..., cmi.get('cstatus', 'completed'), ...)` —— `cmi` 是本节开始时 `welearn_time_init` 的返回值（`1529`）。若开跑时服务端状态是 `not_attempted`/`incomplete`，学满 1800s 后仍然把 `not_attempted` 写回去，平台侧「完成状态」不变，只有 `useSeconds` 增加；这对「刷时长」本身可接受，但会让「学时已满、状态仍是未开始」的课时在课程页显示异常，也会影响下一轮 `_collect_lessons` 的 `only_unfinished` 过滤。
- **根因**：收尾时没有根据实际进度重算状态。
- **建议修法**：达标就写 `completed`，未达标写 `incomplete`：

```python
cstatus = ("completed" if (init_total + elapsed) >= (req.get("timelitsec") or 0)
           else "incomplete")
```

（`req` 在 `1540` 已取到，作用域可用。）

---

### D4 · medium · 日配额账本按「每次成功」计数，重跑同一节课会重复扣额度

- **位置**：`src/welearn_gui.py:1356`-`1365`（`_quota_add(lessons=1, ...)`）、`1279`-`1296`（`daily_cap = _quota_left(...)`）
- **现象**：只要 `r["way1"] or r["way2"]` 为真就 `lessons += 1`。而「未达标再跑一次」是产品明确引导的行为（`1353`-`1355` 的日志就在劝用户再跑），于是同一节课跑 3 次扣 3 个额度；反过来，**被停止的节**（`1340`-`1350` 提前 return）不计账，`way1/way2` 全失败也不计账——额度消耗与实际「完成了几节」不是一回事，配额既可能过严也可能过松。
- **根因**：账本以「提交次数」为口径，而 UI 与确认框说的是「课时数」。
- **建议修法**：账本记 `scoids: []`（或 `{"done": {"<scoid>": true}}`），同一 scoid 只 +1：

```python
def _quota_add(cfg, scoid=None, seconds=0):
    q = _quota_today(cfg)
    seen = set(q.get("scoids") or [])
    if scoid is not None and str(scoid) in seen:
        q["seconds"] += int(seconds); ...
    else:
        q["lessons"] += 1
        seen.add(str(scoid))
```

---

### D5 · medium · 预设承诺的「每 N 节休息」与「日上限」在刷时长模式完全不生效

- **位置**：`src/welearn_gui.py:1451`-`1517`（`_time_worker`，全文无 `cooldown_every`/`daily_cap`/`_quota_left` 引用）、`2380`-`2390`（PRESETS 三种预设都带 `cooldown_every`）、`2438`-`2441`（预估文案承诺「另加每 N 节约 X~Y 分钟休息」）
- **现象**：刷课模式有 `1413`-`1417` 的冷却和 `1279` 的日上限；刷时长模式的 lane（`1475` 起）只做 `next_item()` 循环，既不休息也不查额度。用户在「时长与并发」里选的预设/上限对刷时长是装饰。
- **根因**：v4.0 把两种模式合并到同一套参数面板，但只在 curriculum worker 里实现了这两项。
- **建议修法**：把 `1413`-`1417` 的冷却逻辑抽成 `_maybe_cooldown(app, done_here, lane_id)` 供两个 worker 共用；`_time_worker` 开头照 `1279`-`1296` 加一段 `daily_cap` 截断（刷时长同样按节计账）。

---

### D6 · low · `_parse_hms` 只认 `HH:MM:SS`，`8:37` 回读静默为 None

- **位置**：`src/welearn_gui.py:647`-`652`
- **现象**：`_parse_hms("8:37")` → `None`；回读校验拿到 `None` 时按「无法确认」处理（日志里显示 `?`），用户会以为回读失败，实际是格式没覆盖。
- **建议修法**：按 `:` 分段，`len(parts)==2` 时按 `MM:SS` 解释；`len==1` 时按秒。

### D7 · low · `sco_requirements` 的 `review` 只比字符串，布尔 `true` 判为 False

- **位置**：`src/welearn_gui.py:672`（`out["review"] = (js.get("enableview") == "true")`）
- **现象**：平台若返回 `"enableview": true`（JSON 布尔），表达式为 `False`；该字段目前只用于日志/提示，影响面小。
- **建议修法**：`_as_bool(js.get("enableview"))`（`634` 已有该函数）。

### D8 · low · `generate_interactions` 的兜底答案恒为 B/A，只影响记录不影响判分

- **位置**：`src/welearn_gui.py:1102`-`1148`（选择题 fallback 取 `"B"`/`"A"`）
- **现象**：解析不到题目时仍然拼出 `interactions`，题型标记与答案都是猜的；平台的客观题判分只看提交内容，所以不会「答错扣分」，但这些伪造记录会出现在学习报告里（`RISK_ANALYSIS.md` 已把「客观题只能提交一次」列为平台侧限制）。
- **建议修法**：保持现状即可，但建议在日志里明确「本节未解析到题目，interactions 为占位」——现状是静默。

---

## 五、资源与性能

### R1 · medium · 每 2 秒对每路进度条做一次「动画 + 重设配色」，8 路时明显吃 CPU

- **位置**：`src/welearn_gui.py:1804`-`1835`（`_render_lanes`：`1820: w["bar"].set(pct/100.0)`、`1826/1830: w["bar"].set_colors(...)`）、`127`-`137`（`set()`）、`159`-`183`（`_animate_to`：14 帧 × 16ms）、`190`-`256`（每帧 PIL 逐像素 + 新建 `ImageTk.PhotoImage`）
- **现象**：`set()` 每次都启动 14 帧动画，每帧重建一张 `PhotoImage`；`set_colors()` 也会立刻重绘一次。8 路 × 每 2 秒 = 每秒约 56 次全量重绘，且每次分配新 Tk 图像对象（旧的靠 GC，Tk 侧句柄释放滞后）。这与 `docs/v4.1_notes.md` 第 3 条自己写的「别在每帧循环里调 `set_ticks()/set_colors()`」直接矛盾。
- **根因**：`_render_lanes` 是无条件全量刷新，没有「值没变就不画」的短路。
- **建议修法**：

```python
if abs(pct - int(st.get("_drawn_pct", -1))) >= 1:      # 变化 <1% 不重画
    w["bar"].set(pct / 100.0)
    st["_drawn_pct"] = pct
if st.get("_drawn_state") != state_key:                 # 颜色只在状态切换时设
    w["bar"].set_colors(colors_for(state_key))
    st["_drawn_state"] = state_key
```

另外把 `set()` 的 `animate` 在「非当前活跃 lane」上关掉（`animate=False`），只给正在跑的 lane 保留动画。

### R2 · low · 进度条动画没有 `destroy` 钩子，销毁控件时残留 `after`

- **位置**：`src/welearn_gui.py:159`-`183`（`_animate_to` 内部 `self._banim_job = self.after(16, _step)`，重入时会先 `after_cancel` 旧句柄）
- **现象**：句柄只在「下一次 `set()`」时被取消（`160`-`162`），**没有 `destroy` 覆写**。按 S4 的修法销毁行控件后，若动画尚未结束，`_step()` 会打到已销毁的 widget，抛 `TclError`（会被 `_render` 的宽 `except` 吞掉，但 stderr 会刷栈，且每次重建都要等到第一次 `set()` 才回收）。
- **建议修法**：加

```python
def destroy(self):
    try:
        if self._banim_job:
            self.after_cancel(self._banim_job)
            self._banim_job = None
    except Exception:
        pass
    super().destroy()
```

  与 S4 的 `row.destroy()` 一起改。

### R3 · medium · 「检查更新」在主线程同步发请求，且不比较版本

- **位置**：`src/welearn_gui.py:2994`-`3006`
- **现象**：`requests.get(..., timeout=10)` 直接在 Tk 回调里执行 → 无网/被墙时窗口冻结最多 10 秒（连「停止」都点不动）；拿到 `tag_name` 只写日志「最新版本: vX，当前: vY」，**不做比较、不提示升级**；`except` 一律输出「GitHub 仓库尚未设置」，把超时/限流/无 release 混为一谈。v3.6 的 M5 未落地。
- **建议修法**：丢进线程 + 队列；比较时用元组：

```python
def _ver(t): return tuple(int(x) for x in t.lstrip("v").split(".") if x.isdigit())
if _ver(latest) > _ver(APP_VERSION):
    self._log(f"发现新版本 {latest}（当前 {VERSION_TAG}）→ {url}", "log_success")
```

### R4 · low · `_save_config` 每节写一次盘（与 T3 同源）

- **位置**：`src/welearn_gui.py:1358`（每节）+ `1627`-`1642`（整份 JSON 落盘）
- **现象**：一次 24 节的运行 = 24 次 `open/write/replace`，机械盘上可见；配合 T3 的并发，还会互相覆盖。
- **建议修法**：内存累加，运行结束时落盘一次（与 T3 一并改）。

### R5 · low · 源码目录与打包清单里有多余资源

- **位置**：`src/nobi.png`、`src/mascot_classic.png`、`src/wave_0..3.png`、`src/ocr_results.json`（全文件零引用）；`tools/build.py:ASSETS` 仍带 `mascot_classic.png` 与 `banner.png`
- **现象**：exe 体积无谓增大（mascot_classic 约 50KB、banner 约 82KB），`ocr_results.json` 是调试残留（23KB），留在源码树里容易被误当输入。
- **建议修法**：删 `ocr_results.json` 与未引用 png；`ASSETS` 收敛到真正被 `_asset()` 引用的文件（`mascot.png`、`donate_qr.jpg`、`help_1..3.jpg`、`strip.png`、`banner.png` 按实际引用核对）。

---

## 六、打包与发布

### B1 · medium · `build.py` 只杀 `WelearnGUI.exe`，实际产物叫 `WelearnGUI-v4.2.exe`

- **位置**：`tools/build.py:74`（`exe_name = f"WelearnGUI-v{version}"`）、`tools/build.py:78`-`86`
- **现象**：`subprocess.run(["taskkill","/f","/im","WelearnGUI.exe"])` 杀不到正在运行的 `WelearnGUI-v4.2.exe`；紧接着的清理循环 `os.remove(dist/WelearnGUI*.exe)` 因文件被占用抛 `PermissionError`，被 `85-86` 的 `except OSError: pass` 吞掉；随后 PyInstaller `--noconfirm` 覆盖同名 exe → 报 `PermissionError` 并 `sys.exit(returncode)`，输出里只有 PyInstaller 的原始栈，用户不知道为什么失败。
- **建议修法**：

```python
for name in os.listdir(DIST) if os.path.isdir(DIST) else []:
    if name.lower().startswith("welearngui") and name.lower().endswith(".exe"):
        subprocess.run(["taskkill", "/f", "/im", name], capture_output=True)
        try:
            os.remove(os.path.join(DIST, name))
        except OSError as e:
            sys.exit(f"[build] 无法删除旧产物 {name}：{e}（请手动关闭后重试）")
```

### B2 · medium · 仓库里手写的 `WelearnGUI.spec` 与 `build.py` 双份漂移

- **位置**：`WelearnGUI.spec`（42 行，`name='WelearnGUI'`、无 `version=`、`upx=True`）vs `tools/build.py:93`-`109`（`--name WelearnGUI-v{ver}`、`--version-file`、`--hidden-import PIL.ImageTk`）
- **现象**：直接 `pyinstaller WelearnGUI.spec` 打出来的包名字不带版本、没有版本信息资源、还会 UPX 压缩（onefile + UPX 容易触发杀软误报）；另外构建过程会生成 `WelearnGUI-v4.2.spec` 并留在仓库根目录（当前未跟踪）。v3.6 的 M9 未落地。
- **建议修法**：删掉手写 spec（或改成 `build.py` 直接调用它，`--name/--version-file` 写进 spec），并把 `*.spec` 加入 `.gitignore`。

### B3 · low · zip 里声明的 `docs/v4.2_notes.md` 不存在，发布包静默缺说明

- **位置**：`tools/build.py:126`-`129`
- **现象**：`for doc in ("README.md", "docs/v4.2_notes.md")` + `if os.path.exists(p)` → 该文件目前不存在，静默跳过，`--zip` 出来的压缩包只有 exe 和 README，用户看不到本版更新点。
- **建议修法**：本次随审计补一份 `docs/v4.2_notes.md`（版本号单源、单实例锁、跨运行日配额、lane 级 Session 修复、结果卡重跑按钮），并把 `if exists` 改成 `else: print("[build] 警告：缺少", doc)`。

### B4 · low · 文件句柄与图标

- **位置**：`tools/build.py:30`（`open(SRC).read()`）、`90`-`91`（`open(vf,"w").write(...)`）、`93`-`109`（无 `--icon`）
- **现象**：两处 `open()` 未用 `with`，Windows 上句柄释放滞后；exe 使用 PyInstaller 默认图标。
- **建议修法**：改 `with open(...)`；如需图标，加 `--icon src/app.ico` 并纳入 `ASSETS` 校验。

### B5 · low · 文档与代码的版本叙述仍不一致

- **位置**：`CLAUDE.md`（声称主文件 2402 行、行号表停在 v3.6）、`src/welearn_gui.py:54`-`55`（`APP_VERSION="4.2"`）
- **现象**：版本号已经单源（好），但 `CLAUDE.md` 的行号速查表与「共 2402 行」严重过期（实际 3284 行），新人按表跳转会读到完全无关的代码；`docs/` 缺 `v4.2_notes.md`（见 B3）。
- **建议修法**：`tools/gen_index.py` 重跑一次并提交；把「共 N 行」改为从 AST 生成，避免手写。

---

## 七、待验证清单（不确定项，附验证方式）

| 编号 | 疑点 | 验证方式 |
|------|------|----------|
| E2 | `iscomplete` 是否可能为 `null` | 抓一次 `getlesson` 响应 `grep -o '"iscomplete":[^,]*'`；或临时在 `1216` 后打印 `lessons[0]` |
| E6 | `et-tof/et-choice` 真实属性顺序与引号 | `grep -o '<et-tof[^>]*>' tools/studycourse.html \| head -5`；用真实片段跑 `parse_sco_questions()` 断言非空 |
| E1 | 平台响应是否带 `charset` | `curl -I` 或抓包看 `Content-Type`；若无 charset，本条升级为必然触发 |
| D3 | `cstatus` 旧值是否真的影响课程页/下一轮过滤 | 一次实测：对 `not_attempted` 的课时跑满时长，看 `getscoinfo_v7` 返回的 `completion_status` |
| R1 | 8 路时的实际 CPU 占用 | 8 路跑 5 分钟，任务管理器看 python 进程 CPU；对比把 `set()` 加 1% 短路后的值 |

---

## 八、建议优先修的 5 条

1. **T1 · high —— `_on_start_task` 加重入守护**
   一行 `if self.running: return` + 快捷键判断，能同时消掉「双 worker 并发提交」「`stop_requested` 被重置」「统计归零」「进度卡被清空」四个连带症状。改造成本最低、收益最大。

2. **S1 · high —— 刷时长补终态（badge + 进度条 + 结果卡）**
   目前刷时长跑完界面永久显示「运行中」，用户会以为没结束而反复点停止/关窗（进而触发 T4）。这是最容易收到用户投诉的一条。

3. **D1 · high —— 把 `base` 补进 result 字典，修正 `_earned_sec` 口径**
   结果卡是用户判断「今天刷了多少」的唯一依据，现在的数字是「服务端累计时长」，重跑会重复累加。补 `result["base"]` 与 `learned_total` 两处赋值即可。

4. **T3 · high —— 配额/配置写入加锁并改为批次落盘**
   4 条 lane 线程每节 `_save_config`，既丢账本又可能覆盖用户偏好；锁 + 结束时落盘一次，顺带解决 R4。

5. **S4 · medium —— 新一轮开始销毁旧 lane 行**
   残留的「已完成 100%」会直接误导用户判断进度；修法只有 6 行（含 R2 的 `after_cancel`）。

> 次优先：E1（`resp.text` → `_text()`，决定刷时长是否整节失败）、S3（`_task_total` 一行）、D5（刷时长不吃冷却/日上限，涉及用户对「安全档」的信任）。

---

## 九、最严重的两条（总结）

**第一条是 T1 ——「开始」可以重入。** `_on_start_task`（`2805`）只检查课程/单元是否选中，没有 `if self.running: return`；`Ctrl+Enter` 的绑定（`1731`）直接调用它，绕过了按钮置灰。运行中再按一次，会把 `stop_requested` 重置为 `False`、把 `_done_count/_earned_sec` 归零、清空 `_lane_state`，然后再起一个 worker 线程——两个 worker 同时对同一批课时发答题与心跳提交，而「停止」只能停住其中一份，另一份会跑到自然结束。对平台来说这是「同一账号短时间双份提交」，对用户来说是「点了停止却还在跑」。

**第二条是 S1 + D1 的组合 —— 刷时长模式的收尾是空的，而刷课模式的结果卡数字是错的。** `time_complete`（`3171`-`3178`）只改了一行统计文字就 `_set_running(False)`，既不把 `prog_badge` 从「运行中」改掉，也不收尾进度条、不弹对账卡，界面永远停在「运行中」；与此同时，刷课的 `lane_done`（`1338`）用 `r.get("base", 0)` 去减一个根本不存在的字段（result 字典 `715`-`717` 里没有 `base`），`base` 恒为 0，于是 `gain` 等于「该课时在服务端的累计学习秒数」，结果卡的「本次入账 / 平均每节」会随重跑不断膨胀——日志里的逐节回读是对的，卡片上的汇总却是错的，这种「两处数字打架」比单纯少报更难被发现。
