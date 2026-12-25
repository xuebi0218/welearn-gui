# 「学习记录被回退」的底层原理（实证，非推测）

> ## ⚠️ 2026-12-25 重大更正：本文 §0 的核心推断被实测反驳
>
> 本文 §0 主张「`progress=1` + `scaled=900` + `interactions=[]` 三者按官方公式无解，
> 任何一次重算都会判异常」。**这条推断在 2026-12-25 被真实数据反驳**：
>
> cid=2482 现存 **8 节 `interactions=0` 但 `scaled=80~91`**、
> `completion=completed`、`progress=1`，`completetime` 是 12-21~12-22，
> **12-25 复核仍在，跨 4 个日切点没有被清**。
> 本次还现场抽查确认：`Warm-up > A` 就是 `scaled='87'` + `interactions=0`，一直保留着。
>
> 并且 `sco_main.js` / `lms.js` / `studycourse.html` 里
> **`interactions.length` 与 `scaled` 的对账代码为 0 行**。
>
> **结论：平台侧没有这条一致性校验（至少 4 天内没触发）。**
> §0 保留为【推】，但**不能作为「必须让 interactions 与 scaled 一致」的依据**。
> v4.5 据此把单节拉到 1800 秒（产量砍 2/3）——**那次改动的收益是负的**。
>
> 真正能证实的是：**提交过快（`startsco→setscoinfo` 间隔太短）会导致整个
> SCORM 包不落库但 `savescoinfo` 仍成功**（`PROTOCOL_FORENSICS §4.3`），
> 这才是 `crate=0` 的更可能成因。

---



> 版本：2026-12-21 · 对应 v4.6
> 证据分级：**【实】**= 本地有原始文件/实测数据可直接复核；**【推】**= 由【实】反推且能自洽解释现象；**【未证】**= 明确没拿到证据，不许当结论用。
> 一手材料：`tools/studycourse.html`（官方宿主页 276KB）、`tools/lms.js`（官方 LMS 实现 62KB）、`../sco_main.js`（官方课件引擎 377KB）、`docs/recon/score_*.json`（真实账号 199 行课时快照）、`docs/recon/scorebackup_*.json`（平台为 10 节回吐的 cmi 原文）。
>
> ⚠️ **这些一手材料不进仓库**（见 `.gitignore`：抓包/平台前端资源/真实账号快照属本地私有数据）。
> 所以本文里所有 `tools/studycourse.html:NNNN`、`docs/recon/*.json` 的行号与字段引用，
> 对没有本地抓包的人是**无法直接复核**的——这是刻意的取舍。
> 想自己补证：用浏览器开发者工具打开 `StudyCourse.aspx` 保存页面与其引用的 `lms.js`，
> 再对任一课时调 `action=startsco160928` / `action=getscoinfo_v7` 即可重现同样的字段。

---

## 0. 一句话结论

**打回不是"刷得不够久"，是"交上去的账本身自相矛盾"。**

平台存下来的记录里同时出现：`completion_status=completed`、`progress_measure=1`、`score.scaled=900`、`interactions=[]`（零条作答）。
**这四个字段在平台的计分逻辑里不可能同时成立**——进度和正确率都是从 `interactions` 逐项累加推出来的。任何按同一套逻辑重算一次的复核（T+1 批处理、教师导出、学期结算），都会把这节算成"数据异常"并作废。

---

## 1. 先纠正一个一直在误导改版的错误前提

### 1.1 `timelitsec=1800` 是**上限**，不是**必须达标**

【实】`tools/studycourse.html:1737`（官方原码，逐字）：

```js
timelimitsec = reData.timelitsec;
if (reData.timelitsec != 0 && reData.useSeconds >= reData.timelitsec) {
    endcaltime = true;      // ← 到了就"停表"，不是"到了才算完成"
}
```

【实】真实账号 199 行快照（`docs/recon/score_20261214_130433.json`）里，`已完成` 的 132 节学时分布：

| 指标 | 值 |
|---|---|
| 最小 | 1 秒 |
| 25 分位 | 27 秒 |
| 中位 | 134 秒 |
| 75 分位 | 716 秒 |
| 最大 | 1834 秒 |
| < 300 秒的节数 | 82 / 132 |

其中大量 1~2 分钟就标"已完成"的节，**在平台上稳稳待着，没有被打回**（本项目 12-13 → 12-15 两日复核：156/230 逐单元一致，零回退）。

**结论**：`docs/ANTICHEAT_RESEARCH.md` §3.1「单节必须 ≥480s / 推荐 600~900s，否则学时账目不符必被打回」这条**是错的**，v4.5 据此把单节拉到 1800 秒，代价是产量砍到 2/3，并没有解决打回。本条自本文件起作废。

### 1.2 学时也不是学分账，只是另一列数字

【实】`docs/recon/FINDINGS_v45.md` §5.3/§5.4 已实测：只发 `savescoinfo` → 学时涨了、完成没变；补 `setscoinfo` → 完成变绿。两笔账独立。
【实】同样 §1.2：声明 `session_time=300`、实际间隔 5 秒，服务端只给 5 秒 —— 学时由服务端墙钟决定，客户端填什么都无效。

所以"学时造假"这条根本不成立：**我们连造假的入口都没有**。真正能交错的只有"结构性字段"。

---

## 2. 决定性证据：我们交上去的记录，平台存的是一份不可能的账

### 2.1 平台回吐的 cmi 原文（【实】，`docs/recon/scorebackup_20261214_130721.json`）

```json
{"cmi": {
  "completion_status": "completed",     ← 说"学完了"
  "interactions": [],                   ← 但零条作答记录
  "progress_measure": "1",              ← 说"进度 100%"
  "score": {"scaled": "900", "raw": "100"},  ← 正确率 900%
  "session_time": "103", "total_time": "103",
  "mode": "normal"
}}
```

同一份快照里 9 行全是这个形状；`score_20261214_130433.json` 里 `crate="900"` 出现 **10 次**。

### 2.2 官方是怎么算 `progress_measure` 和 `score.scaled` 的（【实】，`../sco_main.js`）

反混淆后的关键函数（原样摘录）：

```js
e = _.reduce(L, function(e,t){ return t.isScored ? e + t.weighting : e }, 0);  // 应得总分（权重和）
r = _.reduce(L, function(e,t){ return t.isScored ? e + t.score     : e }, 0);  // 实得分
n = e > 0 ? Math.round(r / e * 100).toString() : "0";                          // ★ scaled = 正确率百分比
c = _.reduce(L, function(e,t){ return t.isCompleted ? e + 1 : e }, 0) / W;      // ★ 完成比例
s = (1 === c) ? "completed" : (c > 0 ? "incomplete" : ...);
R.scormInfo.progressMeasure = _.isInteger(c) ? c.toString() : c.toFixed(2);
R.scormInfo.score.scaled    = n;
R.scormInfo.completionStatus = s;
```

其中 `W = progressTotal` = 该课件里**未标 `noprogress` 的作答元素个数**：

```js
i.is("[noprogress]") || i.parents("[noprogress]").length > 0 || x++;   // x 即 progressTotal
e.data("progressTotal", x);
```

**两个硬结论**：
1. `progress_measure = 已完成元素数 / 元素总数`，**分母是课件的作答元素个数**，不是常数。
2. `score.scaled` 是 `Math.round(得分/权重和*100)`，**值域必然 0~100**，且每个元素都来自 `interactions` 里的一条记录。

→ 所以「`progress=1` + `scaled=900` + `interactions=[]`」在官方逻辑下**永远算不出来**。这不是"像不像人"的问题，是**方程组无解**。

### 2.3 为什么我们的 `interactions` 是空的

【实】`src/welearn_gui.py:1204` `parse_sco_questions()` 只认四种标签：
`<et-blank>`、`<et-tof>`、`<et-choice>`、`<et-select>`。

【实】官方认定的作答元素是 **21 种**（`../sco_main.js`，`w` 选择器，逐字）：

```
et-blank:not(et-multi-blank et-blank,et-tick-blank et-blank) | et-multi-blank | et-choice
| et-select | et-tof | et-recorder | et-follow-me | et-talk | et-score-table
| et-crossword:not([static]) | et-tick-list | et-matching | et-sort
| et-mindmap:not([static]) | et-writing | et-translate | et-tick-blank
| et-checking | et-camera:not(et-media et-camera) | et-media | et-multi-noinput
```

我们漏掉的 17 种里包含 **et-recorder（录音）、et-follow-me（跟读）、et-talk、et-writing（写作）、et-translate（翻译）**——正是"视听说"类课程里占比最大的模块。
解析到 0 题 → 传 `interactions: []` → 平台侧算出的 `c` 只能是 0、`scaled` 只能是 0，而我们却写死 `progress="1.00"`、`cstatus=completed`。

### 2.4 interaction 的 id 也是编的

【实】官方（`../sco_main.js`）：

```js
i.attr({"et-index": t+1}), S && (i.attr("id", "u" + e.attr("uuid") + "_" + t), k[t] = i.attr("id"))
...
R.interactionIds = angular.copy(i.data("interactionIds"));
```

→ 官方 interaction id 形如 **`u<课件元素uuid>_<序号>`**，uuid 由课程包自带。

【实】我们（`src/welearn_gui.py:1226`）：`'id': f'interaction_{i}'`。

→ 我们交的 id 在整个课程包里**不存在**。这是"凭空造记录"的直接痕迹，任何一条 id 与课程包对不上的记录都能被一眼筛出。

### 2.5 补充：哪一类课时"报 completed"是合法的

【实】官方 `../sco_main.js` 按 `type` 三类分派，并对 `no_interaction` **自己**强制置完成：

```js
R.isScored ? R.type = "objective"
           : (0 === R.interactionIds.length ? R.type = "no_interaction" : R.type = "subjective");

"no_interaction" !== R.type || R.isBrowseMode
  || "completed" === R.scormInfo.completionStatus && "1" === R.scormInfo.progressMeasure
  || (j = setTimeout(function(){ C(!0), n.commit() }, 3e3));
```

而 `C(e)` 就是"强制置完成"：

```js
function C(e){
  var t = Date.now().toString();
  e ? (n.set("cmi.progress_measure","1"), n.set("cmi.completion_status","completed"))
    : (n.set("cmi.progress_measure", R.scormInfo.progressMeasure),
       n.set("cmi.completion_status", R.scormInfo.completionStatus));
  "objective" === R.type && (n.set("cmi.score.raw",...), n.set("cmi.score.scaled",...));
  n.set("cci.submit_time", t);
}
```

**所以**：
- 纯阅读/视频课时（`no_interaction`）→ 平台 3 秒后自己标 `progress=1 + completed`，**这是原生行为**；
- 有 `et-checking` 的课时 → 100ms 后同样 `C(!0)`；
- `objective` 课时 → `progress` / `scaled` 必须由元素统计派生（§2.2）；
- `scaled` 只在 `objective` 时写入（`"objective"===R.type && n.set(...scaled...)`）——
  这也解释了为什么 `no_interaction` 课时的 `scaled` 就该是 0。

v4.6 据此分派：不再对所有课时一律写 `completed`，而是
`objective` 走派生、`no_interaction`/`et-checking` 走官方 `C(!0)` 语义、`subjective` 如实报。
自检也按类型分别判定，不会把合法的 `no_interaction` 误判成矛盾账。

---

## 3. 另外四处协议级不一致（都对着官方原码核过）

| # | 字段 | 官方 | 我们 | 依据 |
|---|---|---|---|---|
| 1 | `setscoinfo.isend` | **JS boolean** `isEndCommit`（`true`/`false`） | 字符串 `"False"`（且永远 False） | 【实】`studycourse.html:1787/1873/2683` |
| 2 | `setscoinfo`/`savescoinfo` 的 `tid` | 都带 `tid:-1` | `startsco` 有、另两个**没有** | 【实】`studycourse.html:2677/1849` vs `welearn_gui.py:942/950` |
| 3 | 离开 SCO | `EndSCO(true)` 里发 `action=removeNoCaptcha` | **一次都没发** | 【实】`studycourse.html:1899`；`grep removeNoCaptcha src/welearn_gui.py` = 0 |
| 4 | 时长单独上报 | 每轮心跳后另发 `action=updatecmitime`（带 total_time/session_time） | 只有 1 处，实际未用 | 【实】`studycourse.html:2009-2065`；`grep updatecmitime` = 1 |

第 2、3 条尤其值得注意：`removeNoCaptcha` 是官方**唯一**主动清"待人工验证"标记的入口。我们从不发它 → 那个标记只增不减，闸门只可能越攒越多。

---

## 4. 时序层：为什么偏偏是凌晨两点被打回

【实】客户两次判定：**2026-12-19 02:58**、**2026-12-21 02:19**。两次都在 02:00–03:00。

这一层没有后端源码可查，但三方独立材料口径一致：

- 兰州大学教务处《网络共享课程学习、考试说明》：进入学习/考试界面**全程开启 AI 智能异常行为检测**，「每次视频学习异常，均清除异常的视频学习记录」；并明文限制**每日任务点数量与学习时长**。
- 内蒙古民族大学《网络不良学习记录界定范围》第 5 条：「两次学习间隔时间过长…在结课前出现大量补课情况，进行**突击学习**」；第 9 条：「**频繁切换多个 IP 或切换多个设备、多设备同时观看**」；第 8 条：「**请求地址与刷课商 IP 相匹配**」。
- 超星平台：任务点**每日复核**，命中则该任务点判不通过、需重新自主学；不良记录**不清除**、长期留存。

→ 【推】平台的复核是**按天聚合**的：先落库（所以当天看起来正常），再对「同一账号当日完成密度 / 完成时刻分布 / 会话并发度 / 每节耗时分布 / 设备与 IP 一致性」做一次跨事件复算，命中就把当日（或该课程）的记录作废。这解释了「当天绿、隔天红」的时间差，也与两所学校的成文规则完全吻合。

**我们踩中的**：默认允许 3~6 路并行、无时段限制、单日上限 24 节且可一键解除、整晚连续跑。天亮前把几十节做完，正好落在"突击学习 + 深夜 + 高并发"三个条件的交集里。

---

## 5. 证据边界（不许含糊）

- 【未证】T+1 批处理的**具体规则与阈值**。后端不在可抓范围内，本文件所有"复算/聚合"表述都是**机制推断**，不是读到的规则条文。
- 【未证】"回退"到底是平台自动，还是教师/教务在后台操作。WE Learn 教师端**没有**"删除学习记录"按钮（NUIT 帮助文档已核），但校级管理员与平台运营侧有处置权，接口层看不到。
- 【实】我们**能**证明的是：我们自己交上去的字段互相矛盾（§2.1 的平台回吐原文）。这一条不需要任何后端知识就成立，且足以触发任何一致性校验。
- 【实】学时无法伪造（§1.2）。因此本版**不会**去动"压缩学时"这条路，那是死路。

---

## 6. 据以上结论定的 v4.6 改动

原则：**让交上去的账自洽**。不是"更像人"，是"算得出来"。

| # | 改什么 | 为什么（对应证据） |
|---|---|---|
| 1 | `parse_sco_questions()` 覆盖官方 21 种作答元素，并按 `uuid` 生成 `u{uuid}_{n}` 形式的 interaction id | §2.3、§2.4 |
| 2 | `progress_measure` 改为 `已完成元素/元素总数`；`completion_status` 由它派生（全完成才 completed，否则 incomplete） | §2.2 |
| 3 | `score.scaled` 恒为 0~100 的整数，且由 interactions 的 result 分布反算 | §2.2、§2.1（900 那次） |
| 4 | 无作答元素时（`startsco.configs.isscored=="false"`）走 `no_interaction` 合法路径，不再伪造 interactions，也不谎报 progress | §2.3、§2.5 |
| 5 | `isend` 改 boolean；`setscoinfo`/`savescoinfo` 补 `tid=-1` | §3 #1 #2 |
| 6 | 结束 SCO 时补发 `removeNoCaptcha`；心跳后补 `updatecmitime` | §3 #3 #4 |
| 7 | 默认时段窗口 08:00–23:00，窗外拒绝启动并说明原因；可显式关掉但会二次确认 | §4 |
| 8 | 交账前自检：回读 cmi，若 `progress` 与 `interactions` 条数矛盾则判失败并如实报错，不假装成功 | §2.1 |
| 9 | 作废"单节必须 1800s"的默认；单节时长回到真实做题量级（按 `timelitsec` 封顶而非当门槛） | §1.1 |
| 10 | 按官方 `type` 三类分派：`objective` 走派生，`no_interaction`/`et-checking` 走官方 `C(!0)`，`subjective` 如实报 | §2.5 |

**不做**的事：不去伪造 `latency`/`timestamp`（官方前端根本没有这两个字段，`grep` 命中 0）；不去冲高并发；不绕过 `isPausing`/`checkNoCaptcha`（这两道是显式封禁通道，硬闯只会加速处置）。
