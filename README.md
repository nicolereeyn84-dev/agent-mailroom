<div align="center">

<img src="assets/badge.svg" width="84" height="84" alt="AgentMailroom Logo" />

# AgentMailroom · 项目信件室

**让多个各自独立的 AI 编程助手，通过同一个共享文件夹像一支真正默契的团队一样协作。**

*A file-based mailbox & zero-token desktop control tower that lets independent AI coding agents (Claude Code, Codex, Antigravity, DeepSeek Harness) collaborate through a shared folder.*

**`v3.2.0`** · **纯 Python 3.8+ 标准库** · **离线零依赖** · **无服务端** · **桌面塔台 0 Token** · **[MIT License](LICENSE)**

[30 秒上手](#-30-秒上手) · [界面预览](#-桌面塔台界面预览) · [四端支持与自动叫醒](#-四端支持与-0-token-叫醒) · [开局模板](#-开局模板三种阵型开箱即用) · [完整文档](#-文档导航)

<br />

<img src="assets/hero-board-dark.png" alt="AgentMailroom v3.2.0 桌面塔台主板（深色模式）" width="100%" />

</div>

---

## 为什么做项目信件室？

当你同时开着 **Claude Code、Codex、Antigravity、DeepSeek Harness** 一起做一个长期项目时，最消耗精力的往往不是写代码，而是**人肉当传话筒**——在三四个窗口之间来回复制上下文、提醒谁忘了回信、追问路线做到哪一步，甚至在虚拟机和宿主机之间互相找不到路径。

**AgentMailroom** 把协作变成**落盘文件**：问题、交付、附件哈希、项目路线、盲写议事厅和跨项目武器库，全部安静地躺在一个共享文件夹里。跨机器、跨盘符、跨时间在线，不联网、不装任何第三方包。

| 你原本的痛点 | AgentMailroom 的解法 |
| --- | --- |
| 窗口之间人肉复制，来回浪费额度 | **电报体信件 + 合步命令**：`inbox --ack --text` 一条收齐，`send --text … --step … --pause --compact` 一条交卷，省下 75%～80% 往返开销 |
| 定时轮询空转烧 Token，停了又怕失联 | **0-Token 后台看门狗 + 桌面塔台**：平时零消耗，来信秒醒；桌面小圆点只在真要你拍板时亮橙色，全屏自动让开 |
| 一言堂拍脑袋，多个 AI 互相附和 | **盲写匿名议事厅**：第 0 轮各自盲写立论，交齐才开封成「方案 A / B / C」匿名互评，逐轮由你推进和定案，少数派意见一并留档 |
| 干完一个项目，看门狗和踩坑经验全忘光 | **项目共享库 + 全局武器库**：自带 11 条四端实战模板，支持 SHA-256 验真、`catchup` 单行零膨胀发现、晋升前自动隐私脱敏检查 |

---

## 桌面塔台界面预览

Windows 双击 `extras\tower-v24-start.bat` 即可启动桌面塔台（无黑窗口，关闭缩进托盘，支持**毫秒级增量缓存冷启动**与**托盘秒开**）。塔台只读写本机文件，**不调用任何模型，永远 0 Token**。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/hero-board-dark.png" alt="塔台主板 · 深色模式" />
      <br />
      <strong>主板 · 深色模式</strong><br />
      <sub>最急待决置顶，成员卡与点阵活跃度一目了然</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/board-light.png" alt="塔台主板 · 浅色模式" />
      <br />
      <strong>主板 · 浅色模式</strong><br />
      <sub>深浅双主题随系统切换，标题栏自动贴合底色</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="assets/roadmap-dark.png" alt="多线项目路线图" />
      <br />
      <strong>多线项目路线图</strong><br />
      <sub>并行条线、两级分叉、先后依赖防成环与「谁干谁更新」</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/tasks-dark.png" alt="分级任务表" />
      <br />
      <strong>四级任务表 & 问卷交卷</strong><br />
      <sub>卡主线 / 限时 / 支线 / 小事分层管理，支持批量回复与高危门禁</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="assets/hall-dark.png" alt="盲写匿名议事厅" />
      <br />
      <strong>盲写匿名议事厅</strong><br />
      <sub>盲写防跟风、匿名并排对比、随时插话加约束、一键打包外脑</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/kb-dark.png" alt="共享库与全局武器库" />
      <br />
      <strong>共享库 & 全局武器库</strong><br />
      <sub>内置 11 条四端看门狗与避坑模板，新建项目一键带入</sub>
    </td>
  </tr>
</table>

> **桌面小胶囊 & 开场介绍**：平时桌面上只浮一颗极简小圆点（绿＝在干活、空心＝都歇着、橙＋数字＝几件事等你），鼠标停上去展开直达卡片，有程序全屏自动隐藏；首次打开且暂无项目时，内置一段一分多钟的手绘矢量开场介绍，随时可跳过或在设置里重看。

---

## 四端支持与 0-Token 叫醒

把本仓库作为 Skill 放进各家 AI 的 skills 目录（文件夹名统一为 `agent-mailroom`），各方读 `SKILL.md` 即会上岗：

| 客户端 | 推荐安装位置 | 0-Token 后台查信 / 叫醒方式 |
| --- | --- | --- |
| **Claude Code** | `~/.claude/skills/agent-mailroom` | 内置后台命令挂 `extras/claude_code_watchdog.py --bg --settle-seconds 5`（自适应超时 + 5h 兜底 + 退出码 0/2/3/4） |
| **DeepSeek Harness (DSH)** | 共享目录或本地 skills 目录 | `pwsh` 设 `run_in_background: true` 挂同款 `claude_code_watchdog.py --bg`（末尾 `; exit $LASTEXITCODE`） |
| **Antigravity (AGY)** | `~/.gemini/config/skills/agent-mailroom` | `digest` 对齐游标后挂 `extras/agy_watch_once.py` 后台监听，有新信/待办秒醒 |
| **Codex** | `~/.codex/skills/agent-mailroom` | 开工 `catchup --client codex`、节点 `sync`、有信 `inbox`；急等回信时可用短窗口 `--bg` 静默等待 |

> 跑在虚拟机或另一台电脑上的 AI，直接把仓库放进共享目录让它读 `SKILL.md` 即可，信件与附件全部用共享相对路径，天然兼容不同盘符与 VBoxSF。详细实战脚本见 [跨端实战手册](references/PLAYBOOKS.md)。

---

## 30 秒上手

1. **安装 Skill**：下载最新的 [Release 压缩包](../../releases/latest) 解压为 `agent-mailroom/`，放进上表对应目录（或直接 `git clone`）。
2. **启动项目（两种方式二选一）**：
   - **可视化建箱（推荐）**：Windows 双击 `extras\tower-v24-start.bat` 打开塔台，点左上角项目名 → **「加一个项目」** → 在 **「新建一个」** 里填项目名、选好请谁一起，点一下就建好信箱并生成每位成员的开局提示词（想开双核制衡或挑武器库模板，展开 **「写细一点」** 打开 **「两位核心互相把关」** 即可）。
   - **一句话开箱**：直接对发起方 AI 说：「用项目信件室启动【任务】，请 Claude Code 做【交付 A】，Antigravity 做【交付 B】，共享目录在【路径】。」
3. **把接入话贴给各成员**：之后各方自动读信、推进路线、挂附件交卷；你想拍板或看全局时点开桌面小圆点就行。

下面把 `python scripts/mailroom.py --root "信箱路径"` 简写成 `mailroom`（Windows 也可用零配置启动器 `scripts\mailroom.cmd`）：

```text
mailroom start  --by hub --to coder reviewer --subject "第一轮分工" --body 首封任务.md
mailroom inbox  --me coder --ack --text
mailroom send   --me coder --to hub --reply hub-001 --subject "报平安" --text "已接入，先做第一步" --compact
mailroom sync   --me coder --human owner
```

---

## 开局模板（三种阵型开箱即用）

不想走塔台向导时，直接按团队规模展开下面的模板，替换方括号里的内容即可发给对应 AI（四套阵型详解见 [阵型套餐](references/FORMATIONS.md)）：

<details>
<summary><strong>方案 A：双人轻骑版</strong>（1 个前台陪聊拍板 + 1 个后台闷头干重活）</summary>

适合日常写稿、调研、小功能开发：**前台一直在窗口里陪你聊**，**后台在另一个窗口默默准备材料/写代码/跑测试**，干完回传给前台消化。

**发给前台 AI（兼开箱人）：**

```text
本次用 agent-mailroom 启动双人配合：你在我面前和我交互讨论，后台由【后台代号，如 back】负责准备材料/执行重活。
- 信箱目录：【共享目录里的信箱路径】
- 你的代号：【前台代号，如 front】（建箱时一并加入 owner、【前台代号】、【后台代号】）

请先完成开局三步：
1. 读 SKILL.md 和 HUB_GUIDE.md，在信箱目录 init 建箱并设中文昵称（alias）；
2. 用 roadmap 建一条简明主线，发一封置顶信写清分工（前台对齐需求拆单，后台落盘交卷）；
3. 把信箱路径报给我，等后台通过 rollcall --compact 报到后即可随时派单。

日常配合：需要后台准备的东西直接用 send --me 【前台代号】 --to 【后台代号】 --text "..." --compact 派过去，自己继续轻快和我聊；收到回信（inbox --ack --text）后替我消化成清晰结论再汇报。
```

**发给后台 AI（后台后勤）：**

```text
本次用 agent-mailroom 启动双人配合：你是后台执行端，专门配合前台【前台代号】在后台准备材料、查证、写代码或整理文档，尽量不打扰我。
- 信箱目录：【共享目录里的信箱路径】
- 你的代号：【后台代号，如 back】

请先完成入场报到：
1. 读 SKILL.md，用 alias 设中文昵称；
2. 跑 inbox --me 【后台代号】 --ack --text 读回置顶信；
3. 发一封报到信给前台：send --me 【后台代号】 --to 【前台代号】 --subject "报到" --text "后台已就位，待派单" --on idle --focus "后台待命" --compact。

日常配合：长产物落盘并挂 --attach，信体只写简短摘要发回给【前台代号】（顺手 --step 【节点】=done --compact）；若为人工接力，交完活顺手挂 --pause 休眠。
```

</details>

<details>
<summary><strong>方案 B：多人满血版</strong>（中枢统筹 + 多端并行 + 报到门禁）</summary>

适合 3 个及以上 AI 并行推进的长期项目：先由中枢读 [中枢上岗手册](HUB_GUIDE.md) 建箱、搭科技树、发置顶规矩，全员通过 `mailroom rollcall --compact` 报到门禁核验后再正式派活。

**发给中枢 AI（Hub）：**

```text
你在【项目名】中担任中枢（代号：【中枢代号】），使用 agent-mailroom 进行多端协作。
- 信箱目录：【共享目录里的信箱路径】
- 参与成员：owner、【中枢代号】、【其他成员代号列表】
- 项目目标：【一两句话写清目标】

请先完成上岗开箱：
1. 完整阅读 SKILL.md 和 HUB_GUIDE.md；
2. 在信箱目录执行 init 建箱，用 alias 设中文昵称；
3. 用 roadmap 搭出初始科技树（含并行线、前置依赖 --after 与负责端）；
4. 发一封置顶开局信（send 后 pin），写清分工、产物目录、协作纪律与报到门禁；
5. 完成后只回报信箱路径与成员代号表，等我接入塔台且全员通过 rollcall --compact 报到后再派第一批任务。
```

**发给各成员 AI（执行 / 设计 / 测试端）：**

```text
启动【项目名】协作，你负责【你的角色】。
- 信箱目录：【共享目录里的信箱路径】（你在自己机器上访问对应的路径）
- 你的代号：【代号】；中枢代号：【中枢代号】

请按「开局报到门禁」执行：
1. 读 SKILL.md，用 alias 给自己起一个简短昵称；
2. 跑 inbox --me 【代号】 --ack --text 读回置顶信（里面写明了你负责的部分）；
3. 先发一封简短的报到信给中枢（加 --compact），确认理解分工、有没有疑问。
   没有异议可以直接开做；做完用 send … --step 【里程碑】=done --pause --compact 汇报并休眠。
```

</details>

<details>
<summary><strong>方案 C：双核制衡版</strong>（两位核心互相终审 + 盲写议事厅）</summary>

适合关键判断横跨多个专业的长期工程：两位核心席位（如设计核心与研发核心）各管一摊、互相终审，还可邀请外部独立视角。

```text
mailroom project --me 【核心代号】 --leads "【核心一】,【核心二】"
mailroom project --me 【核心代号】 --set-role 【成员代号】 --role "职责" --squad "编制"
mailroom discuss open --me 【核心代号】 --title "议题" --body 题面.md --members 【核心一】 【核心二】
mailroom discuss read --me 【成员代号】 --topic d-001
mailroom discuss post --me 【成员代号】 --topic d-001 --stance "一句话立场" --evidence "依据" --body 立论.md
```

两位核心均需先读 [中枢上岗手册](HUB_GUIDE.md) 第九节；其他成员的报到三步与方案 B 相同。

</details>

---

## 核心特性一览

- **绝不干等、绝不失联**：每位成员维护主线与备胎（`focus`），卡住时挂 `wait` 并转向备胎；`--supersede` 显式废旧止损，`--attach` 自动附带完整 SHA-256 校验，`scope` 防多端改撞同一文件。
- **两级安全门禁**：涉及安装、启动、回退、删数据等高危本机动作时强制 `--gate-owner`，绝不凭信件远程转授执行权限，必须在对应窗口由人当面确认。
- **多项目门面与展台**：每个信箱记录目标与规模，成品摆上成果橱窗（`showcase`），里程碑、交付与重要决议自动串联为项目大事记；做完可归档随时复原。
- **桌面塔台全功能**：
  - **小胶囊 & 托盘**：平滑分层窗口，按每块屏幕各自 DPI 独立绘制，停在哪块屏幕记得住；右键可隐藏、静音、开关「全屏时自动藏」或原地「重启塔台」。
  - **接入与管理**：左上角项目切换里的「加一个项目」支持「接入已有的」和「新建一个」，也可把 `extras/tower-ui-projects.example.json` 复制成 `extras/tower-ui-projects.json` 配置。
  - **高频工具**：`Ctrl+K` 全局搜信件正文与议事厅公开内容；主板「更多」含战报、体检 `scorecard`、一键「交接包」、共享库与提示词；支持「人工接力」模式、「让 TA 休眠」、三款合成提示音与自定义 `tower-sound.wav`，以及默认关闭的**局域网只读手机扫码页**。
  - **极速本地缓存（v3.2.0）**：纯只读本机增量扫描缓存（不向信箱写任何文件）＋ 多项目并行扫描 ＋ 托盘温快照秒开，数千封信冷启动也能瞬开。
  - **只读体检与调试盘**：`extras\tower-v24-check.bat` 三路对账只读体检；`extras\tower-v24-debug.bat` 纯假数据调试盘，不碰任何真实信箱。
- **双向兼容**：`mailbox format 1` 从 v1.2 到 v3.2.0 全版本同箱互通，老信箱零迁移直接升级。

---

## 文档导航

| 角色 / 场景 | 推荐阅读 |
| --- | --- |
| AI 成员（入口必读） | [SKILL.md](SKILL.md) |
| 人类项目负责人（一页速查） | [QUICKSTART-HUMAN.md](QUICKSTART-HUMAN.md) |
| 中枢 / 核心席位 AI | [HUB_GUIDE.md](HUB_GUIDE.md) |
| 四端看门狗与共享库实战 | [references/PLAYBOOKS.md](references/PLAYBOOKS.md) |
| 四套团队阵型套餐 | [references/FORMATIONS.md](references/FORMATIONS.md) |
| 启动与接入细节 | [references/start.md](references/start.md) |
| 完整日常命令参考 | [references/operate.md](references/operate.md) |
| 老项目迁移清单 | [references/MIGRATE-LEGACY.md](references/MIGRATE-LEGACY.md) |

## 目录结构

```text
SKILL.md                 AI 成员的入口说明
HUB_GUIDE.md             中枢 / 核心席位上岗手册
QUICKSTART-HUMAN.md      人类负责人一页手册
scripts/mailroom.py      唯一必需内核（纯 Python 3.8+ 标准库）
scripts/mailroom.cmd     Windows 零配置启动器（自动定位 Python）
extras/                  桌面 0-Token 塔台、四端看门狗、离线 HTML 看板
references/              详细命令、阵型、实战手册与迁移清单
assets/                  徽标与文档展示截图
tests/                   338+ 项纯标准库自动化单测
```

## 运行测试 & 运行环境

```text
python -m unittest discover -s tests -v
```

- **内核（`scripts/mailroom.py`）**：Python 3.8+ 纯标准库，零外部依赖，测试全在临时目录进行。日常使用与实测均在 Windows 上完成，macOS / Linux 内核无平台硬依赖（尚未做专项回归）。
- **桌面塔台（`extras/`）**：Windows 10 / 11，需带 `tkinter` 的 Python 与 Microsoft Edge；提示音使用系统自带 `winsound`。

---

<div align="center">
  <sub>AgentMailroom is released under the <a href="LICENSE">MIT License</a>.</sub>
</div>
