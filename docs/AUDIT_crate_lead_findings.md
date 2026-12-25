# crate / scaled 传参：实测验证记录

> 2026-12-25 · 由 lead 实测 · 供审计 agent 交叉验证

## 一、用户转来的分析：方向对，但数据依据错

### 它说的（方向正确）
> 纯阅读/录音节的 `scaled_val` 被硬设为 `"0"`，经 `crate` 参数提交，
> 等于主动留下"看起来像全错"的痕迹。应改传空。

### 它引用的数据（**错的**）
> 「真人的数据：crate 空 101 行、crate=0 仅 9 行」

我重新统计 `docs/recon/score_20261214_130433.json`（199 行 / 已完成 132 行）：

| crate | 行数 | 学时中位 | use_seconds |
|---|---|---|---|
| `''` | 34 | **5s** | 32/34 行 = 0 |
| `'0'` | 9 | 46s | 8/9 行 = 0 |

**关键**：`crate=''` 的 34 行里 32 行 `use_seconds=0` —— 平台根本没记学时。
这不像"真人做完纯阅读节"，更像"打开过但没真正学"。

再看"学满 ≥600s 且已完成"的 34 行：`crate` 基本都有值
（88/90/92/100/84/87…），**只有 1 行空**。

→ **"真人做完纯阅读节 → 平台记空"这个推断没有数据支持。**

## 二、真正的证据在官方前端代码里【实】

### 2.1 官方根本不写 scaled（除了 objective）

`sco_main.js` 的 `C(e)`（强制置完成）：

```js
function C(e){
  var t = Date.now().toString();
  e ? (n.set("cmi.progress_measure","1"), n.set("cmi.completion_status","completed"))
    : (n.set("cmi.progress_measure", R.scormInfo.progressMeasure),
       n.set("cmi.completion_status", R.scormInfo.completionStatus));
  "objective" === R.type && (n.set("cmi.score.raw", R.scormInfo.score.raw),
                             n.set("cmi.score.scaled", R.scormInfo.score.scaled));
  n.set("cci.submit_time", t);
  R.lastSubmitTime = t;
}
```

`"objective"===R.type && (...)` —— **只有 objective 才 set `cmi.score.scaled`**。
`no_interaction` / `subjective` 根本不写这个字段。

### 2.2 defaultData 里 scaled 的初始值是空串【实】

`tools/lms.js`：

```js
var defaultData = '{"cmi":{...,"score":{"scaled":"","raw":""},...}}';
```

### 2.3 savescoinfo 的 crate 直接取 cmi.score.scaled【实】

`tools/studycourse.html` 的 `EndSCO`：

```js
progress = API_1484_11.GetValue('cmi.progress_measure');
crate    = API_1484_11.GetValue('cmi.score.scaled');   // ← 没写过就是 ""
...
data: "action=savescoinfo160928&cid=" + courseid + "&scoid=" + scoid
    + "&progress=" + progress + "&crate=" + crate + "&tid=-1" ...
```

### 2.4 GetValue 对未写入字段返回空串【实】

`lms.js` 的 `GetValue`：`catch (ex) { this.errcode = 301; return ""; }`

## 三、实测：平台接受 `scaled=""` + `crate=""`【实】

用日语课账号（cid=2722）的纯阅读节「课文1」实测
（`startsco.configs.isscored = false`）：

```
setscoinfo  (score.scaled="")  →  {"ret":0,"info":"true","lasttime":"2026/12/25 13:09:22"}
savescoinfo (crate="")         →  {"ret":0,"seconds":0,"isAutoCommit":"true"}
回读                            →  crate='无'  iscomplete=已完成  学时=00:03:38
```

**平台接受空值，回读结果 `crate='无'` 正是真人纯阅读节的形态。**

## 四、结论

| 项 | 判定 |
|---|---|
| 用户分析的**方向** | ✅ 正确 —— 不该传 `"0"` |
| 用户分析的**数据依据** | ❌ 错误 —— "crate 空 = 真人纯阅读"不成立 |
| 正确的依据 | 官方 `C(e)` 只对 objective 写 scaled；savescoinfo 的 crate 取该字段，没写过就是空串 |
| 改法 | 纯阅读/录音节：`score.scaled` 传 `""`、`crate` 传 `""` |
| 平台是否接受 | ✅ 实测 `ret:0`，回读 `crate='无'` |

## 五、影响面

| 分支 | 现状 | 应改为 |
|---|---|---|
| `objective`（有客观题） | `scaled_val = istats["scaled"]`（0~100 派生） | **不变** |
| `no_interaction` / `has_checking` | `scaled_val = "0"` | `""` |
| `subjective`（录音/跟读） | `scaled_val = "0"` | `""` |

涉及位置：
- `src/welearn_gui.py:1126`、`:1131`（scaled_val 赋值）
- `src/welearn_gui.py:1150`（score.scaled）
- `src/welearn_gui.py:1192`、`:1236`（crate 参数，应跟随 scaled_val 走）
- `src/jp_engine.py:336`、`:360`（日语课同样问题）

## 六、还没闭环

1. **英语课账号密码失效**（<英语课测试账号> 今日多次 `账号或密码错误`）。
   所以"英语课纯阅读节改后是否也被接受"**没能在英语课上实测**，
   只在日语课（同一套后端接口）验证过。
2. `score.raw` 是否也该传空（官方 defaultData 里 `"raw":""`）—— 需要审计 agent 判定。
3. `interactions: []` 与官方 `defaultData` 的 `"interactions":[]` 一致，应该没问题，
   但 `progress_measure` 我们的 `"1"` 和官方 objective 分支的派生值是否等价，需要复核。
