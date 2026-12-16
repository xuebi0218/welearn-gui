# 计划 · v4.6.0「做题留痕」（答题记录）

> 状态：**暂缓**（2026-12-15 用户决定：现在不做，以后可能做）
> 基线版本：v4.5.0（commit `7bfbe69`）
> 关联文档：[ANTICHEAT_RESEARCH.md](ANTICHEAT_RESEARCH.md)、[PROTOCOL_FORENSICS.md](PROTOCOL_FORENSICS.md)、[FAQ_blank_record.md](FAQ_blank_record.md)

---

## 1. 需求（用户原话）

> 「现在只能刷完成度和时长，但是没有做题留痕，这个功能能做的吗，会牺牲什么吗，理解我的想法需求，给个答复或者计划」

要的是**第三条记录**：平台「学习记录 / 答题记录」里能点开看到每一道题的作答（选了哪个、对还是错、正确率多少），而不只是「已完成 + 时长在涨、答题明细为空」。

---

## 2. 现状（只读取证，2026-12-15）

| 环节 | 现状 | 位置 |
|---|---|---|
| 解析题目 | 已能从课件 HTML 的 `<et-blank>` / `<et-tof>` / `<et-choice>` / `<et-select>` 抽出题目与正确答案 | `src/welearn_gui.py:1158` `parse_sco_questions()` |
| 生成作答 | 已能按正确率随机生成 `cmi.interactions` 与 `[INTERACTIONINFO]` 串 | `src/welearn_gui.py:1195` `generate_interactions()` |
| 拼载荷 | `setscoinfo` 的 data 已带 interactions；有 `interactions_info` 才追加 `[INTERACTIONINFO]` | `src/welearn_gui.py:939`、`:942` |
| 完成/进度 | 另一个请求 `savescoinfo160928` 只带完成状态、进度、crate | `src/welearn_gui.py:950` |
| 平台实际返回 | 已提交的 10 节 `cmi_json` 里 **`"interactions": []`** | `docs/recon/scorebackup_20261214_130721.json` |

### 为什么没留痕：三个可能（待 P0 实测排除）

1. **没抽出题** —— `scoAddr` 拿到的模板页没有 `<et-*>` 标签（题目在子页面 / 动态加载）。解析出 0 题 → 从 v3.6 起空就不拼 `[INTERACTIONINFO]` → 静默无记录。
2. **提交被拒** —— `setscoinfo` 回「学习数据不正确」时整个包（含答题记录）不落库，但 `savescoinfo` 仍把「已完成」写进去：`FAQ_blank_record.md` 里的「状态写了、记录丢了」。
3. **这节本来没题** —— 纯视频 / 阅读类小节没有客观题，平台本就没有记录可留。

### 平台侧已知约束（来自取证文档）

- 答题记录只认 `[INTERACTIONINFO]` 后半段：`0[]false[]false[]<response>[]correct$$1[]...`（`PROTOCOL_FORENSICS.md:663-698`、`:679`）。
- `startsco` → `setscoinfo` 间隔≈0 会被判「学习数据不正确」拒收整包；实测 **35s 稳定通过**（`PROTOCOL_FORENSICS.md:352-371`、`ANTICHEAT_RESEARCH.md:47` E11）。
- `interactions` 条数应与实际题量一致；`crate` 应与 `result` 分布自洽（100% 最扎眼，建议 75~92%）（`ANTICHEAT_RESEARCH.md:133-138`）。
- `interactions.latency` 由服务端按会话时间折算，客户端伪造无效（`ANTICHEAT_RESEARCH.md:154` E16）。
- 同一 SCO 的客观题平台只收一次，交错了不可逆（`FAQ_blank_record.md`「没法避免的边界」）。

---

## 3. 会牺牲什么（五笔账）

| 牺牲 | 具体影响 |
|---|---|
| **速度** | 留痕要真实间隔与像样的会话时长，每节需 **1~3 分钟**；与「只刷课 30~45 秒/节」不能兼得 |
| **作答要像人** | 现错题写 `wrong_answer_i`、选择题直接改 `B/A`，填空一眼假 → 要改成拼错、少字母、空白等可信写法；correct/wrong 比例要与 crate 对齐 |
| **不可逆** | 同一 SCO 只收一次，提交错改不回来；已完成的 79/139 节基本补不上 |
| **有些节强求不了** | 无客观题的小节怎么刷都不会有答题明细 |
| **抽检面变大** | 多一份可逐题点开的记录：作答分布、时长、正确率、时间戳都要对得上；**学时仍由服务端计时，留痕替代不了学时** |

---

## 4. 计划（v4.6.0，先验证再改）

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P0 实测**（只读） | 挑一节**未完成、有题**的小节：走一次 `scoAddr`（`welearn_gui.py:1109`）看模板 HTML 有无 `<et-*>`、几题；再走 `getscoinfo_v7` 看平台回的 interactions 结构 | 能判定是「解析器问题」还是「提交被拒」 |
| **P1 解析补齐** | 若题目在子页面 / 动态加载，补对应请求与解析；每节日志写「解析到 N 题」 | 目标小节题数 > 0 |
| **P2 作答生成改造** | 错题答案改可信写法；`result` 的 correct/wrong 比例与 `crate` 对齐；`notscored` 保持 `neutral`；interactions 的 id 用题号 | 分布与 crate 一致，错题不穿帮 |
| **P3 提交闭环** | `setscoinfo` 带 interactions → 提交后回读确认条数 → 失败重试一次并如实报错；无题小节不拼空串 | 平台学习记录里能点开看到作答 |
| **P4 GUI 与回归** | 高级设置加「提交答题记录（做题留痕）」开关，模式说明跟着改；`selftest` 补用例 | 自检通过；先拿 1 节真实小节验证成功后再放开 |

---

## 5. 待用户拍板的 3 个点（开工前问）

1. **留痕形态**：A. 学习记录里每题有作答、对错混合、像真做过（推荐）；B. 只要正确率那列对得上，明细条数无所谓；C. 错题还要带订正记录。
2. **用不用时间换**：留痕的节每节 **1~3 分钟**（推荐）；还是保留 30~45 秒、只对少量节开留痕。
3. **已完成的 79 节**：只给未完成的节留痕（推荐，稳妥）；还是先拿 1 节试补交，看平台收不收。

---

## 6. 参考位置速查

- 提交主流程：`src/welearn_gui.py:786` `welearn_curriculum_submit()`
- 取题目入口：`src/welearn_gui.py:1109` `welearn_get_sco_addr()` → `:1140` `_fetch_sco_template()`
- 题目解析：`src/welearn_gui.py:1158` `parse_sco_questions()`
- 作答生成：`src/welearn_gui.py:1195` `generate_interactions()`
- 载荷与两个请求：`src/welearn_gui.py:894-960`
- 回读校验：`src/welearn_gui.py:764` `welearn_verify_learntime()`、`:960-970`
