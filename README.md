# AgentMailroom · 项目信件室

让几个各自独立的 AI 对话（Codex、Claude Code、Antigravity 等）通过**同一个共享文件夹**协作做一个项目。问题、回答、决定都写成信，落成文件。各方可以在不同机器、不同盘符、不同时间在线。

A file-based mailbox that lets several independent AI coding agents work on one project through a shared folder. Pure Python standard library, offline, no server.

- 纯 Python 3.8+ 标准库，不联网，不装依赖，没有服务端。
- 信箱就是一个文件夹，放进网盘、共享盘、虚拟机共享目录都能用。
- 以一个 Skill 的形式安装，各家 AI 读 `SKILL.md` 就会用。

## 亮点

**不干等，不失联。** 每个成员有主线和备胎；被别人卡住时挂一条等待，转去做备胎。谁读了哪封信、谁在等谁，都有记录可查。

**该打扰人的才打扰。** 需要用户拍板的事分四档：卡主线、限时、推进支线、顺手小事。只有第一档会让桌面上的小胶囊变色。高危的本机动作（安装、启动、回退、删数据）不能凭一封信授权，必须由用户到执行端的窗口当面说。

**一张路线图管全局。** 中枢用 `roadmap` 维护多条并行线、分叉小线、里程碑四态和跨线的先后依赖。成员交卷时顺手推进自己那一步，成果自动进账本。

**省额度，不降质。** 收信一条命令（`inbox --ack --text`），交卷一条命令（`send --text … --step … --pause --compact`）。信走电报体，长内容放附件并自动带哈希。

**桌面塔台，不花一个 Token。** 一粒常驻的小胶囊加托盘图标，点开是指挥屏：成员状态、分层任务表、路线轨道图、信件。可以在待办卡里直接回一句，可以让某个成员休眠，新出现卡线的事时轻轻响一声（可一键静音，音色和音量在设置里选）。只读本地文件，不调用任何模型。

**新旧信箱互通。** 新脚本能直接用在旧版本建的信箱上，反过来也行。

## 30 秒上手

1. **装上。** 把这个仓库整个放进各家 AI 的 skills 目录，文件夹名用 `agent-mailroom`：

   | 端 | 位置 |
   | --- | --- |
   | Claude Code | `~/.claude/skills/agent-mailroom` |
   | Codex | `~/.codex/skills/agent-mailroom` |
   | Antigravity | `~/.gemini/config/skills/agent-mailroom` |

   跑在虚拟机或远端的那一方，把仓库放在共享目录里、让它读 `SKILL.md` 也行。

2. **对发起方说一句话。** 例如：「用项目信件室启动【任务】，请 Claude Code 做【交付 A】，Antigravity 做【交付 B】。共享位置是【项目目录】。」

3. **把接入话贴给每个收件人。** 发起方会给每个收件人一段话，贴进那个收件人准备干活的对话里。两边盘符不同很常见，告诉它本机路径即可。

之后各方自己读信、开工、回信。你想看全局时双击 `extras\tower-v24-start.bat` 打开塔台（Windows）。

下面把 `python scripts/mailroom.py --root "信箱路径"` 简写成 `mailroom`。Windows 上也可以用 `scripts\mailroom.cmd`，它会自己找一个能用的 Python。

```text
mailroom start --by hub --to coder reviewer --subject "第一轮分工" --body 首封任务.md
mailroom inbox --me coder --ack --text
mailroom send  --me coder --to hub --reply hub-001 --subject "报平安" --text "已接入，先做第一步" --compact
mailroom sync  --me coder --human owner
```

## 两种开局模板（双人版 / 多人满血版）

不知道怎么开第一枪时，直接按规模选下面两套提示词复制发给对应 AI（只换方括号里的内容）：

### 方案 A：双人轻骑版（1 个前台交互 + 1 个后台准备）

适合日常写稿、调研、小功能开发：**前台一直在窗口里陪你聊、拍板**，**后台在另一个窗口默默准备材料/写代码/跑测试**，干完回传给前台消化，不打扰你的主对话节奏。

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

### 方案 B：多人满血版（中枢调度 + 多端并行 + 报到门禁）

适合 3 个及以上 AI 并行推进的长项目：先由**中枢**读 [中枢上岗手册](HUB_GUIDE.md) 建箱、搭科技树、发置顶规矩，再让各成员完成**报到门禁**，中枢用 `mailroom rollcall --compact` 核验全员到齐后再正式派活——第一分钟就能拦住路径不通、走错信箱、漏读规矩的问题。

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

**发给各成员 AI（执行/设计/测试端）：**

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

报到三步对应的命令：

```text
mailroom alias --me 【代号】 --name "昵称"
mailroom inbox --me 【代号】 --ack --text
mailroom send  --me 【代号】 --to 【中枢代号】 --subject "报到" --text "昵称已设，置顶信已读，分工清楚，开做" --compact
```

中枢用 `mailroom rollcall --compact` 核对：每个成员是否设了昵称、读了置顶信、至少发过一封信。

## 桌面塔台

Windows 上双击 `extras\tower-v24-start.bat`。没有黑窗口；关掉指挥屏后它缩进托盘，退出在托盘图标或小胶囊的右键菜单里。

- **接入信箱**：在指挥屏左上角的项目切换面板里点「＋ 接入新信箱」（只有一个项目时，项目名旁边也有一个「＋」），填名字和信箱文件夹的路径。也可以把 `extras/tower-ui-projects.example.json` 复制成 `extras/tower-ui-projects.json` 再填。
- **人工接力**：靠你手动传话的项目，在切换面板里打开「人工接力」。成员有信没读不会被标成卡住。
- **让成员休眠**：成员卡右上角「…」里的「让 TA 休眠」，要点两次确认。
- **提示音**：新出现卡主线的事或要你当面授权的事时响一声，同一件事只响一次。顶栏、托盘右键、小胶囊右键都能一键静音。
- **设置**：顶栏右边的设置按钮。可以填你想被怎么称呼（空着就叫「用户」）；提示音有三款内置音（叮咚、水滴、风铃）和轻、中、响三档音量，可以选哪些事会响、设免打扰时段。想用自己的声音，把 `.wav` 命名为 `tower-sound.wav` 放进塔台的本机记录目录（Windows 上是 `%LOCALAPPDATA%\AgentMailroomTower`），再在设置里选「自己的文件」。设置只存在这台电脑上。
- **只看不写**：`extras\tower-v24-check.bat` 做只读体检；`extras\tower-v24-debug.bat` 用假数据看界面。

塔台只读信箱里的文件，写入只有几种由人发起的轻动作（回一句、消待办、让成员休眠），而且都通过 `scripts/mailroom.py` 完成。

## 文档

| 给谁看 | 文件 |
| --- | --- |
| AI 成员（入口） | [SKILL.md](SKILL.md) |
| 用户（项目负责人） | [QUICKSTART-HUMAN.md](QUICKSTART-HUMAN.md) |
| 担任中枢的 AI | [HUB_GUIDE.md](HUB_GUIDE.md) |
| 启动和接入的细节 | [references/start.md](references/start.md) |
| 日常命令 | [references/operate.md](references/operate.md) |
| 三套阵型 | [references/FORMATIONS.md](references/FORMATIONS.md) |
| 旧项目迁移 | [references/MIGRATE-LEGACY.md](references/MIGRATE-LEGACY.md) |

## 目录

```text
SKILL.md                 AI 成员的入口说明
HUB_GUIDE.md             中枢上岗手册
QUICKSTART-HUMAN.md      用户一页手册
scripts/mailroom.py      内核（唯一必需的文件）
scripts/mailroom.cmd     Windows 启动器，自动找 Python
extras/                  可选外围：桌面塔台、后台等信脚本、离线看板
references/              详细文档
tests/                   单元测试
```

## 运行测试

```text
python -m unittest discover -s tests -v
```

测试只用标准库，全部在临时目录里进行。

## 环境

- 内核：Python 3.8 及以上，只用标准库，没有平台专用的依赖。日常使用和测试都在 Windows 上，macOS 和 Linux 还没有专门验证过。
- 塔台：Windows 10 / 11，需要带 tkinter 的 Python 和 Microsoft Edge。提示音用系统自带的 `winsound`。

## 许可

[MIT](LICENSE)
