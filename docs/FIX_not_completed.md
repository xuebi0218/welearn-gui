# 「本地显示已完成、平台侧还是未完成」：根因与修复（v4.6.2 / v4.6.3）

> 触发：2026-12-23 客户反馈"刷了几遍显示已完成，但平台侧还是未完成"，附截图。
> 结论：**四个缺陷叠加**，其中三个让工具在骗自己。
> 状态：v4.6.2 修前三个，v4.6.3 修真机实测挖出的第四个。**已在真实账号端到端验证通过**。

---

## 零、真机实测结果（2026-12-23，cid=2415）

用客户提供的 Cookie 实跑，逐阶段对照平台侧：

### 测试 1：纯阅读类小节（`10. Exercise IV`，U3，原「未完成」，已学 5:30）

```
提交前   列表页 = 未完成
提交后   列表页 = 已完成   已学 08:08   completetime 落库
自检     ✓  subjective · 列表=已完成 · progress=1 interactions=5
```

### 测试 2：有客观题小节（`14. Critical Thinking`，U3，13 个元素 / 5 个可计分）

```
提交前   列表页 = 未完成
提交后   列表页 = 已完成   已学 11:55   completetime 2026-12-23 22:47:22
自检     ✓  objective · 列表=已完成 · progress=1 interactions=13 scaled=80
平台侧   crate = 80          ← 与真人一致（真人 80~100）
```

**两项都通过，`iscomplete` 与 `completetime` 都真的落库了。**

---

## 一、截图里已经能看出的矛盾

客户截图（选节弹窗 + 运行区）显示：

| 位置 | 显示 |
|---|---|
| 弹窗列表 | 大量 `未完成`，个别 `已完成`（如 13:43 那节 15:26） |
| 列表「已学」列 | 未完成的节也有 `10:29 / 12:19 / 11:46` 等时长 |
| 运行区 | `L2 … 72% 已完成` |

**矛盾点**：运行区说「已完成」，列表里对应的小节却还是「未完成」。

这解释了两件事：
1. 客户"刷了几遍"——因为列表一直没变绿，只能反复刷；
2. 客户"显示已完成"——**是工具的界面在这么说**，不代表平台认了。

---

## 二、根因一：自检读错了数据源（假通过）

平台有**两个不同的数据源**描述"这一节算不算完成"：

| 数据源 | 接口 | 字段 | 用途 |
|---|---|---|---|
| SCO 内部模型 | `getscoinfo_v7` | `cmi.completion_status` | 课件自己的状态 |
| **课时列表** | `scoLeaves` | `iscomplete`（"已完成"/"未完成"） | **平台页面显示的就是它** |

v4.6 的交账自检只读了前者：

```python
cmi = welearn_read_cmi(session, cid, uid, scoid)   # getscoinfo_v7
if progress >= 0.999 and elements > 0 and cmi['interactions'] == 0:
    return False, "矛盾账..."
return True, "..."                                  # ← 只要 cmi 好看就判通过
```

所以完全可能出现：**`cmi.completion_status = completed`（自检 ✓），
但 `scoLeaves` 的 `iscomplete` 仍是「未完成」（列表页灰的）**。

自检报 ✓，界面显示完成，客户看着像成功了——实际平台没认。
这就是"假通过"。

**修法**：自检改为**两个源都读，列表页说了算**。

```python
lst = welearn_read_lesson_state(session, cid, uid, classid, unitidx, scoid)
if lst is not None and not lst["done"]:
    return False, (f"列表页仍是「{lst['iscomplete']}」——这一节没有真正落库"
                   f"（cmi 说 {cmi['completion']}，学时长 {lst['learntime']}）")
```

同时把 `welearn_get_lessons()` 的异常处理收紧：以前只捕 `ValueError`，
属性缺失/结构不对/网络异常都会被外层吞掉并当成"没读到"，
自检拿不到列表数据却仍报通过。现在所有异常都收敛成 `None` 并记录原因。

---

## 三、根因二：官方 `isAutoCommit` 二段式补交从未实现

官方 `studycourse.html:1865`（EndSCO 里）：

```js
if (reData.isAutoCommit == "true") {
    UpdateTotalTime_Client(parseInt(reData.seconds));
    isEndCommit = true;
    API_1484_11.Commit("");          // ← 带 isend=true 再提交一次
}
```

含义：`savescoinfo160928` 回 `isAutoCommit: "true"` 时，
**服务端并没有接受这次完成状态**——它在等客户端带着 `isend=true` 再提交一遍。

我们以前永远只发 `isend=false`（`grep isend` 全项目 3 处，没有一处是 true）：

```python
data={"action": "setscoinfo", ..., "data": full_data, "isend": "false"}
```

于是服务端一直停在「等下一次提交」。这正好产生
**"请求都 ret:0、但完成状态没落库"** 的现象。

**修法**：检测 `isAutoCommit`，命中则补一轮 `isend=true` + 再落一次完成状态。

```python
_auto = str(_last_json(_r2).get("isAutoCommit", "")).lower() == "true"
if _auto:
    resp3 = ... setscoinfo(..., "isend": "true")
    resp4 = ... savescoinfo160928(...)      # 补交后再落一次
```

同时把 `setscoinfo`/`savescoinfo` 的**回执原文**存进结果
（`way1_raw` / `way2_raw` / `way3_raw`），
下次再出这类问题能直接看到服务端到底回了什么，不用猜。

> 说明：`isAutoCommit` 具体在什么条件下返回，是服务端黑盒，我没有抓到过 true 的样本。
> 但官方前端为它写了完整分支，说明这条路径客观存在；实现它只是补齐官方行为，不会有害。

---

## 四、根因三：界面无条件显示「已完成」

```python
if st.get("done"):
    w["dot"].configure(text_color=("#16a34a", "#4ade80"))
    w["info"].configure(text="已完成")        # ← 不管成败，一律写已完成
```

`done` 只表示"这一节处理完了"，跟"平台认没认"完全无关。
哪怕 `way1`/`way2` 全失败、哪怕自检 ✗，界面照样打绿勾写"已完成"。

**修法**：按自检结果分三态显示。

| 自检结果 | 圆点 | 文案 | 颜色 |
|---|---|---|---|
| ✓ | ● | 已完成 | 青绿 |
| ✗ | ✗ | **平台未确认** | 红 |
| 未拿到 | ? | 已提交·未核实 | 琥珀 |

日志同步分开写：

- 以前：`答题记录✓ 进度保存✓` → 客户理解成"成功了"
- 现在多一行明确结论：`平台确认✓ 列表=已完成 · progress=1 interactions=3 scaled=88`
  或 `平台未确认✗ 列表页仍是「未完成」——这一节没有真正落库`

并把"连续 3 节平台未确认"设为自动停手条件（原来是"自检失败"，
但假通过让它永远触发不了）。

---

## 五、根因四（v4.6.3）：判型依据错了，平台上留 `crate=0`

真机跑通后复查平台数据，发现一个**真人不会有的痕迹**：

| 小节 | crate（平台正确率列） |
|---|---|
| 真人早先完成的 40 节 | **空** |
| 真人做的 32 节（多为 Goal Checking） | **100** |
| 程序刷的（12-21 那批 + 本次） | **0** ← |

`crate=0` 是"这题我全错/没作答"的意思，一看就不是人做的。

**原因**：v4.6 用 `<et-item isscored>` 判断整节是否计分：

```python
item_isscored = _attr(attrs_i, 'isscored')     # 找 et-item 上的属性
if item_isscored:  sco_type = 'objective'
else:              sco_type = 'subjective'     # → scaled 恒为 0
```

但**真实课件里 `<et-item>` 根本没有这个属性**。实测 cid=2415 全 139 节，
`et-item` 开标签一律是裸 `<et-item>`：

```html
<et-item> <et-sub-title></et-sub-title> <et-blank g>…</et-blank> …
```

于是所有有题的小节都被判成 `subjective`，而 `subjective` 分支里 `scaled` 从不提交，
平台就把它记成 0。

官方其实也是这么分派的（`b = isDefined(e.attr("isscored"))` 取到 false），
但真人做题时**元素自身**会正常上报分数（`y.isScored = p.hasKey && !notscored`），
`crate` 自然有值。我们只交了 `interactions` 却没有 `scaled`，就成了 0。

**修法**：判型改看**元素层面有没有可计分的**，而不是 `et-item` 属性。

```python
has_scorable = istats["scored"] > 0
if has_elements and (item_isscored or has_scorable):
    sco_type = 'objective'          # 有题 → 派生 scaled
elif not has_elements:
    sco_type = 'no_interaction'
else:
    sco_type = 'subjective'         # 录音/跟读等，一个都不计分 → scaled 保持 0
```

实测效果（上面测试 2）：平台侧 `crate = 80`，与真人一致。

---

## 六、对客户"刷了几遍都没用"的解释

四件事叠在一起就是客户看到的现象：

1. 提交时少了 `isend=true` 补交 → 服务端没落库（部分情况）；
2. 自检只看 cmi → 报 ✓（假通过）；
3. 界面一律写"已完成" → 客户以为好了；
4. 判型错 → 就算落库了，`crate` 也是 0（这次实测才发现）。

前三条让客户反复刷，第四条让记录本身留着人为痕迹。

---

## 七、验证

`python tools/selftest_v46.py` → **51 项全通过**，新增 8 条针对性用例：

| 用例 | 结果 |
|---|---|
| cmi 绿但列表「未完成」→ 判失败（修复前的假通过） | OK |
| 失败原因里点明列表页状态 | OK |
| 两源都绿 → 通过 | OK |
| 不传 classid 时不崩且仍可用 | OK |
| 实现了 isAutoCommit 分支 | OK |
| 补交时 isend 传 true | OK |
| 补交后再落完成状态 | OK |
| 记录服务端回执原文便于排查 | OK |
| 真实样式（裸 et-item）应判 objective | OK |
| 纯阅读小节无元素 | OK |
| 录音/跟读类无可计分 → scaled 保持 0 不虚报 | OK |

真机实测结论见本文「零」。

---

## 八、还没闭环的（诚实清单）

1. **`isAutoCommit=true` 的触发条件仍未观测到**。实测两次 `savescoinfo` 都回
   `"isAutoCommit":"false"`，说明这条路在当前账号/课程下没被触发。
   实现它是补齐官方分支，但不能声称"这就是主因"。
2. **两个数据源谁最终写入 `iscomplete`** 仍看不到（后端不可抓）。
   现在能做到"列表没绿就如实报失败"，不能保证"一定让它绿"。
3. **`crate=0` 的历史小节需要重刷**。已刷的节 `iscomplete` 是「已完成」，
   但 `crate` 留着 0。要不要重刷取决于学校是否把正确率计入形成性评价。
4. 若某些节两源都绿、`iscomplete` 仍「未完成」，说明还有第三个因素
   （教师端设置 / 课程发布版本），需要客户提供该节名称再查。

---

## 九、给客户的操作建议

1. 用 **v4.6.3**（v4.6.2 还有判型问题）。
2. **先只跑 1~2 节**，看日志是 `平台确认✓` 还是 `平台未确认✗`。
3. 若出现 `平台未确认✗`，把那一行完整日志（含 `way*_raw`）发回来。
4. **回平台列表页刷新**确认——工具界面不再是唯一依据。
5. 之前刷过、`crate` 显示 0 的小节，建议重刷一遍（v4.6.3 会写出 80~100）。
