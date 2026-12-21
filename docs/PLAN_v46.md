# v4.6 实施计划（据 ROOTCAUSE_rollback.md 的证据）

> 前置：`docs/ROOTCAUSE_rollback.md` 已给出两条【实】结论 + 一条【推】结论。
> 本计划只做**让账自洽**的事，不做"更高明的伪造"。
> 约束（来自记忆与 CLAUDE.md）：只改 `src/welearn_gui.py`；不主动 commit；打包前 `taskkill WelearnGUI.exe`。

---

## P0 —— 账必须算得出来（直接对应 §2.1 那份不可能的 cmi）

### P0-1 `parse_sco_questions()` 扩到官方 21 种作答元素
- 现状：只认 `et-blank / et-tof / et-choice / et-select`（4 种），视听说课的 recorder/follow-me/talk/writing/translate 全部漏掉 → interactions 空。
- 目标：按 `sco_main.js` 的 `w` 选择器逐一解析；每种元素取它的 `uuid` 与正确答案属性（`key`/`g`/`notscored` 等）。
- 验收：任取一节视听说 SCO，解析出的元素数 > 0；`_count` 与之一致。

### P0-2 interaction id 用课程包的 uuid
- 官方格式：`u{uuid}_{et-index}`（`et-index` 从 1 起，`uuid` 是 `<et-item uuid="...">`）。
- 改 `generate_interactions()`：`id` 由元素 uuid 生成，不再用 `interaction_{i}`。
- 验收：交上去的 id 全部能在该 SCO 模板 HTML 里找到对应 uuid。

### P0-3 `progress_measure` / `completion_status` 由元素统计派生
- `progress = 已完成元素数 / 元素总数`；整数就写整数，否则保留 2 位（对齐 `_.isInteger(c) ? c : c.toFixed(2)`）。
- `c = 1` → `completed`；`0 < c < 1` → `incomplete`；`c = 0` → `not_attempted`。
- 禁止再写死 `progress="1.00"` + `completed`。

### P0-4 `score.scaled` 收进 0~100 且与 interactions 自洽
- `scaled = round(得分 / 权重和 * 100)`，`raw` 同步。
- 对 `notscored` 元素不计入分母（对齐 `t.isScored ? ... : e`）。
- 验收：`crate=900` 这种值不可能再出现。

### P0-5 无作答元素的合法路径
- `startsco.configs.isscored == "false"` 或解析到 0 个元素 → 走 `no_interaction`：
  - `interactions` 保持 `[]`（这是**真实**情况，不是伪造）
  - `progress` 由"是否看完/停留够时长"决定，不硬报 1
  - 若确实无法判定进度，就**如实提交本 SCO 未完成**，并在日志里写明原因
- 目标：宁可少一节绿灯，也不交一份算不出来的账。

### P0-6 提交后自检（交账校验）
- 回读 `getscoinfo_v7`，比对：`interactions 条数`、`progress`、`score.scaled`。
- 若 `progress==1` 但 `interactions` 条数 < 该 SCO 元素数 → 判 `selfcheck=fail`，日志明确写"账对不上"，**不计入成功**。
- 连续 3 节自检失败 → 自动停手并提示（说明解析层失效，继续跑只会批量造废记录）。

---

## P1 —— 协议字段对齐官方（低成本、纯正确性）

| 项 | 改动 | 位置 |
|---|---|---|
| `isend` | `"False"` → `json` boolean `false`，结束时 `true` | `welearn_curriculum_submit` / `welearn_time_finalize` |
| `tid` | `setscoinfo` / `savescoinfo160928` 补 `tid=-1` | 同上 |
| `removeNoCaptcha` | 每节收尾发一次；停止任务时也发 | 新增 `welearn_end_sco()` |
| `updatecmitime` | 每轮心跳后补一次（官方就是两条并行） | `welearn_heartbeat_full` 之后 |

验收：抓包对比官方 `studycourse.html` 的请求体，字段名/取值类型一一对上。

---

## P2 —— 时序层（对应 §4 的凌晨两点）

- **时段窗口**：默认 08:00–23:00；窗外点开始 → 弹窗说明"凌晨集中完成是明确异常特征"，可选"仍要现在跑"。
- **单日上限**：保留 24 节，但**去掉一键解除**的默认出口（改成明确的风险确认）。
- **并发默认**：3 → **2**；>4 路保留警告。
- **单节时长**：作废"必须 1800s"；把 `timelitsec` 当**上限**（到点停表），默认 180~420 秒。
- **跨天分摊提示**：估算里直接写"按当前节奏需 N 天"，不再暗示一晚跑完。

---

## P3 —— 文档与公告

- `docs/ANTICHEAT_RESEARCH.md` §3.1 的「≥480s 必须达标」标注**已作废**并指向本文件。
- 新增 `docs/v4.6_announcement.txt`（对比基线 = v4.5.0，上一次发布的能跑通版本）。
- `docs/RISK_ANALYSIS.md` 顶部加一行指向 ROOTCAUSE。

---

## 验收清单

1. `python tools/selftest_v46.py` —— 逻辑自检（不联网）：
   - 21 种元素解析用例（含视听说真题片段）
   - uuid → interaction id 生成
   - progress/scaled 派生与官方公式对照
   - `crate` 越界不再可能
   - 无作答元素时走 no_interaction 分支
2. `python src/welearn_gui.py` 起得来，界面不乱。
3. 真机跑 1 节（若可用账号）：日志出现 `自检✓`，回读 `interactions` 条数 = 元素数。
4. `taskkill /f /im WelearnGUI.exe` 后 PyInstaller 打包，`dist/WelearnGUI.exe` 更新。

---

## 不做什么（写清以避免下一轮重复讨论）

- 不伪造 `latency` / `timestamp`：官方前端 `grep` 命中 0，伪造反而制造"有字段但平台从不产生"的痕迹。
- 不把并发开到 6~8：同 IP 关联风险线性上升，且 §4 第 9 条明文把"多设备同时观看"列为不良记录。
- 不硬闯 `isPausing` / `checkNoCaptcha`：前者是"锁 N 分钟/今日已锁"的显式封禁，闯一次只会加重。
