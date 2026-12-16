# WeLearn-GUI
[![Release](https://img.shields.io/github/v/release/xuebi0218/welearn-gui)]()
[![License](https://img.shields.io/github/license/xuebi0218/welearn-gui)]()
[![Python](https://img.shields.io/badge/python-3.8+-blue)]()

> 一款面向高校 WE Learn 在线学习平台的可视化辅助学习工具，基于 CustomTkinter 图形界面实现课程学习自动化管理，全程本地运行，保障账号信息安全。
>
![界面](docs/ui_v36.png)

> **v4.4.3 时长回到真实节奏**：上一版把每节拉到 27~33 分钟，依据是「平台每节要 30 分钟」——这是把 `timelitsec=1800`（学时**上限**，学够了就停表）读成了最低要求。实测反例：2416 课 144 节全部完成，学时 3 分 45 秒~5 分 09 秒，中位 4 分 01 秒。本版调回 3~7 / 2~5 / 1~3 分钟，单节上限默认 420 秒。详见 [docs/v4.4.3_notes.md](docs/v4.4.3_notes.md)。
>
> **v4.4.2 时长真随机**：三个档以前给的是固定秒数（代码里上下限填同一个值，选「随机」也永远返回同一个数）。现在改成「基准 ± 波动」的真区间，每节都不一样。<!-- 数值已被 v4.4.3 覆盖 -->
>
> **v4.4.1 三档分开**：平台记两笔账——「完成」的勾好拿，学时是它自己数秒数（客户端报 300 秒只给 5 秒）。三档改为按学时补多少区分，并在每档下面写明代价。
>
> **v4.4 防打回加固**：心跳从 20~32s 改为贴 60s 上限的 48~58s 带稀疏长尾，消除「精准 N 秒」特征；错峰启动放宽到 45s；新增每 12 节长休息；跑完输出「学时账目」。详见 [docs/v4.4_notes.md](docs/v4.4_notes.md)。
>
> **v4.1 进度条重做**：PIL 自绘渐变胶囊条（青→靛→紫），带高光、末端光点与节数刻度；状态换色（琥珀=心跳超时、砖红=疑似中断、青绿=完成）。
>
> **v4.0 运行态重做**：新增「只刷课」模式，进度区换成总览卡（总进度 + 每路单节进度 + 卡住提示 + 结果对账），跑起来就能看清每一路在干什么。
>
> **v3.8 界面重绘**：深海色调 + 渐变装饰条 + 立绘动效；并发 1~8 路可调（实测 4 路各自真实计时、零损耗），三档节奏预设。
>
> **v3.6 起按「真实学时」逻辑工作**：单课时按平台要求（`timelitsec`，通常 18 分钟）自动补齐、边学边心跳、提交后回读校验，单日上限 + 按节冷却。被清记录的原因与对策见 [docs/RISK_ANALYSIS.md](docs/RISK_ANALYSIS.md)。

## 项目介绍

本项目基于 Python 开发，使用 CustomTkinter 构建可视化操作界面，封装了 WE Learn 平台接口，支持刷课（自动完成课程小节 + 解析题目 + 答题记录）和刷时长（心跳保活）两种模式，极大简化重复的人工操作流程。

核心设计特点：
- 纯本地运行，无第三方中转服务器，数据不对外泄露
- 图形化交互界面，零基础用户可直接上手使用
- 多路并行：每路独立会话、各自真实计时，实测 4 路并行零损耗（墙钟 ÷4）
- 安全节奏：单日上限 + 按节冷却，兼顾速度与痕迹
- 学中持续心跳 + 提交后回读校验，时长是否真入账一目了然
- 学习进度实时与官网同步

## 核心功能

1. **账号登录模块**
   - 支持 Cookie 登录（推荐）和账号密码 SSO 登录
2. **课程信息加载**
   - 一键拉取个人所有已选线上课程
   - 区分已完成/未完成学习任务，直观展示进度
3. **刷课并计时** — 完成小节 + 生成答题记录 + 按平台要求补齐学时
4. **只刷课** — 只做题、只写答题记录，不补学时（先把完成度做上去）
5. **仅刷时长** — 心跳保活补学时，不动题目
6. **国际化** — 界面支持中文 / English 切换，深色/浅色主题
7. **运行态可视** — 每路一行：状态点、单节进度、已学/要求时长，卡住 45 秒自动提示
8. **节奏预设与并行** — 安全（推荐）/ 标准 / 极速三档，可调 1~8 路并行，启动前显示预计耗时并二次确认
9. **闸门检测** — 自动识别平台 `isPausing` 锁定与 `checkNoCaptcha` 滑块验证，命中即停下提示人工处理

## 环境依赖

- Python 3.8 及以上版本
- 兼容 Windows / macOS / Linux

### 依赖库

```txt
customtkinter>=5.2
requests>=2.26
Pillow>=9.0
```

## 使用方法

### 方式一：下载 exe（推荐）

**点这里直接到最新版，不用自己找版本号：[下载最新版 exe](https://github.com/xuebi0218/welearn-gui/releases/latest)**

进去在页面下方的 Assets 里点 `WelearnGUI-v4.x.exe`（30 MB 左右），下载完双击就能跑。

> 别下 `Source code.zip`，那是源码不是程序，下错了会解压出一堆文件夹。

### 方式二：源码运行

```bash
pip install customtkinter requests Pillow
python src/welearn_gui.py
```

### 视频教程

两条 v4.5.0 实机录制的短片，直接点开就能看（也在 [v4.5.0 Releases](https://github.com/xuebi0218/welearn-gui/releases/tag/v4.5.0) 的 Assets 里）：

- [使用教程（3 分 02 秒）](https://github.com/xuebi0218/welearn-gui/releases/download/v4.5.0/WeLearn-GUI-v4.5.0-tutorial.mp4) —— 新版主页、按小节勾选、高级设置、开跑收尾
- [常见问题答疑（3 分 25 秒）](https://github.com/xuebi0218/welearn-gui/releases/download/v4.5.0/WeLearn-GUI-v4.5.0-faq.mp4) —— Cookie 怎么取、exe 被拦、源码怎么跑、常见报错

### 登录

1. 浏览器访问 [welearn.sflep.com](https://welearn.sflep.com/) 并登录
2. F12 → Network → 刷新页面 → 复制任意请求的 Cookie 值
3. 粘贴到软件 Cookie 输入框，点击登录

### 交流群

打不开 GitHub、下载慢、或者跑起来报错的，进群问，群里也放着最新的包：

**群号 827947392**

<img src="docs/qq_group.jpg" width="280" alt="交流群二维码">

## 常见问题

**Q：为什么单课时要等十几分钟？**
平台按真实在线时长计学时：`startsco160928` 返回 `timelitsec`（实测 1080 秒），`useSeconds` 不够就不算学完。工具会按差额自动补齐，达标即停表。

**Q：刷完当天显示完成，第二天却没了？**
平台是「当天落完成事件、T+1 跨事件聚合复核」。短时间内集中完成、时长与要求差距过大、心跳断档都会命中复核。对策：用安全档、分几天跑、别一次刷完。详见 [docs/RISK_ANALYSIS.md](docs/RISK_ANALYSIS.md)。

**Q：能不能开多线程加速？**
不能。`studyTicket` 是单账号互斥锁，并发会让各课时互相 `EndSCO`，时长反而丢。v3.6 已强制单并发。

**Q：时长没达标怎么办？**
日志会显示「回读 XXXs / 平台要求 1080s」，再跑一次会自动补齐剩余部分。

## 打包

```bash
pip install pyinstaller
pyinstaller WelearnGUI.spec --clean
```

## 免责声明

本软件完全免费，仅供学习交流使用。

- 严禁任何形式的倒卖、商用行为
- 如您通过付费渠道获得本软件，请立即退款并举报
- 请合理使用本工具，由此产生的一切后果由使用者自行承担

## 致谢

- 界面立绘与动效取自开源桌宠素材 [@linxin666/dsh-pet](https://www.npmjs.com/package/@linxin666/dsh-pet)
  的 `whale-refined` 精灵图（BSD-3-Clause），仅取帧做界面装饰。

## 许可证

MIT License
