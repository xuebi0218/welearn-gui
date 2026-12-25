# 待审计清单：crate 传参问题（供独立审计 agent 使用）

> 生成时间 2026-12-25 · 由 lead 整理，等待独立审计 agent 复核

## 背景

用户转来一份分析，主张：

> `savescoinfo160928` 的 `crate` 参数直接传 `scaled_val`，而纯阅读/录音节里
> `scaled_val` 被硬设为 `"0"`（`welearn_gui.py:1126/1131`）。真人在纯阅读节完成时
> 平台存的是**空值**，我们传 `"0"` 等于留下"看起来像全错"的痕迹。
> 依据：`docs/recon/score_20261214_130433.json` 199 行中 `crate` 空 101 行、`0` 仅 9 行。

## lead 的初步核实结果（待审计 agent 独立验证，不要直接采信）

### 1. 代码位置属实

`src/welearn_gui.py`：

```
1121:  scaled_val = istats["scaled"]          # objective 分支
1126:  scaled_val = "0"   # no_interaction / has_checking
1131:  scaled_val = "0"   # subjective
1150:  "score": {"scaled": scaled_val, ...}
1192:  "crate": scaled_val,   # setscoinfo
1236:  "crate": scaled_val,   # savescoinfo / 二段补交
```

### 2. 但那份数据的引用**是错的**

lead 重新统计 `score_20261214_130433.json`（199 行，其中已完成 132 行）：

```
crate=''    34 行  学时中位 5s     ← 绝大多数 use_seconds=0（平台没记学时）
crate='0'    9 行  学时中位 46s    ← 8 行 use_seconds=0，1 行 =60
```

**"crate 空 = 真人纯阅读节"这个推断不成立**：
- `crate=''` 的 34 行里，32 行 `use_seconds=0`（根本没计学时，说明是没真正学过的）
- 学满 ≥600s 且已完成的 34 行里，`crate` 基本都有值（88/90/92/100…），**只有 1 行空**

所以"真人做完纯阅读节 → 平台记空"没有数据支持。

### 3. 真正应该看的证据：官方前端代码

`sco_main.js` 的 `C(e)`（强制置完成函数）原文：

```js
function C(e){
  var t=Date.now().toString();
  e ? (n.set("cmi.progress_measure","1"), n.set("cmi.completion_status","completed"))
    : (n.set("cmi.progress_measure", R.scormInfo.progressMeasure),
       n.set("cmi.completion_status", R.scormInfo.completionStatus));
  "objective"===R.type && (n.set("cmi.score.raw", R.scormInfo.score.raw),
                           n.set("cmi.score.scaled", R.scormInfo.score.scaled));
  n.set("cci.submit_time", t);
  R.lastSubmitTime = t;
}
```

**结论：官方对 `no_interaction` / `subjective` 根本不 set `cmi.score.scaled`。**
也就是说 SCORM 数据体里不该出现 `score.scaled`（或至少不该被写入），
而不是"写 0"。

## 需要审计 agent 判定的问题

| # | 问题 | 期望的证据形式 |
|---|---|---|
| Q1 | 我们现在的 `score.scaled="0"` 对 no_interaction/subjective 节，是否属于"平台不会产生的字段值"？ | 官方 JS 依据 + 真实快照交叉验证 |
| Q2 | `savescoinfo160928` 的 `crate` 参数对这类节应该传什么：`"0"` / `""` / 不传？ | 官方 JS 里 savescoinfo 的调用参数、真实快照里 crate 的实际取值 |
| Q3 | 改这一处会不会影响有客观题的节（objective）？ | 代码分支隔离验证 |
| Q4 | 除 `crate` 外，还有没有别的"平台不会这么写"的字段？ | 系统性对照（如 `score.raw`、`progress_measure`、`interactions`） |
| Q5 | 日语课引擎 `jp_engine.py` 有没有同类问题？ | 该文件同样传 `"score": {"scaled": str(crate)}` |

## 约束

- 只读审计优先，**先出结论再动手**
- 任何改动必须能通过 `tools/selftest_v46.py`（74 项）+ `tools/audit_v464.py`（44 项）+ `tools/selftest_jp.py`（59 项）
- 不要为了让某项通过而放宽断言
- 结论里必须区分【实】（有文件/实测）与【推】（推断）
