# cid=2482 课件路径取证

> 取证时间：2026-12-25 14:52 → 15:20（Asia/Shanghai）
> 取证工程师：courseware-hunter
> 规则：只读，未修改任何代码。所有结论标【实】/【推】/【未证】。
> 原始证据落盘：`docs/recon/_hunt_*.json` / `_hunt_*.html`（本次新建，共 11 个）

---

## 结论摘要

**1. 真实路径：找到了，换域名而不是换目录名。**

【实】`scoAddr` 多传一个 `type=app` 参数，平台会返回**另一套 CDN** 的地址：

```
web 模式（现状，404）：//centercourseware.sflep.com/an integrated skills course 1 for vocational college english_v3/unit_02/main1.html?m-1-2-1
app 模式（可访问）：  https://appcourse.sflep.com/a09da8531b50441f90db8bef8bd84d48/unit_02/main1.html?m-1-2-1
```

- 【实】`appcourse.sflep.com` 上 `unit_02/main1.html` **HTTP 200，29,832 字节**，`<title>Book 1 Unit 2</title>`，顶栏 `B1U2 Friendship` —— 就是《实用综合教程》第一册第 2 单元。
- 【实】`unit_01/main8.html` 返回 `Book 1 Unit 1 / B1U1 Education`、`unit_08/main35.html` 返回 `Book 1 Unit 8 / B1U8 Festivals` —— **整个 appcourse 包就是这本书的第一册全书**（8 单元）。
- 【实】cid=2482 全部 **247 节课，app 模式 247/247 返回 HTTP 200**，零 404。其中 **161 节带真题答案**（`data-solution` / `data-score`）。
- 【实】带空格的原目录名在 `appcourse` 这套里根本不存在，服务端用的是 **32 位哈希目录** `a09da8531b50441f90db8bef8bd84d48`。所以「去掉空格」「下划线替代」这类猜测从一开始方向就错了 —— 目录名被哈希替换了，不是被转义。

**2. 404 不是平台普遍现象，是 cid=2482 独有的「web 模式缺包」。**

【实】英文测试账号 <英语测试账号> 三课（cid 2415/2416/2417）各抽 5 节（专挑 `crate` 有值的真题节），web 模式 **15/15 全部 HTTP 200**，零 404。
【实】日文 cid=2722 的 `xinshidaidaxueriyu4` 目录同样 200。
【实】三课的 `type=app` 一律返回 `{"ret":-1}` —— **只有 cid=2482 这类课件支持 app 模式**，反过来说明 2482 是"有 app 包、无 web 包"的少数派。

**3. 「scaled 非 0 + interactions 空」平台不查，至少 4 天内没查。**

【实】cid=2482 现存 8 节 `interactions=0` 但 `scaled=80~91`、`completion=completed`、`progress=1.00` 的记录，平台课时列表照常显示 `已完成 / crate=83/81/89/...`。
【实】这 8 节的 `completetime` 是 **2026-12-21 ~ 12-22**，今天（12-25）复核仍在，跨了 3~4 天，含至少一次日切。
【实】官方课件引擎 `../sco_main.js` 里**没有任何**"interactions.length 与 scaled 对账"的代码；`lms.js` 同样没有。前端根本不产生这个校验，只能是服务端行为 —— 而服务端现在没做。
【推】`docs/ROOTCAUSE_rollback.md` §0 说的"方程组无解 → 任何重算都会作废"是**从官方算法反推出来的推断，不是观测到的拒绝**。把 `scaled` 手工写回 80~92 之后，平台接受并长期保留，这一条已被本次实测推翻。

**4. 顺带发现一个更严重的问题（原报告未提及）：cid=2482 有 49 节 `已完成 + crate=0`。**

【实】247 节分布：`已完成+crate=0` **49 节**、`已完成+crate=80~92` 23 节、`已完成+无` 40 节、`未完成` 135 节。
【实】这 49 节的 `learncount=2`（重刷过一次），`learntime` 8~12 分钟，但正确率恒 0。说明"重刷"动作发生过、时长也记上了，**唯独答案没落库** —— 典型是 `[INTERACTIONINFO]` 后半段空/错位，`docs/PROTOCOL_FORENSICS.md §4.4` 已有同类记载。

---

## 任务 1：路径探测完整清单

### 1.1 结论性发现（成功项）

| 探测项 | 状态码 | 长度 | 备注 |
|---|---|---|---|
| **`appcourse.sflep.com/a09da8531b50441f90db8bef8bd84d48/unit_02/main1.html`** | **200** | **29,832** | **【实】真实可访问路径。`<title>Book 1 Unit 2</title>`，含 et 题目** |
| `appcourse.sflep.com/<hash>/unit_02/main5.html` | 200 | — | 【实】同包其他课时 |
| `appcourse.sflep.com/<hash>/unit_01/main8.html` | 200 | — | 【实】`Book 1 Unit 1 / B1U1 Education` |
| `appcourse.sflep.com/<hash>/unit_08/main35.html` | 200 | — | 【实】`Book 1 Unit 8 / B1U8 Festivals` |
| `appcourse.sflep.com/<hash>/unit_02/pic/u2_1_1.jpg` | 200 | 97,538 | 【实】图片资源在同包 `unit_XX/pic/` |
| `appcourse.sflep.com/<hash>/resource/scripts/*.js` | 200 | 1.4K~359K | 【实】`adlcontrols_app.js` 359KB 是题目渲染器 |
| `appcourse.sflep.com/<hash>/media/*.mp3`（4 种路径 × 4 种文件名） | 404 | — | 【实】**音频没找到**，见 §5 |

### 1.2 目录名猜测（全部失败，共 92 个变体）

对照组（证明 CDN 正常工作、且**带空格目录确实能访问**）：
`https://centercourseware.sflep.com/New%20Target%20College%20English_V2_Video%20Course%203/data/2/1-1.html` → **200 / 462B**【实】

以下全部 `404 NoSuchKey`，错误回显的 `<Key>` 与请求路径一致（说明服务端确实按这个 key 找过）：

| 试的路径（目录名部分） | 状态码 | 长度 | 备注 |
|---|---|---|---|
| `an integrated skills course 1 for vocational college english_v3` | 404 | 453 | 【实】原始（已知），`unit_02/main1.html` |
| 同上 + `unit_01/main1.html` / `unit_02/main2.html` / `main8` / `main9` / `index.html` / `unit_02/` / `unit_2/` / `unit02/` / `main1.htm` / `main1.js` / `manifest.json` / `default.html` / `data/2/1-1.html` / `resource/style/common.css` | 404 | 443~460 | 【实】15 种文件形状全 404 |
| `anintegratedskillsgroup_v3` | 404 | 416 | 【实】去空格 |
| `anintegratedskills_v3` | 404 | 411 | 【实】去空格 |
| `an integrated skills_v3` | 404 | 413 | 【实】 |
| `an_integrated_skills_course_1_for_vocational_college_english_v3` | 404 | 453 | 【实】下划线替代 |
| `an-integrated-skills-course-1-for-vocational-college-english_v3` | 404 | 453 | 【实】连字符替代 |
| `An Integrated Skills Course 1 for Vocational College English_v3` | 404 | 453 | 【实】首字母大写 |
| `An Integrated Skills Course 1 For Vocational College English_V3` | 404 | 404 | 【实】全大写 |
| `...english_V3` / `_v3.0` / ` v3` / `-v3` / `_3` / `_v3_new` / `_v3_2023` / `_v03` / `_v3b` / `_3rd` / `_third` / `(第三版)` | 404 | — | 【实】12 种版本号变体 |
| `...english_v1` / `_v2` / `_v4` / `_v5` | 404 | 453 | 【实】版本不同 |
| `...english`（无版本）/ `...english3` / `...english1` / `...englishs` | 404 | 450~451 | 【实】 |
| `an integrated skills course 2/3/4 for vocational college english_v3`（及无 _v3） | 404 | — | 【实】全系列 2/3/4 册都不存在 |
| `an integrated skills course for vocational college english_v3`（去"1"） | 404 | — | 【实】 |
| `aisc1_v3` / `aiscvce_v3` / `aisc_1_v3` / `aiscvce1_v3` / `aisc_v3` / `ais_v3` / `iscc1_v3` | 404 | 390~401 | 【实】缩写 |
| `shiyongzonghejiaocheng` / `_v3` / `1` / `2` / `3` / `di3ban` / `_di3ban` | 404 | 404~415 | 【实】拼音 |
| `syzhjcd3b` / `syzhjc_v3` / `syzhjc3` | 404 | — | 【实】拼音缩写 |
| `xbgzgzggyy` / `3` / `_v3` / `_3` | 404 | — | 【实】 |
| `gaozhigonggongyingyu` / `3` / `gzgzggyy3` / `gzgzggyy_v3` | 404 | — | 【实】 |
| `xinshidaidaxueyingyu` / `1` / `3` / `xinshidaigaozhiyingyu` / `1` / `xinshidaigaozhigonggongyingyu1` | 404 | — | 【实】 |
| `9787544663361_v3` / `9787544663361` / `978-7-5446-6633-6_v3` / `ISBN9787544663361` | 404 | — | 【实】ISBN |
| `实用综合教程1_v3` / `实用综合教程第三版1` / `实用综合教程` / `实用综合教程1` | 404 | — | 【实】中文 |
| `..._v3 copy` / `_v3(1)` / `_v3 - 副本` / `_v3_1` / `_v3_新` / `_v3_2024` | 404 | — | 【实】OSS 常见副本后缀 |
| `An Integrated Skills Course (1) for Vocational College English_V3` | 404 | — | 【实】括号版 |
| `New Standard Vocational College English_V3` / `New Standard Higher Vocational Public English_V3` | 404 | — | 【实】 |
| `integratedskills1_v3` / `integrated_skills_course_1_v3` / `vocational college english_v3` | 404 | — | 【实】 |

### 1.3 编码 / 规范化试验（全失败）

| 试的编码 | 状态码 | `<Key>` 回显 | 备注 |
|---|---|---|---|
| `%20` | 404 | `an integrated skills ...` | 【实】正常 |
| `+` | 404 | 同上（服务端把 +=>空格） | 【实】 |
| `%NBSP`（U+00A0） | 404 | `<Key>an\xa0integrated...` | 【实】原样回显 |
| `%E3%80%80`（全角空格） | 404 | `<Key>an\u3000integrated...` | 【实】原样回显 |
| 双空格 | 404 | `an  integrated  skills ...` | 【实】 |
| 尾部空格 / 首部空格 / 分号 | 404 | 带空格的 key 原样回显 | 【实】 |
| `%2520`（双重编码） | 404 | `an%20integrated%20...`（字面） | 【实】对照组同样 404，说明不是编码问题 |

**结论：编码方向全错。真实目录名不是这个字符串的任何变换，而是 32 位哈希。**

### 1.4 其它探查方向

| 方向 | 结果 | 证据等级 |
|---|---|---|
| OSS bucket 列表（`?prefix=an&max-keys=100`） | **403 AccessDenied**，`Anonymous is not authorized to perform oss:ListObjects` | 【实】无法枚举 |
| OSS bucket 直连 `sflepcourseware.oss-cn-beijing.aliyuncs.com` | **403**，`Anonymous is not authorized to perform oss:GetObject` | 【实】只走 CDN 白名单 |
| OSS 跨区域（bj/sh/sz/hz/accelerate/internal） | 403 / 400 / 超时 | 【实】换区无解 |
| CDN 8 个 A 记录逐个测（210.38.3.49~56） | 全部：EN-good 200 / JP-good 200 / 2482-bad 404 | 【实】不是某台节点缺文件 |
| 备选域名 DNS 爆破（67 + 20 个候选） | 只有 `centercourseware` / `res` 存在 | 【实】 |
| `res.sflep.com` / `courseres.sflep.com` / `moocres` / `audiores` 等同 key | 全 404 `NoSuchKey`，bucket 名分别为 `flt-res` / `course-res` / `mooc-res` / `sflepaudio-res` | 【实】都是别的桶 |
| `courseappserver.sflep.com`（APP 端门户） | 200，但页面内**零** `centercourseware` / `courseware` 字样 | 【实】 |
| `StudyCourse.aspx` 宿主页（cid=2482，297KB） | **零** `centercourseware` 引用 —— 地址是 ajax 动态取的 | 【实】前端无映射表 |
| `courseinfo.aspx`（837KB） | 零 `main\d+\.html` / `unit_\d+` / `centercourseware` | 【实】 |
| `scoAddr` 的兄弟 action（`getScoAddr`/`scoUrl`/`courseware`/`getcourseware`/`scozip` 等 15 个） | 全返空 body；只有 `getscoinfo` 回 `{"ret":1002,"mess":"未获得进行此项操作的权限"}` | 【实】 |
| 相邻 cid（2479~2490）用同一 scoid | 全 `{"ret":-1}` | 【实】无横向 |
| 未选课的公开课（cid=3661 / 3222） | 页面拿不到 `SelectSCO` id 列表 | 【实】 |
| Wayback CDX | 连接失败 | 【未证】 |
| crt.sh 子域名 | 502 | 【未证】 |
| GitHub 公开实现 | 只提到 `centercourseware.sflep.com`（匿名可读），无 app 模式记载 | 【实】 |

### 1.5 关键线索：`type` 参数枚举

对 `cid=2482 / m-1-2-1` 逐个试 `type` 值【实】：

| `type` | 返回 `addr` |
|---|---|
| 不传 / `""` / `web` | `//centercourseware.sflep.com/an integrated skills course 1 for vocational college english_v3/unit_02/main1.html`（404） |
| **`app`** | **`https://appcourse.sflep.com/a09da8531b50441f90db8bef8bd84d48/unit_02/main1.html`（200）** |
| `ios` / `android` / `pc` / `mobile` / `h5` / `wx` | `//centercourseware.sflep.com/a09da8531b50441f90db8bef8bd84d48/unit_02/main1.html` —— **域名还是老域名，但目录换成哈希了；该组合同样 404**【实】 |

【推】服务端逻辑：`type` 只决定两件事 —— ①用哪个域名（`app`→`appcourse`，其它→`centercourseware`）；②用哪套目录（`app`/`ios`/`android`/`pc`/`mobile`/`h5`/`wx` 都用哈希，不传或 `web` 用原英文名）。
∴ **哈希目录只 appcourse 上有，centercourseware 上没有** —— 这解释了为什么 `ios` 那行仍然 404。

---

## 任务 2：三课 404 率

### 2.1 web 模式（现状代码走的路径）

| 课程 | cid | 抽样节数 | 200 | 404 | 其它 |
|---|---|---|---|---|---|
| 新目标大学英语(第二版)视听说教程3 | 2415 | 5 | **5** | 0 | 0 |
| 新目标大学英语(第二版)视听说教程2 | 2416 | 5 | **5** | 0 | 0 |
| 新目标大学英语(第二版)视听说教程1 | 2417 | 5 | **5** | 0 | 0 |
| **合计** | — | **15** | **15（100%）** | **0** | 0 |

抽样刻意只挑 `crate` 有值（= 真做过题的客观题节），避免"抽查到的都是纯阅读页"这种伪结论。
样例地址与长度【实】：

```
cid=2415  03. Lead-in crate=100  200 len= 8708  .../New Target College English_V2_Video Course 3/data/3/3-1.html
cid=2415  05. Task 1  crate=100  200 len=11920  .../New Target College English_V2_Video Course 3/data/3/4-2.html
cid=2416  06. Task 2  crate=100  200 len= 6064  .../New Target College English_V2_Video Course 2/data/3/4-3.html
cid=2417  03. Lead-in crate= 50  200 len= 4235  .../New Target College English_V2_Video Course 1/data/3/3-1.html
```

### 2.2 对照组

| 目标 | 结果 | 证据 |
|---|---|---|
| 日文 cid=2722 `xinshidaidaxueriyu4/unit_01/main8.html` | 200 / 20,071B | 【实】 |
| 日文同目录 `unit_01/main1/2/9`、`unit_02/main1`、`unit_04/main8` | 全 200 | 【实】 |
| 英文三课 `type=app` | **全 `{"ret":-1}`** | 【实】不支持 |

### 2.3 三课 app 模式为什么返 -1

【推】`ret:-1` 出现在两类情况：①scoid 不存在/不属于该课；②该课没有 app 版课件包。
三课 web 地址是 `index.html#/2/1-1`（SCORM 单页 hash 路由），2482 是 `unit_XX/mainN.html`（pagecontrol 多页）。
两套课件引擎不同：前者是 `sco_main.js` 的 et-* 体系，后者是 `adlcontrols_app.js` 的 pagecontrol 体系。
**只有 pagecontrol 体系的课才有 app 包** —— 与 `welearn_gui.py:1623-1637` 记录的"两套完全不同的课件系统"吻合，只是当时不知道第二套还有第二个域名。

---

## 任务 3：一致性校验结论

### 3.1 前端代码：没有任何一致性校验【实】

| 文件 | 搜 `interactions.length` | 搜 `scaled` | 搜 `校验` / `不正确` | 结论 |
|---|---|---|---|---|
| `../sco_main.js`（377,282 字符） | **0** | 6（全是赋值/绑定，无对账） | **0** / **0** | 【实】只算不验 |
| `tools/lms.js`（62,213 字符，GBK） | 10（全是 `cmi.interactions[n].*` 取值） | 3（`defaultData` 默认值 + `cci.learners` 分支） | **0** / **0** | 【实】只存取不验 |
| `tools/studycourse.html`（4,469 行） | 0 | 0 | 0（只有服务端 msg 的字符串匹配） | 【实】 |

`sco_main.js` 里 `scaled` 的产生逻辑（唯一计算处）：

```js
e = _.reduce(L, function(e,t){ return t.isScored ? e+t.weighting : e }, 0);   // 权重和
r = _.reduce(L, function(e,t){ return t.isScored ? e+t.score     : e }, 0);   // 得分和
n = e > 0 ? Math.round(r/e*100).toString() : "0";                            // scaled
R.scormInfo.score.scaled = n;
```

【实】这段只把 `scaled` **写进 cmi**，不回头检查 `interactions` 数组长度是否够、结果是否与 `scaled` 自洽。
【实】`cmi.score.scaled` 只在 `"objective" === R.type` 时写入（`C()` 函数），非 objective 课时 `scaled` 本就该空 —— 这一点也印证了 `('已完成','无')` 那 40 节 `scaled` 为 88/90 的现象不是异常。

### 3.2 平台回吐的真实数据：8/8 命中"scaled 非 0 + interactions 空"且长期存活【实】

复核时间 2026-12-25 15:18，数据来源 `action=getscoinfo_v7`（平台自己存的那份 cmi 原文）：

| scoid | interactions | score.scaled | completion_status | progress_measure | total_time | completetime |
|---|---|---|---|---|---|---|
| m-1-2-1 | **0** | **83** | completed | 1.00 | 420 | 2026-12-21 10:44:18 |
| m-1-2-6 | **0** | **81** | completed | 1.00 | 420 | 2026-12-21 10:58:24 |
| m-1-2-10 | **0** | **89** | completed | 1.00 | 456 | 2026-12-21 11:05:27 |
| m-1-2-11 | **0** | **88** | completed | 1.00 | 420 | 2026-12-21 11:06:00 |
| m-1-2-12 | **0** | **91** | completed | 1.00 | 420 | 2026-12-21 11:15:43 |
| m-1-2-15 | **0** | **84** | completed | 1.00 | 421 | 2026-12-21 11:17:09 |
| m-1-2-16 | **0** | **80** | completed | 1.00 | 420 | 2026-12-21 11:22:48 |
| m-1-2-17 | **0** | **80** | completed | 1.00 | 420 | 2026-12-21 11:24:13 |

- 【实】8/8 命中，**全部存活 3~4 天**，跨了 12-22、12-23、12-24、12-25 四个日切点。
- 【实】课时列表侧（`scoLeaves`）同样显示 `已完成` + `crate=83/81/89/88/91/84/80/80` —— 两个独立数据源一致。
- 【实】`learncount=1`（没被记成重复学习），`learntime=00:07:01~00:07:38`（约 7 分钟，正常量级）。

### 3.3 反向证据：`crate=0` 的 49 节也是「interactions 空 + scaled=0」

| 分组 | 节数 | interactions | scaled | progress | completion |
|---|---|---|---|---|---|
| 已完成 + crate 80~92 | 23 | **0** | 80~92 | 1.00 | completed |
| 已完成 + crate=0 | 49 | 0（抽样）| 0 | 1 | completed |
| 已完成 + crate=无（非计分） | 40 | 0 | 88/90/85/空 | 1.00 / 1 | completed |
| 未完成 | 135 | 无记录 | — | — | — |

【实】`m-1-2-7`：`interactions=5, scaled=0, crate=0` —— 有 interaction 但全错，平台照样 `已完成`。
【实】`m-1-2-3`：`interactions=0, scaled='' , progress=1, crate=无` —— 非计分节，scaled 为空也 `已完成`。

**∴ 平台对「interactions / scaled / progress / completion 四者的相互关系」没有任何强制约束。**【实】

### 3.4 对 `docs/ROOTCAUSE_rollback.md` 的修正

| 原文档说法 | 本次实测 |
|---|---|
| §0「四字段不可能同时成立，任何重算都会作废」 | 【推】→ **【已推翻】**。8 节实测存活 4 天，含日切。 |
| §2.2「scaled 值域必然 0~100，每个元素来自 interactions」 | 【实】官方算法确实如此，但**平台不校验客户端报上来的值是否符合该算法**。`scaled=900` 那次是被 `fix_score.py` 当成异常主动改回来的，不是平台拒绝的。 |
| §5「T+1 批处理会作废」 | 【未证】没有任何一次观测到"隔天变红"。12-21 的记录 12-25 仍绿。 |

【推】回退的真实机制仍未查明，但**不是** scaled/interactions 对账。原文档 §202 行自己也写了「【推】平台的复核是按天聚合的」，那条推断同样是【推】。

### 3.5 真正会让 `interactions` 落不了库的机制（已有实证）

【实】`docs/PROTOCOL_FORENSICS.md §4.3`：`startsco → setscoinfo` 间隔 ≈ 0 时，服务端返 `{"ret":-1,"msg":"学习数据不正确"}`，**整个 SCORM 包（含 interactions）不落库**，但 `savescoinfo` 可能仍成功 → 表现为"课时已完成但正确率为空"。

【实】cid=2482 那 49 节 `已完成 + crate=0` 完全符合这个画像：
- `learncount=2`（重刷过）
- `learntime` 8~12 分钟（时长记上了）
- `crate=0`（答案没记上）
- `completetime` 集中在 12-19 / 12-24 / 12-25（正是我们跑批的日期）

【推】这 49 节是 `startsco→setscoinfo` 太快被拒，不是"平台查一致性"。

---

## 我试过但没成功的思路

1. **目录名穷举（92 个变体）** —— 方向性错误。真实目录是 32 位哈希，不是英文名的任何变换。
2. **OSS bucket 列表** —— `ListObjects` 被 BucketAcl ImplicitDeny 拒绝，无法枚举 `?prefix=`。
3. **跨区域 OSS** —— bj/sh/sz/hz 全 403，accelerate 400，internal 超时。
4. **CDN 8 个节点逐个查** —— 全部同样行为，不是节点缺文件。
5. **备选域名 DNS 爆破（87 个）** —— 只有 2 个存在（实际 `appcourse` 不在候选词里，靠 `type=app` 才拿到）。
6. **前端找映射表** —— `StudyCourse.aspx`（297KB）和 `courseinfo.aspx`（837KB）都**零** `centercourseware` 引用，地址纯粹靠 ajax 返回。
7. **兄弟 action 探测（15 个）** —— 全返空 body。
8. **相邻 cid 横向** —— 全 `ret:-1`。
9. **Wayback / crt.sh** —— 网络层失败，没拿到数据【未证】。
10. **音频资源** —— `../media/unit02_warmup_a.mp3` 相对 `/hash/unit_02/main1.html` 解析为 `/hash/media/...`，**404**。试了 `media/` / `unit_02/media/` / `unit_02/audio/` / `unit_02/mp3/` / `mp3/` × 4 种文件名 + 3 个备用域名，全 404。**听力题音频路径没找到**【未证】。
11. **日文 cid=2722 复测** —— 两个测试账号的课程列表里都没有 2722，`get_course_info` 无法提取 uid/classid，只能引原始注释里的结论，未独立复核【未证】。

---

## 建议

### A. 立刻可做（改动小、收益直接）

1. **`welearn_get_sco_addr` 增加 app 模式回退。**
   现在的逻辑（`src/welearn_gui.py:1619-1666`）只看 `addr` 形状决定走哪条分支。改成：

   ```
   1) POST scoAddr（原参数）→ 拿 addr
   2) GET addr：
      - 200 → 用这个（现状）
      - 404 且 body 含 NoSuchKey → POST scoAddr 加 type=app，重取
   3) app addr 形如 https://appcourse.sflep.com/<32hex>/unit_XX/mainN.html?<scoid>
      → 这不是 et-* 课件，是 pagecontrol 课件（与日语课同族）
   ```
   注意：**不能无条件加 `type=app`** —— 英文三课会 `ret:-1`。必须"先试 web，404 再试 app"。

2. **解析器要认 pagecontrol 体系，不是 et-* 体系。**
   `parse_sco()` 现在只认 `et-blank`/`et-choice` 等 21 种标签。app 包用的是：
   ```
   <div data-controltype="filling" data-score="10" data-required="">
     <input data-itemtype="input" data-solution="Li Ying" data-index="1">
   <div data-controltype="choice">
   <div data-controltype="fillinglong">
   <div data-controltype="record">      ← 口语
   ```
   答案直接内嵌在 `data-solution`（实测 161/247 节有），**不需要外部题库**。
   题目控制类型实测分布：`filling 37` / `choice 15` / `fillinglong 3` / `record 3` / `playmedia 6`。

3. **不要在 cid=2482 上继续走 web 模式。** 247/247 全 404，不是偶发。

### B. 需要验证才能写进代码的

4. **`startsco → setscoinfo` 的 ≥25s 停留必须保留。** 49 节 `crate=0` 的画像与"太快被拒"高度吻合【推】。修 2482 时不要为了提速把这个砍掉。

5. **先单节验证再放量。** 2482 现在有 49 节 `已完成+crate=0` 待修，正是 `_needs_repair()` 的目标。先拿 1 节（如 `m-1-2-7`，`interactions=5 scaled=0`）在 app 模式下重刷，确认：
   - `setscoinfo` 是否 `ret:0`（不是"学习数据不正确"）
   - `crate` 是否从 0 变成合理值
   - `learncount` 是否仍为 1~2
   - `learntime` 是否只增不减

6. **音频路径待解。** 听力/口语节（`record` 类 3 节、`playmedia` 类）没有音频就无法真正"做完"。目前只确认 HTML 里写的是 `../media/xxx.mp3` 而该路径 404 —— 可能是 CDN 按 referer 或 UA 放行，也可能是另一台媒体服务器。**这一条没解决之前，2482 的听说类节不要硬提交。**

### C. 文档修正

7. **`docs/ROOTCAUSE_rollback.md` §0 的"方程组无解"要降级为【推】并加注"2026-12-25 实测未观察到平台拒绝 scaled≠0 + interactions=[]"**。
   这条推断驱动了 v4.5 把单节拉到 1800 秒（产量砍 2/3），如果它不成立，那次改动的收益是负的。

8. **`docs/PROTOCOL_FORENSICS.md` 补充第三种课件体系。**
   现在只记了 A（SCORM/et-*）和 B（pagecontrol 单域名）。实际是三种：
   - A. `centercourseware/<英文名>/index.html#/N/M-K` + `data/N/M-K.html`（et-*）
   - B. `centercourseware/<英文名>/unit_XX/mainN.html`（pagecontrol，日语课）
   - **C. `appcourse.sflep.com/<32hex>/unit_XX/mainN.html`（pagecontrol，app 包）← 新增**

---

## 附：本次落盘的证据文件

| 文件 | 内容 |
|---|---|
| `docs/recon/_hunt_appcourse_main1.html` | 【实】app 包 unit_02/main1.html 全文（29KB，含全部题目 markup） |
| `docs/recon/_hunt_appsweep_2482.json` | 【实】247 节 app 模式完整扫描（addr/status/len/data_solution/data_score/crate/iscomplete） |
| `docs/recon/_hunt_appaddr_2482.json` | 【实】app 地址映射（8 单元 × 3 节） |
| `docs/recon/_hunt_2482_lessonstats.json` | 【实】247 节课时列表状态（iscomplete/crate/learntime/learncount） |
| `docs/recon/_hunt_completetimes_2482.json` | 【实】23 节 crate 有值 + 49 节 crate=0 的 completetime 明细 |
| `docs/recon/_hunt_cmi_vs_crate_2482.json` | 【实】分桶抽样的 cmi 回读（interactions/scaled/progress/completion） |
| `docs/recon/_hunt_dict1.json` / `_hunt_dict2.json` / `_hunt_titlecase.json` | 【实】92 个目录名变体的试探结果 |
| `docs/recon/_hunt_matrix_a.json` / `_hunt_matrix_b.json` / `_hunt_fileshape.json` | 【实】文件形状 × 15 / 编码变体 × 8 |
| `docs/recon/_hunt_hosts.json` / `_hunt_regions.json` | 【实】域名与 OSS 区域探测 |
| `docs/recon/_hunt_task2_en.json` | 【实】英文三课 15/15 全 200 |
| `docs/recon/_hunt_en_probe.json` / `_hunt_en_probe2.json` | 【实】英文课 web 模式两轮抽样原始数据 |
| `docs/recon/_hunt_sweep_2482.json` / `_hunt_scoaddr_2482.json` | 【实】247 节 web 模式 scoAddr 原始响应（全部同一带空格目录） |
| `docs/recon/_hunt_units_2482.json` / `_hunt_units_en.json` | 【实】单元列表 |
| `docs/recon/_hunt_studycourse_2482.html` / `_hunt_courseinfo_2482.html` / `_hunt_appserver.html` | 【实】三个宿主/门户页存档（均已确认无映射表） |
