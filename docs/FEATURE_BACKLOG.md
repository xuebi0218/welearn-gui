# FEATURE BACKLOG · 还能加什么（v4.2 基线 · 收敛版）

> 判断原则：**先问"这条会不会提高学时的真实入账率 / 降低被复核概率"，再问"好不好做"。**
> 凡是只让界面更花哨、却提高完成密度或绕过平台闸门的，一律进「不要做」。
> 成本口径：以当前单文件 `src/welearn_gui.py`（约 3100 行）为尺，
> 小 ≈ 半天内 / 中 ≈ 1~2 天 / 大 ≈ 需要拆文件或引入新依赖。

---

## 0. 现状基线（已实现，不要当待办写）

先确认这些**已经有了**，避免重复立项：

| 能力 | 实现位置（函数名） |
|---|---|
| 三种模式：刷课并计时 / 只刷课 / 仅刷时长 | `_on_start_task()`、`_curriculum_worker()`、`_time_worker()` |
| Cookie 登录 + 账号密码 SSO 登录 | `parse_cookie_string()`、`welearn_validate_session()`、`welearn_password_login()` |
| 多路并行 1~8、每路独立 Session、错峰启动 | `_clone_session()`、`_curriculum_worker.lane()`、`_time_worker.lane()` |
| 按平台 `timelitsec` 自适应补齐缺口 | `welearn_sco_requirements()`、`welearn_curriculum_submit()` |
| 单节上限 `lesson_cap` + 全局 `DURATION_CAP=1800` | `_on_cap_change()`、`welearn_curriculum_submit()` |
| 心跳 20~32s + 达标即停表 + 结束补心跳 | `HEARTBEAT_MIN/MAX`、`welearn_heartbeat_full()`、`welearn_curriculum_submit()` |
| **停止即落库**（停止分支也发心跳 + setscoinfo/savescoinfo） | `welearn_curriculum_submit()` 的 `final_reached` 收尾段 |
| **提交后回读校验**（含 3s 后补读一次） | `welearn_verify_learntime()` |
| **结果对账卡**（本次入账秒数 / 成功失败 / 失败清单） | `_show_result_card()`、`_handle_message()` 的 `lane_done` 分支 |
| 每路状态卡 + 五态判定（等待心跳 / 心跳超时 / 疑似中断 / 完成 / 学习中） | `_ensure_lane_row()`、`_render_lanes()` |
| 渐变进度条 + 节数刻度 + 百分比 + ETA | `GradientBar`、`set_ticks()`、`_handle_message()` 的 `progress` 分支 |
| 节奏三档预设 + 每 N 节休息 + 单日上限（**仅本次运行生效**） | `PRESETS`、`_on_preset_change()`、`_curriculum_worker()` |
| 闸门检测 `isPausing` / `checkNoCaptcha`（命中即全局停） | `welearn_check_gates()` |
| 未学满不谎报 completed（`incomplete` + `progress_measure`） | `welearn_curriculum_submit()` 的 `cstatus_val` |
| 日志三色 + 500 行裁剪 + 手动导出 | `_setup_log_tags()`、`_log()`、`_export_log()` |
| 主题 / 语言 / 免责声明 / 检查更新（仅打日志） | `_on_theme_change()`、`_on_lang_change()`、`_show_disclaimer()`、`_on_check_update()` |
| 版本号单一来源 + 版本化打包 + `--zip` | `APP_VERSION`、`tools/build.py` |
| 运行中禁止关窗、停止按钮 1s 内响应 | `_on_close()`、`_sleep_interruptible()` |
| 快捷键 Ctrl+Enter 开始 / Esc 停止 | `__init__()` 的 `bind()` |

**注意两处名不副实**（后面 D 类会提）：
- 「单日上限 24 节」只是把**本次列表**截到 24 节，重开程序就归零。
- README 写「中英切换」，实际只有 4 个导航按钮和窗口标题会变，正文全中文。

---

## A. 稳定性 / 可观测（不提高收益，但决定"出问题时能不能救回来"）

### A1 单实例锁
- **价值**：两个实例同时跑同一账号会撞 `studyTicket` 互斥，互相踢下线，学时会整段丢；这类"并发互踢"本身就是风控命中项。
- **成本**：小（`ctypes.windll.kernel32.CreateMutexW` + `GetLastError()==183`，约 20 行）
- **位置**：`src/welearn_gui.py` · `__main__` 入口前新增 `_acquire_single_instance()`，失败时提示并退出
- **风险**：无。不触碰任何请求，只减少并发。

### A2 崩溃与未捕获异常落盘
- **价值**：`--windowed` 打包后 stderr 直接丢弃，用户只会说"闪退"，没有栈就没法定位，现在只能靠猜。
- **成本**：小（`sys.excepthook` + `threading.excepthook`，写 `~/.welearn/crash-<时间>.log`）
- **位置**：模块级新增 `_install_crash_hooks()`；在 `WelearnApp.run()` 之前调用
- **风险**：无。**前提是脱敏**——异常串里可能带完整请求参数，落盘前要滤掉 Cookie / `uid`。

### A3 运行日志自动落盘 + 分级过滤
- **价值**：现在日志只活在 Textbox 里、超 500 行就被裁；想复盘"哪节回读不足、哪次心跳失败"必须用户当时就点了导出。
- **成本**：小（按运行写 `~/.welearn/logs/run-<日期>-<模式>.txt`；顶部加「全部 / 仅关键 / 仅错误」下拉）
- **位置**：`WelearnApp._log()`、`_export_log()`、`_setup_log_tags()`、`_build_sidebar()` 的日志头
- **风险**：无。同样要脱敏；写盘按行追加，别每行 fsync。

### A4 心跳失败连续判定（该路熔断）
- **价值**：目前 `welearn_heartbeat_full()` 把失败吞成 `ok=False`，主循环照样累加 `elapsed`——**本地在数秒、服务端没记**，正是 195s 心跳只记 151s 那类损耗的来源。连续失败就应停下如实落库，而不是继续空转。
- **成本**：中
- **位置**：`welearn_curriculum_submit()`（心跳返回值当前未使用）、`_time_one()`、`_render_lanes()`（展示连续失败次数）
- **风险**：正向。熔断只是少空转，不增加任何请求密度。

### A5 多路会话一致性修正
- **价值**：`_time_one()` 的心跳与收尾仍用 `app.session`，而 `_curriculum_worker.process_one()` 已经正确用 lane 的 session。多路同账号时 Cookie 池/连接池混用，理论上会出现"两种指纹在一个会话里打架"。
- **成本**：小（三处 `app.session` → `session`）
- **位置**：`src/welearn_gui.py` · `_time_one()`（心跳、结束心跳、`welearn_time_finalize()` 三处）
- **风险**：正向，但必须回归 4 路实测（目标仍是各 +61s 零损耗）。

### A6 运行中锁定全部参数控件
- **价值**：`_set_running()` 只锁了登录/刷新/课程/单元/开始；预设、正确率、时长、并发、单节上限仍可改，用户以为改了生效、本轮其实没变，最后怪"参数没用"。
- **成本**：小
- **位置**：`_set_running()`、`_on_preset_change()`、`_on_cap_change()`、`_on_rate_mode_change()`、`_on_time_mode_change()`
- **风险**：无。

### A7 关窗改为「优雅停止」而不是拒绝关闭
- **价值**：现在运行中点关闭会被直接 return 挡回去，用户以为程序卡死，往往直接任务管理器强杀——当前那一节就白等了。正确做法是弹一句"正在收尾落库"并走 `_on_stop()` 的同一路径。
- **成本**：小
- **位置**：`_on_close()`、`_on_stop()`
- **风险**：中性。停止路径本身已有收尾心跳，不会丢已学时长。

### A8 网络错误分类与退避
- **价值**：`welearn_*` 大量 `except: pass`，日志只有一行 `[异常]`，分不清是会话过期（401）、超时还是闸门，用户拿着日志也判断不了该重登还是该等。
- **成本**：中
- **位置**：`_last_json()` / `_text()` 周边、`welearn_validate_session()`、`_collect_lessons()`
- **风险**：低。**退避上限不能碰到 60s 心跳硬上限**，否则那条时长照样作废。

---

## B. 效率（直接决定"今晚能不能跑完、跑完算不算数"）

### B1 日配额账本（跨运行累计）
- **价值**：`daily_lesson_cap` 只是"本次取前 N 个"，重开程序就重置。「短时间集中完成」是复核第一特征，现在的"单日上限"其实不成立。
- **成本**：小~中（`~/.welearn/quota-YYYY-MM-DD.json`，按日期 + uid 记"今日已提交节数/已入账秒数"，启动时读、每节成功即写）
- **位置**：`_load_config()` / `_save_config()`、`_curriculum_worker()` 的 `daily_cap` 分支、`_on_start_task()` 的确认弹窗文案
- **风险**：正向。纯本地账本，不发任何请求。

### B2 失败节一键重跑
- **价值**：结果卡已经列出 `_fail_list` 并写了"可单独重跑这几节"，但**没有入口**，用户只能自己记住节名再翻单元。这是本清单里"投入最小、体验落差最大"的一条。
- **成本**：小（`lane_done` 里把 `scoid` 一起收进 `_fail_list`，结果卡加一个按钮，`_curriculum_worker()` 支持传入 scoid 白名单）
- **位置**：`_show_result_card()`、`_handle_message()` 的 `lane_done` 分支、`_curriculum_worker()`
- **风险**：无。节奏、心跳、上限完全沿用原逻辑。

### B3 并发自适应降路
- **价值**：多开时如果回读增益系统性低于目标（比如 4 路里每路只入账 70%），**减一路比再加一路更快拿到真实学时**。
- **成本**：中（统计每路"回读增益/目标"，连续 2 节低于 60% 触发降路）
- **位置**：`_curriculum_worker.lane()`、`_handle_message()` 的 `lane_done` 统计、`_render_lanes()`
- **风险**：正向。降密度、提入账率，与风控方向一致。

### B4 课时排序策略（缺口优先 / 短线优先）
- **价值**：同样 24 节，先做"还差 5 分钟"的，当天总进度达标更早，剩下留到明天。
- **成本**：小
- **位置**：`_collect_lessons()`、`_curriculum_worker()` 里 `all_lessons` 的排序处
- **风险**：无单节风险，但"先易后难"会让完成时间点更集中，**必须配合 B1 一起上**。

### B5 开始前干跑预估（只读）
- **价值**：现在只有"单节 X 分钟 × N 路"的粗估。能列出每节剩余缺口秒数与总缺口，用户才知道今晚跑不跑得完、要不要只做某单元。
- **成本**：中
- **位置**：`_collect_lessons()`、`_update_estimate()`、新增 `_estimate_gap()`
- **风险**：**只能用 `welearn_get_lessons()` 的只读 `learntime`**；预估阶段绝不能调 `startsco160928`——它会真开会话，且 `startsco`→`setscoinfo` 墙钟差≈0 正是"学习数据不正确"的触发面。

### B6 失败处理三态（自动重试一次 / 停下问我 / 跳过继续）
- **价值**：长任务里某一节反复失败会一直占着一路，现在只能等整轮跑完看汇总。
- **成本**：中
- **位置**：`_curriculum_worker.process_one()`、`_handle_message()`
- **风险**：重试必须**硬限 1 次**，否则就是 RISK_ANALYSIS 明确禁止的"失败重试爆炸"。

### B7 课程 / 单元结构本地缓存（5 分钟）
- **价值**：反复刷新不再重复打 `getlesson`，弱网下体验差别明显。
- **成本**：小
- **位置**：`thread_refresh_courses()`、`thread_fetch_units()`
- **风险**：低。缓存过期会显示旧的完成状态，必须留一个显式「强制刷新」。

---

## C. 交付与分发（让用户"下得到、装得上、信得过"）

### C1 发布校验和
- **价值**：37MB 的 onefile exe，用户没法确认下载完整或没被替换；`hashlib` 在文件头已 import 但从未使用。
- **成本**：小（`tools/build.py` 输出 `dist/SHA256SUMS.txt`，与 zip 一起发）
- **位置**：`tools/build.py`
- **风险**：无。

### C2 构建信息进关于页
- **价值**：报 bug 时用户能直接给出版本 + 构建时间 + 提交短哈希，省掉一轮"你下的是哪版"。
- **成本**：小（build 时生成 `build_info` 常量或写进 `--version-file`）
- **位置**：`tools/build.py`、`WelearnApp._build_settings_page()`
- **风险**：无。

### C3 真正的检查更新 + 下载引导
- **价值**：`_on_check_update()` 现在只把 `tag_name` 打进日志，而且仓库还没有 release，非 200 时永远提示"仓库尚未设置"——这个按钮目前是装饰。
- **成本**：中
- **位置**：`_on_check_update()`、`_build_settings_page()`
- **风险**：**别做热替换**。正在运行的 onefile exe 无法覆盖自身（PermissionError），正确姿势是"下载到 temp → 提示下次启动替换 → 保留 `.old` 回滚"。

### C4 绿色版 / 免安装（配置跟随 exe）
- **价值**：配置固定写 `~/.welearn_config.json`，换机器/换盘就丢设置，"解压即用"体验不完整。
- **成本**：小（`--portable` 时 `CONFIG_PATH` 落到 exe 同级；不可写则回退用户目录）
- **位置**：`CONFIG_PATH` 定义处、`_load_config()` / `_save_config()`、`tools/build.py`
- **风险**：无。注意 onefile 的 `sys.executable` 目录可能是 Program Files（只读），必须有回退。

### C5 误报处理与代码签名
- **价值**：PyInstaller onefile + 会主动发网络请求，最容易撞 Defender / SmartScreen。这是分发环节最大的摩擦，比任何 UI 功能都影响留存。
- **成本**：大（签名证书）／小（误报申诉 + 文档 + 首启说明）
- **位置**：无代码位置（`docs/` 说明 + `tools/build.py` 产物说明）
- **风险**：无。与刷课成功率无关。

### C6 发布一条龙脚本
- **价值**：build → zip → sha256 → release note 模板，一条命令出齐，少一次"忘了打 zip / 忘了改 notes"。
- **成本**：小（`tools/build.py --release`）
- **位置**：`tools/build.py`
- **风险**：无。顺带把 `docs/v4.2_notes.md` 补上——现在 `--zip` 引用了它但文件不存在，会被静默跳过。

---

## D. 用户体验（锦上添花，排在 A/B 之后）

### D1 最小化到托盘 + 完成气泡
- **价值**：长任务要跑几小时，现在必须占着任务栏；托盘能给"完成 / 闸门命中"即时反馈。
- **成本**：中（新增依赖，打包要加 hidden-import）
- **位置**：新增 `_setup_tray()`，挂 `_on_close()` / `_on_stop()` / `_show_page()`
- **风险**：托盘的「退出」必须复用 `_on_stop()` 的收尾逻辑，否则会绕过"停止即落库"。

### D2 完成通知（webhook / Server酱 / TG）
- **价值**：无人值守跑完能立刻知道，而不是第二天才发现卡在滑块闸门。
- **成本**：小~中
- **位置**：`_handle_message()` 的 `curriculum_complete` / `time_complete` 分支、`_build_settings_page()` 配置项
- **风险**：外发内容**只放统计数字**（节数 / 入账秒数 / 失败数），绝不能带 Cookie、uid、课程名或节名。

### D3 每路卡补「最后心跳 / 失败次数 / 已入账」
- **价值**：现在只显示 `elapsed/target` 和 idle 秒数，看不出"在数秒但没入账"——而这恰恰是最该被发现的状态。
- **成本**：小
- **位置**：`_ensure_lane_row()`、`_render_lanes()`、`_handle_message()` 的 `lesson_progress` / `lane_done`
- **风险**：无。

### D4 结果报告导出（CSV / 复制摘要）
- **价值**：用户要自己核对或留证，逐节 `loc / 目标 / 实际 / 回读 / 成败` 比截图有用得多。
- **成本**：小
- **位置**：`_show_result_card()`、`_handle_message()` 的 `lane_done`（累积明细）
- **风险**：无。

### D5 完整 i18n，或诚实降级
- **价值**：README 宣称中英切换，实际只有导航和标题变。要么补齐 `T` 字典（正文全是字面量，成本大），要么把 README/关于页措辞改成"部分界面支持英文"。
- **成本**：大（补齐）／小（改措辞）
- **位置**：`_refresh_labels()`、`_build_home_page()`、`_build_settings_page()`、`_build_help_page()`
- **风险**：无。

### D6 危险设置二次确认（极速档 / ≥6 路）
- **价值**：极速预设自己都写着"被打回概率很高"，但点一下就切；≥6 路现在只写一行日志警告，不拦。
- **成本**：小
- **位置**：`_on_preset_change()`、`_on_start_task()` 的 `>4` 分支
- **风险**：正向。

### D7 配置持久化补全 + 「已载入上次配置」提示
- **价值**：现在只存 `lang / appearance / preset / daily_cap / lesson_cap / rate / ratio_random`；时长范围、并发、上次选的课程都不存，每次重开都要重设一遍。
- **成本**：小
- **位置**：`_save_prefs()`、`__init__()`、`_build_home_page()` 底部提示
- **风险**：无。**Cookie 绝不落盘**（当前也没落，保持这个决定）。

### D8 帮助页补「什么时候该停」
- **价值**：闸门和隔天复核机制用户看不懂，被锁了还在硬跑，结果把已有记录一起搭进去。
- **成本**：小
- **位置**：`_build_help_page()`
- **风险**：正向。

---

## 这周就该做的 3 条

1. **A1 单实例锁**（半天，20 行）
   理由：这是唯一一条"不做就可能整晚白跑"的缺陷。双开 = `studyTicket` 互踢 = 学时不入账，而且是纯本地修复、零风控风险。
2. **B1 日配额账本**（半天）
   理由：现在的"单日上限"是假的，重开程序即归零。真账本是把"短时间集中完成"这个最强复核特征真正压下去的最低成本手段，且完全本地。
3. **B2 失败节一键重跑**（半天）
   理由：UI 文案已经承诺"可单独重跑这几节"，功能却没有——这是承诺与实现的落差；实现只要把 `scoid` 收进 `_fail_list` 再加一个按钮，复用现有 worker，不引入任何新节奏。

> 三条加起来约 1.5 天，全部不新增依赖、不改协议、不提高请求密度。做完再谈 A2/A3（可观测）和 C1/C2（分发）。

## 不要做的 3 条

1. **不做滑块自动识别 / 代理池换 IP 绕过 `checkNoCaptcha`**
   平台这两道闸门是**服务端判定**，不是前端小游戏。自动过滑块成功率低，失败一次反而更快触发 `isPausing` 锁定；代理池还会让"同账号短时间多 IP 跳变"变成新的复核特征。收益为负，且把工具从"节奏克制的辅助"变成"正面对抗风控"，与 `docs/RISK_ANALYSIS.md` 整篇对策相反。

2. **不做多账号批量托管 / 账号池轮换**
   `studyTicket` 单账号互斥是协议层的硬约束，批量只能靠同机同 IP 高密度硬顶——这正是校级人工复核最典型的命中形态。更现实的问题是：免费开源工具一旦带账号池，必然被拿去倒卖，和启动时的免责声明直接冲突。

3. **不做"更极速"档（单节压到 60~120s）和并发 10+**
   学时物理下界由服务端授予算法决定，客户端上报本来就不被信任。60~120s 完成 1080s 的要求，是 `docs/RISK_ANALYSIS.md` 里排第一的"时钟流速异常"特征；结果不是更快，而是隔天整批回滚——比老老实实跑三晚更慢。同理，`ui_ref_survey.md` 里明确不建议的环形总览、甘特图也不做（总进度条 + 每路 mini bar 已经够用）。

---

## 附：优先级总表

| 编号 | 名称 | 类别 | 成本 | 是否影响成功率 | 建议批次 |
|---|---|---|---|---|---|
| A1 | 单实例锁 | 稳定 | 小 | ↑（消除互踢） | 本周 |
| B1 | 日配额账本 | 效率 | 小~中 | ↑（降密度） | 本周 |
| B2 | 失败节一键重跑 | 效率 | 小 | ↑（少浪费一路） | 本周 |
| A4 | 心跳失败熔断 | 稳定 | 中 | ↑（防空转） | 下批 |
| A5 | 多路会话一致性 | 稳定 | 小 | ↑（同指纹） | 下批 |
| A2 | 崩溃落盘 | 稳定 | 小 | — | 下批 |
| A3 | 日志落盘 + 分级 | 稳定 | 小 | — | 下批 |
| A7 | 关窗优雅停止 | 稳定 | 小 | ↑（不白等） | 下批 |
| B3 | 并发自适应降路 | 效率 | 中 | ↑ | 观察后 |
| B6 | 失败三态 | 效率 | 中 | ↑（限 1 次） | 观察后 |
| C1 | SHA256 | 分发 | 小 | — | 顺手 |
| C2 | 构建信息 | 分发 | 小 | — | 顺手 |
| C4 | 绿色版配置 | 分发 | 小 | — | 顺手 |
| C3 | 真检查更新 | 分发 | 中 | — | 排期 |
| D2 | 完成通知 | 体验 | 小~中 | — | 排期 |
| D3 | 每路补入账/心跳 | 体验 | 小 | — | 排期 |
| D1 | 托盘 | 体验 | 中 | — | 排期 |
| A6/A8/B4/B5/B7/D4~D8 | 其余条目 | — | — | — | 有空再说 |
| C5 | 签名 | 分发 | 大 | — | 看下载量 |
| D5 | 完整 i18n | 体验 | 大 | — | 改 README 代替 |

---

## E. 已评估 · 暂缓（2026-12-15：现在不做，以后可能做）

### E1 做题留痕（答题记录）· v4.6.0 候选
- **价值**：平台学习记录里逐题看到作答（对/错、正确率），补上现在只有「完成度 + 时长」的第三笔账。
- **结论**：能做，代码已有一半（`parse_sco_questions` / `generate_interactions` / `setscoinfo` 带 interactions）；但已交小节 `interactions` 为空，需先 P0 实测定位。
- **代价**：每节 1~3 分钟（与 30~45 秒/节不可兼得）、作答要像人、不可逆、无题小节留不了、抽检面变大。
- **状态**：计划见 [PLAN_answer_trace.md](PLAN_answer_trace.md)；待用户拍板 3 个点后启动 P0。
