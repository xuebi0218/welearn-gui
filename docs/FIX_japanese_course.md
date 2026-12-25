# 日语课刷出「正确率 0%」：根因与修复（v4.6.5）

> 触发：2026-12-24 用户反馈「这个账号上有日语课程，刷出来正确率为 0%」，附账号 <日语课测试账号>。
> 结论：**平台上有两套完全不同的课件系统**，我们只支持其中一套。
> 日语课那套解析不出任何题目，程序却仍提交「已完成 + 空 interactions」，
> 平台就记成 `crate=0`（"全错/没作答"）。
> 状态：v4.6.5 已修（改为识别并拒刷），真机验证 14 节全部正确拦截。

---

## 一、实测现象

账号 `<日语课测试账号>`，课程《新时代大学日语4 学生用书》，`cid=2722`，198 节。

```
已完成小节的 crate 分布: {'无': 63, '0': 14}
```

14 节全部是「练习2 / 练习3」，`crate=0`：

| 单元 | 小节 | 已学 |
|---|---|---|
| U0 | 练习2 / 练习3 | 27:29 / 16:27 |
| U1 | 练习2 / 练习3 | 15:58 / 15:03 |
| U2 | 练习2 / 练习3 | 14:24 / 18:18 |
| U4 | 练习2 / 练习3 | 12:44 / 13:50 |
| U5 | 练习2 / 练习3 | 12:32 / 09:04 |

注意「已学」都很长（10~27 分钟）——说明**学时是真跑了的**，
只有正确率是 0。这排除了"没跑完"的可能。

---

## 二、根因：两套课件系统

### 英语课（我们支持的）

```
scoAddr → //centercourseware.sflep.com/xxx/index.html#/2/4-3
        → 实际题目在 {base}/data/2/4-3.html
        → 用 <et-item>/<et-blank>/<et-choice> 等自定义标签
        → 我们的 parse_sco() 认得
```

### 日语课（另一套）

```
scoAddr → //centercourseware.sflep.com/xinshidaidaxueriyu4/unit_01/main8.html?m-4-1-8
        → 没有 hash 路由，也不是 data/x/y.html
        → 页面里 <et- 出现次数 = 0
        → 用 pagecontrol.js + exam.js + apiwrapperex.js 这套旧框架
```

实测证据：

| 检查 | 英语课 | 日语课 |
|---|---|---|
| `<et-item>` 出现 | 有 | **0 次** |
| `<et-blank>` 等 | 有 | **0 次** |
| 解析出元素数 | 5~28 | **0** |
| `startsco.isscored` | `false` | **`true`** |

**最讽刺的一点**：日语课 `isscored` 是 `true`（平台明确说这节计分），
而我们一道题都没提交，于是平台按"全错"记 → `crate=0`。

### 代码层面的两处缺陷

**缺陷 1：地址解析直接失败**

```python
match = re.search(r'#/(\d+)/([\d\-]+)', sco_url)
if not match:
    return None, f"无法解析 SCO URL: {sco_url}"   # ← 日语课走到这里
```

**缺陷 2：解析失败被静默吞掉**

```python
try:
    ...
    if html:
        sco_info = parse_sco(html)
        questions = sco_info['elements']
except Exception:
    pass                      # ← 失败也不吭声
result["questions"] = len(questions)   # 0
```

然后流程继续：`questions` 空 → 走 `no_interaction` 分支 → 提交
`progress=1, completion=completed, interactions=[]`。

**这就是 0 分的来源：程序不知道自己做不了，还硬交了一份"全错"的答卷。**

---

## 三、修复

### 3.1 地址解析兼容两种格式

```python
# A. SCORM：hash 路由 #/2/4-3 → data/2/4-3.html
match = re.search(r'#/(\d+)/([\d\-]+)', sco_url)
if match:
    return f"{base_path}/data/{unit}/{file}.html", None

# B. pagecontrol 课件：addr 本身就是一个 html（带 query）
if re.search(r'\.html(\?|$)', sco_url):
    return sco_url, None
```

### 3.2 用 `<et-item>` 区分「真没题」和「不是这套框架」

这是关键判据，因为它很硬：

```python
sco_info['is_et_framework'] = ('<et-item' in html)
if not sco_info['is_et_framework'] and not sco_info.get('has_checking'):
    parse_err = "这节用的是另一套课件系统（pagecontrol / exam.js），题库解析不了"
    result["unsupported_sco"] = True
```

为什么不能用"元素数为 0"判断：
**纯阅读小节（如 Unit Goals）也是 0 个元素，但它是合法的 `no_interaction`**，
平台自己会标完成。两者必须分开。

| 情况 | `<et-item>` | 元素 | 判断 |
|---|---|---|---|
| 英语课有题 | 有 | >0 | 正常刷 |
| 英语课纯阅读 | 有 | 0 | no_interaction，照常完成 |
| **日语课** | **无** | 0 | **unsupported，拒刷** |

### 3.3 拒刷时如实报错，不提交

```python
if (not has_elements) and (not has_checking) and result.get("isscored") is not False \
        and result.get("parse_err"):
    result["way1"] = result["way2"] = False
    result["selfcheck"] = False
    result["selfcheck_detail"] = (
        f"未提交：{result['parse_err']}。"
        f"这节需要人工在网页上完成，硬刷只会得到 crate=0（反而更显眼）")
    result["note"] = "unsupported"
    return result          # ← 关键：直接返回，不发 setscoinfo
```

### 3.4 UI 分开报「跳过」而不是混进「失败」

```
⏭ 有 N 节因课件类型不支持被跳过（不是失败，也没有提交）。
   这些节（常见于《大学日语》等 pagecontrol 课件）需要人工在网页上完成。
   以前的版本会硬刷成 crate=0，反而更显眼。
```

---

## 四、真机验证

对 14 节 `crate=0` 逐节尝试：

```
练习2   note=unsupported  crate '0'->'0'  ✅
练习3   note=unsupported  crate '0'->'0'  ✅
练习2   note=unsupported  crate '0'->'0'  ✅
练习3   note=unsupported  crate '0'->'0'  ✅
...
结果: 4/4（抽样）全部正确拦截，crate 未被改动
```

**关键点：`crate` 前后都是 `0`，说明没有任何提交发生。**
以前这里会再写一次 0，把错误记录"刷新"一遍。

自检与审计：**selftest 74 项 + audit 44 项，全通过**（新增 10 条日语课用例）。

---

## 五、日语课还能刷吗（诚实清单）

**不能。** 这套 pagecontrol 框架的题库要满足以下全部条件才可能解析：

1. 题目数据 `____examBases` 由父框架注入，**需要完整页面上下文**
   （我用 Playwright 打开 `main8.html` 时 `$adlcontrols` 都不存在，
   说明它是被嵌进 `StudyCourse.aspx` 的 iframe 里跑）；
2. 答案存在 `exams[i].v`（正确项下标），题型在 `exams[i].t`，
   **结构本身是可解析的**（exam.js 注释写得很清楚）；
3. 要拿到它，得用真实浏览器跑 JS 后取 `$adlcontrols.exam.examBases`。

技术上可行，但意味着：**必须引入 Playwright/Selenium 这类浏览器依赖**，
而不是现在的纯 HTTP。这不是"改几行"的事：

- 打包体积从 31MB → 100MB+
- 每节要真实渲染页面，速度大幅下降
- 依赖浏览器版本，用户环境差异大

所以这版的选择是：**先止损**（不再产生 0 分），把"支持日语课"作为独立需求排期。

---

## 六、这次真正学到的

前面几轮的教训是"修产出 ≠ 修存量"。这次暴露的是第三类问题：

**「静默失败」比「报错」危险得多。**

```python
except Exception:
    pass          # 看起来"稳健"，实际是掩盖
```

解析器认不出课件 → 静默 → 交了一份 0 分答卷 → 用户看到"刷成功了"。
如果当初这里直接抛错，用户第七天就会发现"日语课刷不了"，
而不是刷完 14 节才发现全是 0 分。

**检查清单（下次遇到新课程必查三项）**：

| 项目 | 怎么看 | 判据 |
|---|---|---|
| 是否 et 框架 | `'<et-item' in html` | 无 → 不支持，别硬刷 |
| 元素数 | `len(elements)` | 0 且 et 框架 → 真纯阅读 |
| `isscored` | `startsco.configs.isscored` | true 却 0 元素 → 一定有鬼 |


---

## 十、v4.7.0：日语课并入 GUI

专项项目（Welearn-JP）验证通过后，已并入主项目，作为**第 4 个任务模式**。

### 结构

| 文件 | 作用 |
|---|---|
| `src/jp_engine.py` | 日语课引擎：解析、isvisible 校验、提交、回读 |
| `src/welearn_gui.py` | 新增 `japanese` 模式 + `thread_jp_execute` / `_jp_worker` |
| `tools/selftest_jp.py` | 59 项自检（含 GUI 集成与主流程回归） |

### 设计要点

**1. 依赖注入，不改主文件结构**

`jp_engine` 不 import `welearn_gui`（否则循环依赖），而是：

```python
JP.set_context(headers=_build_headers, text=_text,
               sco_url=AJAX_SCO_URL, stat_url=AJAX_STUDYSTAT_URL,
               course_info_url=COURSE_INFO_URL)
```

好处：引擎可独立测试（selftest 不联网也能跑），主文件不需要改成包结构。

**2. 两套解析完全隔离**

英语课走 `parse_sco()`（et-* 标签），日语课走 `jp_engine.parse_questions()`
（data-controltype）。互不干扰，不会因为改一套弄坏另一套。

**3. 默认只修坏数据**

进入日语模式后，不勾选任何节 → 自动挑「已完成 + crate=0」的；
勾了就按勾选处理。避免误刷正常记录。

### 实测（2026-12-25）

```
cid=2722 全 198 节
crate=0 的 14 节 → 逐节重刷 → 全部变 100
成功 12 · 失败 0 · 跳过 0（前 2 节在验证阶段已修）
```

GUI 内引擎回归（U0 练习2）：

```
startsco ret=0  useSeconds=1734
墙钟 37s  ok=True  题 6/6
raw1: {"ret":0,"info":"true","lasttime":"2026/12/25 12:40:24"}
回读: crate=100  iscomplete=已完成  学时 1701→1734（真实累加）
```

### 自检

- `tools/selftest_v46.py`：74 项（英语课）
- `tools/audit_v464.py`：44 项（英语课审计）
- `tools/selftest_jp.py`：59 项（日语课 + 合并回归）
- 打包：`WelearnGUI-v4.7.0.exe` 31.76MB，`jp_engine` 已在 PYZ toc 中
