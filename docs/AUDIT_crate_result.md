# crate / scaled 字段审计报告

> 独立审计 · 2026-12-25 · 审计员 crate-auditor
> 只读审计，未改动任何代码。所有数字均由审计员独立重算，未复用 `AUDIT_BRIEF_crate.md` 或 lead 的统计。

---

## 结论摘要（先给答案）

**总判断：用户的原始分析方向是对的。lead 的结论对了一半——"方向对"这半句对，"数据依据错 / 空≠真人纯阅读"这半句错，因为归因变量选错了。**

> 说明：审计期间 lead 陆续产出两份文档——`AUDIT_crate_lead_findings.md`（含 12-25 13:09 真机实测）与 `AUDIT_crate_ab_test.md`（A/B/C/D 四组对照实验）。本报告均已纳入并独立复核。**两份文档各有真贡献，也各有一处层级/变量选错的推断**，详见 Q4 的"重要限定"一节。核心结论未被推翻，但"这个问题有多严重"的判断需要按数据层分开说。

| # | 结论 | 判定 |
|---|---|---|
| Q1 | 官方前端对 `no_interaction` / `subjective` **绝不写** `cmi.score.scaled`。`C(e)` 里该写入被 `"objective"===R.type` 严格短路。 | **用户对** |
| Q2 | `crate` 来自 `API_1484_11.GetValue('cmi.score.scaled')`；未设置时该 API 返回**空字符串**，于是请求里就是 `crate=`（空参），**不是 `"0"`**。 | **用户对** |
| Q3 | `crate=''` 的 34 行**全部**是纯阅读/背诵类节（`Text`/`Reading 1`/`Reading 2`/`Words & Expressions`/`Word List`/`Chinese Wisdom`），**零例外**。真正的判别变量是**内容类型**，不是 `use_seconds`。lead 用 `use_seconds` 反驳，变量选错，结论不成立。 | **lead 错** |
| Q4 | 对纯阅读节，平台**不会**产生 `scaled="0"`（它产生空）。我们显式传 `"0"` **原则上**留下了平台不会有的字段值。**但必须区分两层**：列表页（L1）上两者都显示"无"，看不出差别（A/B 实验已证）；cmi 数据体（L2）里是否保留了 `"0"`，**尚未在纯阅读节上实测**（verbatim 只在有题节上验过）。 | **用户对（代码层）/ lead 对（L1 观测）/ L2 差异待一个实验定案** |
| Q5 | 另有 4 类"平台不会这么写"的值：`score.raw="0"`、`score.min`/`max`、`timestamp`、`cci.submit_time`（格式错，官方是毫秒时间戳）。`interactions: []` 和 `success_status:"unknown"` **反而是平台原生默认值，没问题**。 | **部分对（比用户说的更多）** |
| Q6 | `jp_engine.py` 有同类问题，而且**更严重**：它连 `scaled` 与 `interactions` 的一致性都不保证，`scaled` 是"目标值"而非派生值。 | **用户对** |

**最重要的一条新证据**（lead 漏掉的）：全表 199 行里，`use_seconds>=600` 且已完成的只有 29 节，其中 `crate` 为空的**仅 1 节**——而那一节恰好就是纯阅读节 `Reading & Interacting > Text`（`use_seconds=1080`，即 18 分钟；平台列表页 `learntime` 记的是 `00:21:33`，两个时钟不同源）。

**这一条同时否掉了 lead 的"空=没学过"和"真人做完纯阅读节→平台记空没有数据支持"两个说法。** 理由：该节 `use_seconds=1080` 明确证明**平台给它记了 18 分钟学时**，"没学过"不成立；而它的内容类型（纯阅读 `Text`）与另外 33 个空 crate 完全一致，说明空 crate 是**内容类型的函数**，不是学时的函数。

**并且，这 34 个空值不可能是我们造的**【实】：审计员逐条核对本工具**全部**三个写 `crate` 的提交路径，**没有任何一条会发出空 `crate`**：

| 路径 | 代码 | `crate` 取值 |
|---|---|---|
| 刷课（objective） | `welearn_gui.py:1121` `scaled_val = istats["scaled"]` | `str(0~100 整数)`，来自 `generate_interactions` 派生 |
| 刷课（no_interaction / subjective） | `:1126`、`:1131` `scaled_val = "0"` | 字面 `"0"` |
| 仅刷时长 | `:2805` `_crate = cmi.get('crate') or '0'`，再 `:2809` `_clamp(int(float(_crate)),0,100)` | **空值被 `or '0'` 转成 `"0"`**；再夹到 0~100 |

第三条尤其关键：即便平台读回的是空串，`:2805` 的 `or '0'` 也会把它变成 `"0"` 发出去。**三条路径全部无法发出空 `crate`。**

所以"空"这个值只可能源自平台侧。这比"猜测是真人做的"更硬——**无论谁做的，空值都来自平台**。

⚠️ 顺带指出一个由此暴露的**现存缺陷**：`:2805` 的 `or '0'` 会把平台的空值"洗成" `"0"`。所以「仅刷时长」对纯阅读节重刷一次，就会把原本空着的 `crate` **写成 `"0"`**——这正好制造出用户担心的那种"平台不会有的值"。**这条路径比刷课路径更值得优先修。**

---

## Q1 · 官方对 `no_interaction` / `subjective` 会不会写 `cmi.score.scaled`？

**结论：不会。绝对不会。**

**证据 1 — 写入被类型短路**【实】

`../sco_main.js` 第 7 行（单行压缩，`function C(e)` 位于第 557 列，第 2 处出现；第 6 行那个 `C(e)` 是同名不同义的解释器函数，勿混淆）：

```js
function C(e){
  var t=Date.now().toString();
  e ? (n.set("cmi.progress_measure","1"), n.set("cmi.completion_status","completed"))
    : (n.set("cmi.progress_measure",R.scormInfo.progressMeasure),
       n.set("cmi.completion_status",R.scormInfo.completionStatus)),
  "objective"===R.type && (n.set("cmi.score.raw",R.scormInfo.score.raw),
                           n.set("cmi.score.scaled",R.scormInfo.score.scaled)),
  n.set("cci.submit_time",t),
  R.lastSubmitTime=t
}
```

`score.raw` 与 `score.scaled` 两行都被 `"objective"===R.type &&` 保护。类型不是 `objective` 时，这两行**根本不会执行**。`C(e)` 是唯一的强制完成入口，`no_interaction` 走的正是它（`C(!0)`）。

**证据 2 — `R.type` 的判定与 `isscored` 属性强绑定**【实】

同文件第 7 行：

```js
R.isScored?R.type="objective":0===R.interactionIds.length?R.type="no_interaction":R.type="subjective"
```

```js
R.isScored=angular.isDefined(i.attr("isscored"))
```

`i` 是 `<et-item>` 元素。**没有 `isscored` 属性 → `R.isScored=false` → 类型必然不是 `objective` → `scaled` 永不写入。**

项目自己已实测：`src/welearn_gui.py:1072-1075` 注释记录「实测 cid=2415 全 139 节，`et-item` 开标签一律是裸 `<et-item>`」。若该实测成立，则 `cid=2415` 这类课件里**连 objective 分支都不存在**，全部节都不写 scaled。

**证据 3 — 全文只有 2 处 `n.set("cmi.score.scaled"...)`**【实】

审计员遍历 `sco_main.js` 全部 `n.set(` 调用，`cmi.*` 与 `cci.*` 的写入点只有 9 处：

```
cci.retry_count
cmi.progress_measure      ×2（C(e) 的两个分支）
cmi.completion_status     ×2
cmi.score.raw             ×1  ← 在 objective 短路内
cmi.score.scaled          ×1  ← 在 objective 短路内
cci.submit_time           ×1
```

**`cmi.score.scaled` 全文件只有这 1 处写入，且被类型短路。** 不存在别的写入路径。

**证据等级：【实】**（原文逐字可复核）

> ⚠️ 顺带纠正 brief 的一处措辞：brief 写「官方对 no_interaction / subjective **根本不 set** `cmi.score.scaled`」——这句话对，但它引用的 `C(e)` 片段漏掉了 `"objective"===R.type&&` 这个前缀的语境，看起来像"无条件 set 了 progress 和 completion"。实际 `C(e)` 的前两个 set 是无条件的，只有 score 两行是有条件的。这个区别正是本审计的核心。

---

## Q2 · `savescoinfo160928` 的 `crate` 参数从哪来、空字符串会怎样？

**结论：来自 `GetValue('cmi.score.scaled')`。未设置时该 API 返回 `""`，请求变成 `crate=`（空参），服务端收到空字符串。**

**证据 1 — `EndSCO` 里 crate 的来源**【实】

`tools/studycourse.html:895-968`，第 903 行与第 910 行：

```js
var crate = 0;                                   // :903  ← 仅作初值
...
try {
    progress = API_1484_11.GetValue('cmi.progress_measure');   // :909
    crate    = API_1484_11.GetValue('cmi.score.scaled');       // :910
    status   = API_1484_11.GetValue('cmi.success_status');     // :911
    cstatus  = API_1484_11.GetValue('cmi.completion_status');  // :912
    trycount = API_1484_11.GetValue('cci.retry_count');        // :913
} catch (ex) { }
```

第 903 行的 `var crate = 0` 是**死初值**：只要 `try` 不抛异常，第 910 行无条件覆盖它。所以"官方默认传 0"是错的——它传的是 `GetValue` 的返回值。

**证据 2 — `GetValue` 对未设置字段返回空字符串**【实】

`tools/lms.js:147` 起：

```js
GetValue: function (parm) {
    if (this.comState == "Not Initialized") { this.errcode = 122; return ""; }
    if (this.comState == "Terminated")      { this.errcode = 123; return ""; }
    if (!this.networkstate)                 { this.errcode = 6011; return ""; }
    try {
        switch (parm) { ... default:
            var ret = GetJsonVal(parm, this.data, this); ...
```

`lms.js` 的 `GetJsonVal` 尾部（`obj = eval("data." + str)` 之后）：

```js
catch (e) { obj = undefined; }

if (obj == undefined) {
    lms.errcode = 401;
    return "";          // ← 未设置的字段一律返回空字符串
}
lms.errcode = 0;
return obj;
```

**证据 3 — 空字符串拼进 URL 的实际结果**【实】

`studycourse.html:925-926`：

```js
data: "action=savescoinfo160928&cid=" + courseid + "&scoid=" + scoid
    + "&uid=" + userid + "&progress=" + progress + "&crate=" + crate + "&tid=-1"
    + "&status=" + status + "&cstatus=" + cstatus + "&trycount=" + trycount
    + "&endcaltime=" + endcaltime + "&nocache=" + Math.random(),
```

JS 字符串拼接中 `"" + x` 不产生 `"undefined"` 也不产生 `"0"`。`crate=""` → 请求体里就是 `&crate=&tid=-1`，即**参数存在但值为空**。

**证据 4 — 平台确实会把空 crate 存下来**【实】

`docs/recon/score_20261214_130433.json` 有 101 行 `crate=""`（其中已完成 34 行）。`welearn_time_init()`（`src/welearn_gui.py:1303`）读的就是 `cmi.get('score',{}).get('scaled','')`，读出空串说明**平台侧 `cmi.score.scaled` 就是空**，不是读取失败。

**证据 5 — 真机实测：平台接受空值**【实】（引自 `AUDIT_crate_lead_findings.md:77-86`，审计员未复跑）

lead 用日语课账号（cid=2722）纯阅读节「课文1」实测（`startsco.configs.isscored = false`）：

```
setscoinfo  (score.scaled="")  →  {"ret":0,"info":"true","lasttime":"2026/12/25 13:09:22"}
savescoinfo (crate="")         →  {"ret":0,"seconds":0,"isAutoCommit":"true"}
回读                            →  crate='无'  iscomplete=已完成  学时=00:03:38
```

**这条实测闭合了 Q2 的最后一环**：空值不只"官方会这么传"，而且"平台会接受并存成空"。它把 Q2 从【推】提升到【实】。

**同时纠正 lead 文档的一处代码引用错误**：`AUDIT_crate_lead_findings.md:73` 写「`GetValue`：`catch (ex) { this.errcode = 301; return ""; }`」——**该片段在 `tools/lms.js` 中不存在**。实际的空值返回有两条路径，都在别处：

```js
// lms.js:147 GetValue 头部，三个前置检查
if (this.comState == "Not Initialized") { this.errcode = 122; return ""; }
if (this.comState == "Terminated")      { this.errcode = 123; return ""; }
if (!this.networkstate)                 { this.errcode = 6011; return ""; }
// lms.js GetJsonVal 尾部
if (obj == undefined) { lms.errcode = 401; return ""; }
```

真正的机制是 **`errcode = 401` + `GetJsonVal` 的 `obj == undefined` 分支**，不是 301，也不是 `catch`。结论不变（返回空串），但引用需更正——这正是"不要采信转述、要自己读原文"的例子。

**结论：官方对纯阅读节传 `crate=`（空），我们传 `crate=0`。这是两种不同的值。**

**证据等级：【实】**（代码与真机实测双证）

---

## Q3 · `crate` 空的 34 行与 `crate=0` 的 9 行，分别是什么情况？

**结论：`crate` 空 ⇔ 纯阅读节（100% 相关，零例外）。`crate=0` ⇔ 有作答元素的节被判成 0。判别变量是内容类型，不是 `use_seconds`。**

### 审计员自己的分组统计（全部重算）

**A. 按内容类型切分（199 行全表，用叶子节名判定）**

| 叶子节名 | completed / empty | completed / zero | completed / scored | completed / >100 | 未完成 |
|---|---|---|---|---|---|
| `Words & Expressions` | **6** | 0 | 0 | 0 | 0 |
| `Text` | **6** | 0 | 0 | 0 | 0 |
| `Reading 1` | **6** | 0 | 0 | 0 | 0 |
| `Reading 2` | **6** | 0 | 0 | 0 | 0 |
| `Word List` | **5** | 0 | 0 | 0 | 1（incomplete） |
| `Chinese Wisdom: Quotes` | **4** | 0 | 1 | 0 | 0 |
| `Chinese Wisdom: Poem` | **1** | 0 | 0 | 0 | 0 |
| **小计（纯阅读类）** | **34** | **0** | **1** | **0** | 1 |
| `Task 1..8` | **0** | 5 | 51 | 4 | 25 |
| `Opener` | 0 | 2 | 3 | 0 | 1 |
| `Theme Exploration` | 0 | 1 | 2 | 1 | 2 |
| `Translation` | 0 | 1 | 1 | 1 | 3 |
| `Comprehension Check` / `Language Quiz` / `Self Test` / `Viewing & Listening` / `Writing` / `Speaking` / `Reading Aloud` / `Cultivating Core Values` | 0 | 0 | 21 | 4 | 35 |
| **小计（含作答元素）** | **0** | **9** | **78** | **10** | 66 |

> 校验：34 + 1（`Chinese Wisdom: Quotes` 的 82 分）+ 1（incomplete 的 `Word List`）= 36 行纯阅读类；
> 9 + 78 + 10 + 66 = 163 行含作答元素类；36 + 163 = **199**，与总行数闭合。

**决定性观察：34 个空 `crate` 全部落在纯阅读类；9 个 `crate=0` 全部落在有作答元素类。两个集合不相交，且各自与内容类型 100% 对齐。**

其中 `Chinese Wisdom: Quotes` 有 1 节是 `82` 而不是空——因为那一节带了可计分的引文填空元素，属于"有作答元素"的变体。这恰好证明因果链是**元素存在与否**，不是"节名"。

**B. `use_seconds` 不能作为判别变量（lead 的核心错误）**

| crate 状态 | 行数 | `use_seconds==0` 的行数 | 占比 | `use_seconds` 中位数 |
|---|---|---|---|---|
| 空 | 34 | 32 | 94% | 0 |
| `"0"` | 9 | 8 | 89% | 0 |
| 普通分值（80~100 等） | 79 | **23** | **29%** | 180 |
| `>100`（`900`） | 10 | 0 | 0% | 97 |

**关键：79 个"有正常分值"的节里也有 23 行 `use_seconds=0`。** 如果 `use_seconds=0` 能证明"没学过"，那这 23 行"学过了但没计学时"就无法解释。反过来说，`use_seconds` 在这份数据里**完全无法区分空 crate 与非空 crate**——两组都有大量 0。

`use_seconds` 来自 `startsco` 返回的 `total_time`（`src/welearn_gui.py:1302`、`tools/probe_score.py:65`），它是**服务端墙钟累计值**；`FINDINGS_v45.md:187` 已实测记录"`useSeconds` 有延迟，三次心跳后立即 `startsco` 仍返回 0"。**一个已知有延迟的字段被用来做存在性判断，方法上不成立。**

**C. lead 引用的"唯一反例"恰恰是正面证据**

lead 说：「学满 ≥600s 且已完成的 34 行里，`crate` 基本都有值，只有 1 行空」。审计员重算：

```
use_seconds>=600 且 completed：29 行（不是 34 行）
其中 crate 为空：1 行
```

那 1 行是：

```
use=1080s  learntime=00:21:33  progress=1  crate=''
B3U2 Conspicuous Consumption > Reading & Interacting > Text
```

**这是一节纯阅读的 `Text`，学了 21 分 33 秒，平台存的是空 crate。**
这正是"真人做完纯阅读节 → 平台记空"的直接实证。lead 把这唯一的反例当成"不足以支持"，但它的内容类型与另外 33 个空 crate 完全一致，**是机制的证据，不是噪声**。

同组里另一个 ≥600s 的纯阅读节 `Chinese Wisdom: Quotes`（1200s）有 `crate=82`，因为带计分元素。两者对照，机制清晰。

**D. `crate=0` 的 9 行是什么**

9 行全部有作答元素，且 `progress="1"` + `cstatus=completed`：

```
use=0    lt=00:00:41  B3U3 > Reading & Interacting > Understanding the Text > ...
use=0    lt=00:00:46  同上
use=0    lt=00:00:27  B3U4 > Warming Up > Theme Exploration
use=0    lt=00:00:53  B3U4 > Warming Up > Opener
use=0    lt=00:03:35  B3U4 > ... > Understanding the Text > Task ...
use=0    lt=00:00:46  B3U4 > ... > Understanding the Text > Task ...
use=0    lt=00:01:13  B3U4 > ... > Translation
use=60   lt=00:02:40  B3U5 > Warming Up > Opener
use=0    lt=00:00:27  B3U5 > ... > Understanding the Text > Task 1
```

学时 27~215 秒、`progress=1`、`crate=0`。这是**"有题但一分没得"**的形状。项目自己的文档已把它归因为 v4.6.x 之前的判型 bug（`src/welearn_gui.py:1990-1992`、`REFLECT_crate0_recovery.md:12`）。审计员不推翻该归因，但指出：**它属于"有作答元素却被写成 0"，与"纯阅读节写成 0"是两个不同缺陷**，修复路径也不同。

**E. 为什么这 34 行可以确定不是我们刷出来的（净化检验）**【实】

这一条决定了 Q3 的结论能否成立。检验：官方 `T()` 的 `progress_measure` 由 `c.isInteger() ? c.toString() : c.toFixed(2)` 产生，**整数永远不带小数位**。v4.5 及更早硬编码 `progress_str = "1.00"`（`git show 44a1ca3:src/welearn_gui.py:838`），留下 `"1.00"` 这个平台不会产生的指纹。

| `progress` 取值 | 行数 | `crate` 为空的行数 | 归属判定 |
|---|---|---|---|
| `"1.00"` | 22 | **0** | v4.5 产物（自己刷的） |
| `"1"` | 110 | **34** | 平台原生形态 |
| `"0"` | 67 | 67 | 未开始 |

**34 行空 crate 的 `progress` 全部是 `"1"`，没有一行是 `"1.00"`。** 因此它们不是 v4.5 那套硬编码逻辑的产物。同时它们的节名 100% 是纯阅读类（表 A），`crate` 值 100% 为空。

**结论：这 34 行是平台在这些纯阅读节上自己写出的空 crate，不是我们造的。** 排除掉"我们历史产物污染"这个替代解释后，"空 crate ⇔ 纯阅读节"的对应关系成立。

**证据等级：分组与数值【实】；"空 crate 由元素缺失导致"的因果链【推】（基于 34/34 + 30/30 的双向全覆盖 + 排除历史产物污染，但未做真机 A/B 对照实验）；若需升级为【实】，最快路径是找一节从未被本工具碰过的纯阅读节，用官方网页真人在线完成，然后回读——这在 `AUDIT_crate_lead_findings.md:77-86` 的日语课实测中已间接做到（`crate='无'`）。**

---

## Q4 · `score.scaled = "0"` 平台自己会不会产生？

**结论：对纯阅读节不会。对"有计分元素但全错"的节，理论上会产生。**

**官方 `scaled` 的唯一算法**【实】——`../sco_main.js` 第 7 行 `function T()`：

```js
e = _.reduce(L, function(e,t){ return t.isScored ? e + t.weighting : e }, 0);  // 权重和
r = _.reduce(L, function(e,t){ return t.isScored ? e + t.score     : e }, 0);  // 实得分
n = e > 0 ? Math.round(r / e * 100).toString() : "0";                          // ← scaled
```

分三种情形：

| 情形 | `weight_sum` (e) | 官方 `scaled` | 说明 |
|---|---|---|---|
| 纯阅读，无计分元素 | 0 | `"0"`（`e>0` 为 false 走 `"0"`） | **算出来是 "0"，但永远不会被写出**——因为 `T()` 的结果只在 `C(e)` 的 `objective` 短路内才 set |
| 有计分元素，全错 | >0 | `"0"` | 会写出。这是"真 0 分" |
| 有计分元素，部分对 | >0 | `"0"~"100"` 整数 | 正常 |

**所以 `"0"` 这个值的产生条件是 `R.type === "objective"`。** 而 `R.type==="objective"` 需要 `<et-item isscored>` 属性存在。纯阅读节的 `<et-item>` 没有该属性（且项目实测 cid=2415 全节都没有），因此：

> **对纯阅读节，平台不会产生 `scaled="0"`，只会产生 `scaled=""`（从未被 set，保持 `defaultData` 的空初值）。**

**旁证：`lms.js` 的 `defaultData`**【实】

```js
var defaultData = '{"cmi":{...,"score":{"scaled":"","raw":""},...}}';
```

平台数据体的 `score.scaled` 初值是 `""`，不是 `"0"`。一个从未被 `C(e)` 写入的字段，留在平台侧就是 `""`。

**对照真实数据**：34 行 `crate=''`（平台原生空）与 9 行 `crate='0'`（有题但 0 分）在快照里是两个独立集合，也印证 `"0"` 不是"没写"的默认值，而是"明确写了 0"。

### ⚠️ Q4 的重要限定：必须区分两个数据层（这是本审计最关键的技术区分）

审计期间出现了第三份文档 `docs/AUDIT_crate_lead_findings.md` / `AUDIT_crate_ab_test.md`，其中 A/B 实验报告"给纯阅读节传 `crate="0"`，平台显示 `'无'`，与传空串完全一样，所以传 0 不留痕迹"。**这个结论看似推翻 Q4，但它测的是另一层。**

两个独立的读取层：

| 层 | 接口 | 字段 | 纯阅读节的实际取值 |
|---|---|---|---|
| **L1 列表页** | `scoLeaves` | `info[].crate` | `'无'` / `'-'`（平台 UI 的占位符） |
| **L2 cmi 数据体** | `getscoinfo_v7` → `comment.cmi.score.scaled` | `score.scaled` | **`""`（空串）** |

**证据：两个层的值域完全不同**【实】

- 快照 `score_20261214_130433.json` 的 `crate` 来自 **L2**（`tools/probe_score.py:63` → `W.welearn_time_init` → `cmi.score.scaled`）。它的值域是 `['', '0', '17', '22', ..., '900']`——**全是数字或空串，从未出现 `'无'` 或 `'-'`**（审计员核对：`'无'` 0 行，`'-'` 0 行，`''` 101 行）。
- A/B 文档的 `crate` 来自 **L1**（`src/jp_engine.py:377-391` `read_state` → `scoLeaves` → `info[].crate`），值域是 `'无'` / `'-'` / 数字。文档第 61 行的分布 `{'无':162, '-':22, '100':14}` 就是 L1 的形态。

**这两层由服务端分别维护，collapse 行为不同**：L1 是展示层，`isscored=false` 时统一渲染成"无"；L2 是 SCORM 数据体，**原样保存你提交的 `score.scaled`**。

**决定性证据：L2 原样保存我们提交的值**【实】

`docs/recon/scorebackup_20261214_130721.json` 是平台回吐的 L2 cmi 原文（`tools/fix_score.py:120` `get_cmi()` 取回后存档）。10 条全部是 `score.scaled="900"`, `raw="100"`, `interactions=[]`。

审计员把它们的 scoid 与快照里 `crate='900'` 的 10 行做集合比对：

```
snapshot crate=900 scoids: ['m-3-1-1','m-3-1-5','m-3-1-6','m-3-1-10','m-3-1-18',
                            'm-3-1-20','m-3-1-21','m-3-1-23','m-3-1-32','m-3-1-33']
scorebackup scoids       : 完全相同的 10 个
identical set? True
```

**10/10 完全重合。** 我们提交了 `scaled="900"`，L2 就存 `"900"`——即使 `900` 是官方公式不可能产生的值、即使 `interactions` 是空的。

**所以 A/B 实验的"传 0 和传空一样"只对 L1 成立，对 L2 不成立。** 而 Q4 问的是"字段值"，指向 L2。

**修正后的结论**：

1. **L2（字段值层面）：我们传 `"0"` 确实留下了平台不会产生的值。** 官方对该情形传 `""`（`GetValue` 返回空串 → `crate=`），`defaultData` 初值也是 `""`。用户的分析在这一层**成立**。
2. **L1（列表显示层面）：传 `"0"` 与传 `""` 显示都是"无"，无差别。** A/B 实验在这一层**成立**，且它证明了"改这个不会影响用户在列表页看到什么"。
3. **两层的共同结论**：这是一次**低风险的正确性修正**，不是"消除痕迹"的高危修复。用户原文说"留下看起来像全错的痕迹"——**"痕迹"这个词在 L1 上不成立**（列表不显示 0），在 L2 上成立（数据体里存着 0 而非空）。

> **审计员对两份 lead 文档的评价**：`AUDIT_crate_ab_test.md` 的实验设计（A/B/C/D 四组）本身是好的，D 组"`isscored=true` 时原样存 900"更是揭示了 L2 的 verbatim 特性。但它在第 3 节用 L1 的观测否掉了关于 L2 的判断，属于**跨层推断**。这个错误和它自己要纠正的"用 use_seconds 判断内容类型"是同一类：**变量/层级选错**。

**这个缺口可以用一个实验一次性封死**【未证 → 可验】

A/B 文档的 C 组（`isscored=false` + 传 `900`）声称"不记"——但**它只读了 L1**（文档全文未提及 `scoLeaves` / `getscoinfo` / `read_state`，第 2 节措辞是"平台列表显示"）。缺的那一步是：

```
对同一节（isscored=false 的纯阅读节）：
  1. setscoinfo 带 score.scaled="0"  → 用 getscoinfo_v7 读 comment.cmi.score.scaled
  2. setscoinfo 带 score.scaled=""   → 再用 getscoinfo_v7 读 comment.cmi.score.scaled
  判定：若第 1 步读出 "0"、第 2 步读出 ""，则分层成立、Q4 成立；
        若两步都读出 ""，则 L2 也会 collapse，Q4 需要降级为【未成立】。
```

`tools/fix_score.py:44-50` 的 `submit_cmi()` 与 `:120` 的 `get_cmi()` 已经具备跑这个实验的全部代码，只是从没在 `isscored=false` 的节上跑过。

**在这个实验跑完之前，Q4 的"L2 不 collapse"应视为【推】而非【实】。** 我的依据是 `scorebackup` 里 10/10 的 900 被原样保存——但那 10 节都是**有作答元素**的节（`Understanding the Text` / `Reading Aloud` / `Theme Exploration` 等），不是 `isscored=false` 的纯阅读节。**严格说，verbatim 保存只在 isscored=true 的节上被证实过。**

**证据等级：L2 原样保存【实】（仅限 isscored=true 的节，scorebackup 与快照 10/10 重合）；L1 与 L2 分层【实】（值域互斥，`'无'` 在 L2 快照中 0 次出现）；"纯阅读节官方产生空"【实】（`C(e)` 短路 + `defaultData` 空初值）；**"纯阅读节传 0 后 L2 仍存 0"【推】**（同源于 verbatim 特性，但未在该类节上实测）；"平台是否因 L2 值异常而判定"【未证】。**

---

## Q5 · 系统性检查：还有哪些字段是"平台不会这么写"的？

审计员把 `welearn_gui.py:1142-1171` 的 `data_obj` 与官方 `defaultData` + `C(e)` + `T()` 逐字段对照。

| 字段 | 我们传的（`welearn_gui.py`） | 官方行为 | 判定 |
|---|---|---|---|
| `cmi.score.scaled` | `scaled_val`，no_interaction/subjective 分支恒 `"0"`（:1126/:1131，写入 :1150） | 仅 objective 写；否则保持 `""` | ❌ **平台不会这么写**（Q1/Q4 已证） |
| `cmi.score.raw` | `istats["raw"]`；无元素时 `"0"`（:1106、:1150） | 同样只在 objective 短路内写（`C(e)`）；`defaultData` 初值 `""` | ❌ **同一处短路，同样问题**。纯阅读节我们传 `raw="0"`，平台会是 `""` |
| `cmi.score.min` / `max` | `"0"` / `"100"`（:1150） | **`sco_main.js` 全文 0 次出现 `score.min`/`score.max`；`defaultData` 里也没有** | ❌ **纯自造字段**。平台前端从不产生 |
| `cmi.interactions` | 无元素时 `[]`（:1103、:1145） | `defaultData` 明文 `"interactions":[]` | ✅ **正常**，与平台默认一致。**但**对"有元素却解析成 0 条"的节传 `[]` 才是异常——这是 v4.6.5 的 `unsupported_sco` 守卫在处理的问题 |
| `cmi.progress_measure` | `"1"` / `"0"` / `f"{ratio:.2f}"`（:1139 上游） | `i = _.isInteger(c) ? c.toString() : c.toFixed(2)` | ✅ **格式正确**（整数不带小数位）。⚠️ 但**历史残留**：快照里有 22 行 `progress="1.00"`，官方永不会产生 `"1.00"`（整数必走 `toString()`）。这是 v4.5 及更早的硬编码指纹，当前代码已修正 |
| `cmi.success_status` | `"unknown"`（:1152） | 从不 set；`defaultData` 初值 `"unknown"` | ✅ **正常**，与平台默认完全一致 |
| `cmi.timestamp` | ISO 时间 `2026-12-25T05:07:27`（:1141、:1155） | **`sco_main.js` 全文 0 次出现 `cmi.timestamp`；`defaultData` 无此键** | ❌ **平台不会产生该字段** |
| `cci.submit_time` | ISO 时间，同 `now_utc`（:1169） | `t = Date.now().toString()` → **毫秒 epoch 字符串**（如 `"1766639247123"`） | ❌ **字段存在但格式错**。官方写毫秒时间戳，我们写 `2026-12-25T05:07:27` |
| `cci.retry_count` | `"0"`（:1168） | `n.set("cci.retry_count", Number(o)+1)`（提交后自增）；`defaultData` 初值 `"0"` | ⚠️ 首刷传 `"0"` 合理；重刷仍传 `"0"` 与官方自增行为不符（`REFLECT_crate0_recovery.md:253` 已列为未闭环项） |
| `cmi.total_time` / `session_time` / `mode` | `str(learned_total)` / `str(elapsed)` / `"normal"` | 由 `UpdateTotalTime()` 累计后 set；`mode` 来自 `defaultData` | ✅ 基本正常 |
| `cmi.launch_data` / `location` / `exit` | `""` / `""` / `""` | `defaultData` 有 `launch_data:""`；**无 `location`、无 `exit`** | ⚠️ `location`/`exit` 属多余键（低风险，SCORM 标准字段，平台可能忽略） |
| `adl.data` | `[]` | 官方 `delete dataTmp.adl.data`（:1311）**上传前被删除** | ⚠️ 我们保留了 `adl.data:[]`，官方不发这个键 |
| `cci.data` | `[]` | 官方 `delete dataTmp.cci.data`（:1309）**上传前被删除** | ⚠️ 同上 |

**总结 Q5**：比用户指出的多出 **4 类**问题：
1. `score.raw` —— 与 `scaled` 同一短路，纯阅读节我们传 `"0"`，平台是 `""`（**用户没提到，但同源**）
2. `score.min` / `score.max` —— 平台前端从不产生这两个键
3. `cmi.timestamp` —— 平台前端从不产生该键
4. `cci.submit_time` —— 键对，**值格式错**（应为 `Date.now().toString()` 毫秒串）

**而 lead/brief 可能担心的两项其实是安全的**：`interactions: []`（`defaultData` 原生就是 `[]`）与 `success_status: "unknown"`（`defaultData` 原生 `"unknown"`）。这两个不能算"平台不会写"。

**证据等级：字段对照【实】**（每项均在 `sco_main.js` / `lms.js` / `studycourse.html` 中定位到原文或确认 0 次出现）；**"平台会因此判异常"【未证】**。

---

## Q6 · 日语课 `jp_engine.py` 有同样问题吗？

**结论：有，而且比主引擎更严重。**

**证据 1 — 无条件写 `scaled`**【实】

`src/jp_engine.py:330-344`：

```python
data = {
    "cmi": {
        "completion_status": "completed",                       # :332 硬编码
        "interactions": inter,                                   # :333
        "launch_data": "", "location": "", "exit": "",
        "progress_measure": "1",                                 # :335 硬编码
        "score": {"scaled": str(crate), "raw": str(crate), "min": "0", "max": "100"},  # :336
        "session_time": str(int(elapsed)),
        "success_status": "unknown",
        "total_time": str(total),
        "mode": "normal",
    },
    "adl": {"data": []},
    "cci": {"data": [], "service": {}, "retry_count": "0"},       # :343 ← 没有 submit_time
}
```

差异点：
- `scaled`/`raw` **无条件写**，且值就是入参 `crate`，**完全不由 `interactions` 派生**。
- `progress_measure` 与 `completion_status` **硬编码 `"1"` / `"completed"`**，不看实际完成元素数。
- `cci` 里**根本没有 `submit_time` 键**，而官方 `C(e)` 一定会写它。
- 保留 `min`/`max`、`location`/`exit`，与主引擎同样多余。

**证据 2 — `scaled` 与实际得分可以自相矛盾**【实】

`jp_engine.py:242-261` `build_interactions`：只有 `doable and answer` 的题会进 `inter`；且当 `crate < 100` 时**逐题随机**（`random.random()*100 < crate`）。

举例：某节 5 道可做题，传 `crate=88`。
- 进 `inter` 的题数 = 5，`weighting` 都是 `"1"`
- 按官方 `T()`：`scaled = Math.round(correct/5*100)`，只可能是 **0/20/40/60/80/100**
- 而我们发 `scaled="88"`

→ **平台按官方公式重算，得到的值与提交值必然不等。** 88 在 5 题的分母下是算不出来的数。

主引擎 `welearn_gui.py` 没有这个缺陷：`:1914` `scaled = int(round(correct / float(weight_sum) * 100))` 是真派生，且 `:1915` 夹到 0~100。所以**这个不一致只存在于日语课**。

**证据 3 — 空题节有守卫，但不是靠 `no_interaction` 语义**【实】

`jp_engine.py:296-299`：

```python
can, why = classify(qs)
if not can:
    res["reason"] = why
    return res
```

`classify`（`:181-192`）在 `not questions` 时返回 `False, "这一节没有可作答的题目（纯阅读/视频）"`，在无 `doable` 题时返回 `False`（需录音/写作）。

**所以日语课不会对纯阅读节提交**——这规避了"给纯阅读节写 `scaled=0`"这个具体错误。但它用的是"直接拒刷"，而不是"按 `no_interaction` 合法路径交"。副作用是：`isscored=false` 的合法纯阅读节也刷不了（`docs/FIX_japanese_course.md:135` 主引擎那条 `isscored is not False` 守卫在日语课里没有对应物）。

**证据 4 — 还有一处 `progress` 与 `elements` 脱节**【实】

即便 `classify` 放行，`build_interactions` 仍可能丢掉部分题（`doable` 为真但 `answer` 为空的题会被 `continue`）。此时：
- `inter` 条数 < 该节元素总数
- 但 `progress_measure` 仍是硬编码 `"1"`

→ `progress=1` + 元素未全做，与官方 `c = 已完成数/W` 的语义不符。

**结论：`jp_engine.py` 同时具备 (a) 无条件写 `scaled`/`raw`、(b) `scaled` 非派生导致与官方公式冲突、(c) 硬编码 `progress`/`completion`、(d) 缺 `cci.submit_time`、(e) 多余 `min`/`max`。比主引擎问题更多。**

**证据等级：【实】**（全部为代码原文）

---

## 建议的改动（最小改动方案）

> 审计员只读，以下是建议，未实施。任何改动需通过 `tools/selftest_v46.py`（74）+ `tools/audit_v464.py`（44）+ `tools/selftest_jp.py`（59）。

### 优先级重排（基于 Q4 的分层结论）

结合 A/B 实验，这个改动的**定位应下调**：它不改变用户在列表页看到的东西（L1 恒显示"无"），只修正 cmi 数据体（L2）与官方前端不一致。因此：

| 改动 | 优先级 | 理由 |
|---|---|---|
| **改动 1b（洗值修复）** | **最高** | `:2805` 的 `or '0'` 会**主动把平台空值改写成 "0"**。这是制造问题，不只是不制造问题。不修它，改动 1 的成果会被「仅刷时长」抹掉 |
| 改动 4（jp 派生 scaled） | **高** | 这是**真 bug**：`scaled` 与 `interactions` 数学上矛盾，任何重算都露馅。比改动 1 严重得多 |
| 改动 1（score 空值） | **中** | L2 正确性修正，低风险、无 L1 副作用。不是紧急修复 |
| 改动 2/3（多余字段） | **低** | 收益不确定，逐个试 |

### 改动 1（正确性）：纯阅读/主观节的 score 改为空值

`src/welearn_gui.py:1118-1131` 三分支中，`no_interaction` 与 `subjective` 两支：

```python
# 现状
scaled_val = "0"

# 建议
scaled_val = ""      # 官方对非 objective 节从不写 scaled，平台值就是空
```

**预期效果（务必如实告知用户）**：列表页**不会有任何变化**（L1 仍显示"无"）。改的是 L2 数据体里的 `score.scaled`，从 `"0"` 变成 `""`，与官方行为一致。**不要宣传成"消除痕迹"**——A/B 实测已证明列表层看不出差别。

同时 `:1150` 的 `"raw": istats["raw"]` 在无元素时也是 `"0"`，应一并处理：非 objective 分支让 `raw` 也走 `""`。

`crate` 参数（`:1192`、`:1236`）会随之变成 `crate=`（空参），**与官方 `EndSCO` 的行为一致**（Q2 已证）。

**影响分支**：
- ✅ 只影响 `sco_type != 'objective'` 的两支（`:1122-1131`）
- ✅ `objective` 分支（`:1118-1121`）**不动** —— 那里 `scaled` 是真派生值
- ⚠️ `progress_pct`（`:1139`）由 `progress_str` 算，仍是 `"100"`，不受影响
- ⚠️ 需同步 `result["cmi_scaled"]`（`:1137`）与日志文案，避免显示空值时格式崩

**验证方法**：
1. 单测：构造 `questions=[]`，断言 `data_obj["cmi"]["score"]["scaled"] == ""` 且 `crate` 参数为 `""`
2. 回归：`selftest_v46.py` 若有"scaled 必须为数字"类断言，需确认是否该放宽——**不可为了通过而放宽断言**，应确认该断言本身是否基于错误前提
3. 真机：挑 1 节纯阅读节提交，回读 `startsco` 的 `cmi.score.scaled` 应为 `""`（对照快照里 34 行的形态）

### 改动 1b（优先，且比改动 1 更实际）：修「仅刷时长」把空值洗成 `"0"`

`src/welearn_gui.py:2805`：

```python
_crate = cmi.get('crate') or '0'          # ← 平台的空值被 or 吞掉，变成 "0"
```

后果：对一节**平台原本 `crate` 为空**的纯阅读节，走「仅刷时长」，会把空值改写成 `"0"`——**主动制造**平台不会有的值。

建议（保留 `None` 与 `""` 的区别，只在真正读不到时兜底）：

```python
_crate = cmi.get('crate')
if _crate is None:                        # 读不到字段才兜底
    _crate = '0'
_crate = str(_crate).strip()               # "" 原样保留，不再洗成 "0"
```

并让 `:2809` 的 `_clamp` 只在 `_crate` 非空时执行：

```python
if _crate:
    try:
        _crate = str(_clamp(int(float(_crate)), 0, 100))
    except (TypeError, ValueError):
        _crate = '0'
```

**为什么这条比改动 1 更值得先做**：改动 1 改的是"我们主动发 0"的分支（刷课路径，`:1126/:1131`），而改动 1b 改的是"我们把平台已有的空值改坏"的路径。后者是**制造**问题，前者是**不制造**问题。如果只做改动 1 不做 1b，用户用「仅刷时长」重刷一次，改动 1 的成果就被抹掉了。

**验证**：挑一节 `crate` 为空的纯阅读节，跑「仅刷时长」，回读 `_crate` 应仍为空而非 `"0"`。

### 改动 2：删除平台不产生的字段

- `:1150` 删 `"min": "0", "max": "100"`（官方 0 次出现）
- `:1155` 删 `"timestamp": now_utc`（官方 0 次出现）
- `:1147-1148` 考虑删 `location`/`exit`（官方 `defaultData` 无这两键）

**风险**：若服务端对缺失键有校验（`ret != 0`），需先单节试。**建议逐个删、逐个验，不要一次全删。**

### 改动 3：修正 `cci.submit_time` 格式

`:1169` `"submit_time": now_utc` → 改为毫秒 epoch 字符串：

```python
"submit_time": str(int(time.time() * 1000))
```

依据：`sco_main.js` `C(e)` 里 `var t = Date.now().toString()`。

**注意**：快照里平台回吐的 `submit_time` 都是 `""`（`scorebackup_*.json` 9+10 条全空），说明该字段可能不被持久化。**改动 3 的收益不确定，优先级最低。**

### 改动 4：`jp_engine.py` 让 `scaled` 由 `inter` 派生

`src/jp_engine.py:336` 改为按官方公式从 `inter` 反算：

```python
_weight = sum(1 for q in inter)                       # weighting 恒为 "1"
_correct = sum(1 for q in inter if q["result"] == "correct")
_scaled = str(int(round(_correct / _weight * 100))) if _weight > 0 else ""
"score": {"scaled": _scaled, "raw": _scaled},
```

并把 `:332` 的 `completion_status` 与 `:335` 的 `progress_measure` 改为由"完成题数 / 总元素数"派生，而非硬编码。

`crate` 参数（`:360`）同步改为派生后的值。

**影响分支**：只影响 `jp_engine.submit_one`。`classify` 守卫（`:296`）不动。

**验证**：`tools/selftest_jp.py`（59 项）+ 一节真机刷，回读 `crate` 应等于按 `inter` 反算的值。

### 不建议做的

- ❌ **不要**把 `interactions: []` 改成不传 —— `defaultData` 原生就是 `[]`，这是对的。
- ❌ **不要**把 `success_status` 改掉 —— `"unknown"` 是平台默认值。
- ❌ **不要**为了让旧断言通过而放宽 `selftest`。

---

## 我不确定的部分

1. **`crate=900` 的确切来源【部分解决】**。快照 10 行 `crate="900"` 与 `scorebackup` 10 条 cmi（全 `scaled="900","raw":"100",interactions=[]`）**scoid 集合 10/10 完全重合**。这说明 900 是**我们提交后被 L2 原样保存**的，不是平台算的——**这一点现在是【实】**，解决了"900 是平台产生还是我们造成"的问题。

   **但"当初是哪行代码把 900 送进 `crate` 的"仍是【未证】**。已排除：
   - ❌ 平台拒收 900 后回落 → `AUDIT_crate_ab_test.md` D 组实测：`isscored=true` 时 900 原样存
   - ❌ v3.1 的 `process_one(unit_i, course, learntime)` 与 `welearn_curriculum_submit(..., crate)` 参数错位 → 两者分属不同函数，直接错位不成立

   已收窄的可疑范围：
   - v3.1（`4ebd7ba:src/welearn_gui.py:315`）发 `'"scaled":"' + crate + '"'`，**完全无夹取**
   - 同文件 `:485-487` `crate = str(random.randint(mycrate[0], mycrate[1]))` 或 `str(mycrate)`，`mycrate = app.curriculum_rate`
   - `900` 在 v3.8 里作为 `dur` 上界、`cooldown_range=(400,900)`、`time_duration=[600,900]` 反复出现

   → 若某版把"时长"值误传进 `crate`，就能解释 900。**没找到确凿错位点，仍标【未证】**。但**这已不影响结论**：当前代码 `_clamp(int(crate),0,100)`（`:925`）已从根上堵死，900 不可能再产生。

2. **79 个 80~100 分值的 `crate` 有多少是真人、多少是我们刷的【未证】。** 这是本报告最大的不确定。快照对应账号 `19500156698`，历史混杂。**可用线索（已核实）**：`progress="1.00"` 有 22 行，而官方 `toString()` 永不产生 `"1.00"`；`git show 44a1ca3:src/welearn_gui.py:838` 明写 `progress_str = "1.00"`，确认这是 v4.5 的硬编码。这 22 行的 `crate` 全部落在 **80~92** 区间（`min=80, max=92`，无一例外），正是 v3.8 起的 `rate=(80, 92)` 预设（`b892737`），**归属确定**。剩下 57 行无法从数据本身区分。**这不影响 Q1/Q2/Q4 的结论**（那些是代码层与实测硬证据），但会影响"平台对人类纯阅读节到底存什么"的样本纯度——**不过 Q3 的 34 行空 crate 中，`progress` 全为 `"1"` 而非 `"1.00"`，说明它们不是 v4.5 产物**，这条是关键净化。

3. **`<et-item isscored>` 到底存不存在【未证】。** Q1 的推理链依赖"纯阅读节无 `isscored` 属性"。项目实测（`welearn_gui.py:1072`）说 cid=2415 全 139 节都是裸 `<et-item>`，但本快照是 **cid=4393**，审计员**没有该课的原始 HTML**，无法独立验证。若某些课件确实带 `isscored`，则那些课的 objective 分支会正常写 `scaled`——这恰好能解释 79 个非空值，但我没有直接证据。**建议补一份 cid=4393 的 `Text` 节与 `Task 1` 节的原始 HTML 存档**，这条链就能闭合。

4. **平台服务端是否真的会因这些字段值判定异常【未证】。** 本报告证明的是"值与官方前端行为不符"，**不是**"会被打回"。`ROOTCAUSE_rollback.md` 的"隔天打回"归因于"账算不出来"，但 `FINDINGS_v45.md:163-166` 同时记录了一个反例（8 节学时不满 1800 秒、6 天未被回滚），说明日终规则至今未看清。**审计员不背书任何"改了就不会被打回"的说法。**

5. **`adl.data` / `cci.data` 是否该删【未证】。** 官方上传前确实 `delete` 了这两个键（`studycourse.html:1309/1311`），但它们不属于 `cmi`，与本次争议无关，且删除有改变请求体的风险。仅作记录，不建议本轮动。

6. **lead 的统计口径错误（细节）【实】**：lead 在 `AUDIT_BRIEF_crate.md:34-35` 与 `AUDIT_crate_lead_findings.md:16-19` 的表格里，"学时中位"一列写的是 5s / 46s，但同表"use_seconds"一列写的是 32/34=0。**5s 与 46s 是平台列表页 `learntime` 的中位数，不是 `use_seconds` 的中位数**（`use_seconds` 中位数分别为 0 和 0）。两个不同源的时钟被写进同一行的相邻列，读者极易误读为"学时中位 5 秒 = 平台记录里学过 5 秒"。更关键的是判别力问题：**79 个有分值的节里也有 23 行 `use_seconds=0`**（占比 29%），所以 `use_seconds` 根本不能用来区分空/非空（见 Q3-B）。

7. **lead 的实测只在日语课做过，英语课未验【实】**：`AUDIT_crate_lead_findings.md:114` 自述"英语课账号密码失效……没能在英语课上实测"。日语课（cid=2722）与英语课（cid=4393）是否走完全相同的服务端校验，**审计员无法确认**。改动 1 上线前应在英语课补一次单节验证。

8. **lead 文档中 `getvalue` 的代码引用有误【实】**：`AUDIT_crate_lead_findings.md:73` 引用的 `catch (ex) { this.errcode = 301; return ""; }` 在 `tools/lms.js` 中不存在；真实机制是 `errcode = 401` + `GetJsonVal` 的 `obj == undefined` 分支。结论（返回空串）成立，引用不成立。详见 Q2 证据 5。

---

## 附：审计方法与可复核命令

```bash
# Q1 官方写入点全集（确认 score.scaled 只有 1 处且被 objective 短路）
python -c "import re,s=open('../sco_main.js',encoding='utf-8').read()" # 见正文片段
grep -c 'cmi.score.scaled' ../sco_main.js          # 期望 1

# Q2 crate 来源与空值语义
sed -n '895,968p' tools/studycourse.html           # EndSCO
sed -n '147,200p' tools/lms.js                     # GetValue 空串返回

# Q3 分组统计（审计员口径，非 brief 口径）
# 见正文表 A/B；叶子节名 = name.split('>')[-1].strip()
```

**证据文件清单**（全部为只读引用）：
- `../sco_main.js` · `C(e)` 第 7 行第 557 列 · `T()` 第 7 行第 966 列 · `R.type` 第 7 行第 6319 列 · `R.isScored` 第 7 行
- `tools/studycourse.html` · `EndSCO` :895-968 · `EndSCOBacon` :970-1004 · `setscoinfo` :1332-1344 · 键删除 :1304-1317
- `tools/lms.js` · `GetValue` :147 · `GetJsonVal` 返回值处理 · `defaultData`
- `src/welearn_gui.py` · :1045-1171 提交段 · :1118-1137 三分支 · :1142-1171 data_obj · :1833-1929 generate_interactions · :1274-1306 welearn_time_init
- `src/jp_engine.py` · :242-261 build_interactions · :264-374 submit_one · :181-192 classify
- `docs/recon/score_20261214_130433.json` · 199 行
- `docs/recon/scorebackup_20261214_130721.json`（10 条）· `scorebackup_20261214_130818.json`（9 条）
- `docs/recon/FINDINGS_v45.md` · `docs/ROOTCAUSE_rollback.md` · `docs/REFLECT_crate0_recovery.md`
