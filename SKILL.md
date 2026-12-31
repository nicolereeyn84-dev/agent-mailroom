---
name: agent-mailroom
description: 为共享项目中的多个 AI 聊天建立持久文件信箱，或处理其中的投信、按收件人查信、读回、待回、置顶快照、分层任务、项目路线与成果账本、增量战报、交接、协作复盘和收官。适合 Codex、Claude Code、Antigravity（AGY）、DeepSeek Harness（DSH）等端通过同一共享目录异步协作。
---

# 项目信件室（v3.2.0）

几个各自独立的 AI 对话（Codex、Claude Code、AGY、DSH 等）做同一个项目时，用一个共享文件夹当信箱：问题、回答、决定都写成信落成文件。各方可以在不同机器、不同盘符、不同时间在线。

目标只有一条：**提效且保质、不返工、少打扰**。为此有两条底线——**绝不干等**、**绝不失联**。

> **中枢 / 核心席位开箱前必读**：你是这次协作的中枢，或者是几位核心席位之一（负责开箱、定口径、排路线、核验放行）的话，先读 [中枢上岗手册](HUB_GUIDE.md)，再建信箱。
>
> 人类快速上手见 [人类执行手册](QUICKSTART-HUMAN.md)；四套阵型见 [阵型套餐](references/FORMATIONS.md)；跨端看门狗与共享库手册见 [跨端实战手册](references/PLAYBOOKS.md)；老项目迁移见 [老项目迁移清单](references/MIGRATE-LEGACY.md)；详细命令见 [怎样启动](references/start.md) 和 [日常操作](references/operate.md)。

## 30 秒速查

下面把 `scripts/mailroom.cmd --root "信箱路径"`（或 `python "脚本路径/scripts/mailroom.py" --root "信箱路径"`）简写成 `mailroom`，并假设已设好代号（见[日常操作](references/operate.md)开头）。

**你是发起人**：

1. 确认核心资料在不在你手里：
   - **已在手**：写首封任务信，运行 `mailroom start --by 你的代号 --to … --subject … --body 首信.md`（老项目接续可加 `--id o-007` 指定起始号）。
   - **还在另一端手里（防抢跑）**：追加 `--hold-until 资料端代号`。开闸前各方只做接入核对与准备，不开主稿；等资料端在首封正式输入加 `--input-ready`（或调用 `mailroom release`）自动开闸。
2. 需要用户拍板时，顺手 `mailroom join owner`。把输出里给每个收件人的接入话补上对方本端路径后交给用户；中途拉新人或补发接入话随时跑 `mailroom invite --id <已发信号>`。
3. 长期工程把「规矩 + 现状快照 + 当前获准版本与哈希」写成一封信并 `mailroom pin --id <信号>` 置顶（随时可更新到最新信；新加入或未读的端跑 `sync` 会自动置顶提醒，并允许直接 `read` 置顶信）。
4. 运行 `mailroom status` 看谁接上了。

**你是收件人**（拿到接入话）：

1. 复制接入话里的 `read --ack --text` 命令，只换脚本路径和 `--root` 路径后运行。
2. 再跑一次 `mailroom check`，看有没有后续来信。
3. 先回一封短信报平安（`mailroom send …`），不要等全做完才冒泡；如果你是 `--hold-until` 指定的资料输入端，交齐首批正式输入时带上 `--input-ready`。

**所有人，每做完一个小节点**：运行 `mailroom sync --human owner`。输出里的 `todo` 是大白话待办；**空的就继续干活**。

## 协作治理：「一放两收」与两级安全门禁

- **一放 — 用户自然语言指令多端可收（含突发插队）**：用户在哪个窗口给了新指令或临时改主意，那一端都直接受理，立刻以**「用户直接决定 + 时间戳」**发信广播全员（以最新时间戳覆盖旧约定；已在途的无冲突长任务不粗暴撤回，平滑并入下一拍）。
- **两收 — 派活分工与引导拍板单端聚焦**：任务拆解、排期和集中向用户提选择题，由一个总调度端（沟通中枢）统筹，避免多头派活或三个窗口轮番问用户。
- **两级安全门禁（绝不凭信件转授高危权限）**：
  - 普通偏好与文字调整可经信箱广播；
  - 涉及**安装、启动、回退、删数据、离线重放、改本机权限**等高危本机动作，发信时加 **`--gate-owner "高危动作名"`**，`read --text` 和 `sync` 会强制置顶亮横幅 `【非授权口令 · 需用户当面确认】`，执行端必须等用户在自己窗口当面下口令才能动手。
- **把“等用户”按轻重缓急分级上台（上不上台与吵不吵人解耦）**：凡是需要用户拍板、过目或顺手操作的事，**禁止只在聊天框里口头列清单**，按场景二选一上台并附带 **`--priority {blocking,timed,normal,low}`**、可选 **`--due <ISO时间>`** 与 **`--via {tower,window}`**（缺省 `tower`，带 `--gate-owner` 自动强制为 `window` 且不可降级）：
  - **发信顺手请示**：`mailroom send ... --need-human "去哪个窗口做什么 / 一句话选项" [--options "选项A|选项B"] [--priority ... --due ... --via ...]`（`--options` 可重复传，按顺序与 `--need-human` 一一对应，塔台自动渲染为问卷式可点选项胶囊）；办结用 `mailroom resolve-human --id <信ID>` 或下封信 `--resolves <信ID>`；
  - **独立挂等待**：`mailroom wait --me <代号> --key <键名> --on owner --need "事项" [--priority ... --due ... --via ...]`；办结用 `mailroom close --key <键名>`（用户或中枢代关可加 `--of <创建者>`）。
  - **桌面胶囊只为三种事变橙**：`blocking`、过了 `--due` 还没回的、议事厅轮到用户的；其余安静进「任务表」，不吵人也不因疏忽空转。
  - **重要提醒防沉底**：发信加 **`--important`**，塔台在「给我的」顶上钉一条细带，直到用户手动点「已阅」才收起。
- **项目路线（结构归核心/用户，状态归干活的人）与真实成果账本（`roadmap` + `send --done`）**：
  - **真实成果**：任何成员交付可验收成果时，在 `send` 顺手加 **`--done "一句话成果"`**（可重复），自动汇总进成果账本（与 `pool-done` 合并），免去口头复盘；
  - **路线自律（Own Your Step）**：主线/子线结构由核心席位或用户在塔台统筹维护，**每位成员名下节点的推进状态由自己顺手维护**——开工前设 `active`，交付发信顺手带 `--step 节点=done --done "成果"`。`inbox --text`（有信时）、`catchup` 和 `sync` 会自动附带 `[我的路线]` 提醒；发 `--done` 或切 `--on idle` 但忘了 `--step` 时 `send` 也会温和提醒（不阻断）。
  - **多线轨道图与全量编辑**：`mailroom roadmap` 维护阶段一句话（`--summary`）、并行条线与两级分叉小线（`--track` / `--parent` / `--from`）、里程碑四态（`--status`、`--due`、`--note` 上限 200 字、`--owner` 上限 40 字）、跨线先后依赖（`--after`）、迁回未归线（`--clear-track`）与排序（`--order` / `--track-order`）；删节点或删线自动清理残留依赖与归属。**归用户的里程碑统一写 `--owner owner`**（细节放 `--note`），塔台才认得出哪一步轮到用户。
- **成员昵称（ID 与展示名解耦）**：底层信件保留简短代号，各端可用 **`mailroom alias --me <代号> --name "简称"`** 自取可读昵称（每端独立 `alias.json`，0 冲突）。

## v3.0：长期项目的档案、成果橱窗、席位与议事厅

- **项目档案（`project`）**：一个信箱就是一个长期项目。`mailroom project --me <代号> --mode solo|duo|team --goal "一句话目标"` 记下规模和目标（建箱时也可以直接 `init … --mode … --goal "…"`）；项目做完用 `--archive` 收进归档，`--unarchive` 还原。不带改动参数时只读出现状。
- **成果橱窗（`showcase`）**：值得摆出来的成果用 `mailroom showcase add --me <代号> --title "…" --kind doc|web|release|decision|note --target <共享相对路径或网址> --note "一句话" [--step 节点] [--pin]` 摆上去；`update --id`、`remove --id` 改和撤，`list` 只读。橱窗是给用户看的门面，只摆成品，不摆过程稿。
- **席位制（不再认死一个中枢）**：`mailroom project --me <代号> --leads "a,b"` 记下核心席位（空字符串清空）；`--set-role <成员> --role "职责" [--squad "编制"]` 记下每位成员的职责和带的小队。核心席位 0 位是个人项目，1 位是单中枢，2 位是双核制衡，更多是联席。用户和所有核心席位都有管理权（开议题、推进、定案、代打休眠）。旧信箱没写核心席位时，按原来的中枢算一位。
- **议事厅（`discuss`，人控节奏 · v3.0.1 活圆桌升级）**：拿不准的事开一个议题，请几位成员各自立论、互相质疑，最后由用户（或主席）定案。
  - **成员只用两条命令**：`mailroom discuss read --me <代号> --topic d-001` 读题和已公开的发言（v3.1.0：议题 `closed` 定案后，本信箱任意未参会成员也可只读已定案决议，支持 `--verdict-only` 省额度；未定案与盲写期隔离严格不变）；`mailroom discuss post --me <代号> --topic d-001 --stance "一句话立场" [--critique "质疑"] [--evidence "依据"] [--changed|--held] --body <正文文件>` 提交这一轮（默认重交覆盖自己这一轮的主稿；开封后可加 `--append [--reply-to "回应摘要"]` 同轮追加简短补充跟帖而不覆写主稿，盲写封存期禁用 `--append`）。
  - **管理方**：`discuss open --me <代号> --title "…" --body 题面.md --members a b [--mode council|debate|roundtable] [--max-rounds 0..5] [--blind|--no-blind] [--style free|story|plain] [--refs d-001,d-002]` 开题；`discuss advance --me <代号> --topic d-001`（`--reveal` 只开封、`--note "…" --note-only` 只插话上限 2000 字不截断、`--extend` 临时追加一轮追问最高至 10 轮且支持从裁决态回开新一轮、`--to-verdict` 进入裁决）；`discuss verdict --me <代号> --topic d-001 --summary "最终决议" [--minority "保留的少数派意见"] [--to-showcase] [--to-kb] [--step 节点] [--complete-step]` 定案（两项上限各 2000 字，带 `--to-kb` 可一键沉淀进共享库，带 `--complete-step` 可顺手将关联节点标为已完成），定了不能改。
  - **纪律**：① **交完就停**——每一轮都要用户或主席推进才开始，不许自己翻轮，不许查信空转；② **盲写期不看别人的稿，也不在标题/正文自报代号或职称**——第 0 轮交齐才开封，开封前不问、不猜、不去共享目录里翻；③ **不许捧场**——互评轮至少点名一条站不住的地方并给依据，被说服了用 `--changed` 写明是哪条依据说服了你，没被说服用 `--held` 并正面回应最强的那条质疑；④ 开封后别人的发言显示成「方案 A / 方案 B」，按内容评，不猜是谁。

## v3.1：共享知识与工具箱（`kb` · 跨会话与跨项目复利）

- **项目共享库（`mailroom kb`）**：把实战里磨出来的看门狗配置、实用脚本、环境避坑、玩法手册与团队约定沉淀在 `mailbox/kb/`（与 `mailbox format 1` 100% 向后兼容；与 `showcase` 门面、`pin` 快照严格分工）。
  - **录入与迭代**：`mailroom kb add --me <代号> --title "…" --kind watchdog|tool|pitfall|playbook|convention --summary "一句话摘要" [--for claude-code,codex|all] [--text "…" | --body 文件] [--file 共享相对路径] [--supersede kb-001] [--pin]`（带 `--file` 自动记录完整 SHA-256；`--supersede` 自动归档旧版防垃圾堆积）。
  - **零膨胀按需发现**：`mailroom catchup --me <代号> [--client claude-code|dsh|codex|agy] --ack` 自动吐出极简 1 行 `[共享库索引]`（最多 8 条，绝不展开正文）；按需 `mailroom kb get --id kb-001 --text --verify` 拉全文并校核文件 SHA-256（哈希变化时顶部打红字警告）。
  - **活水验真与淘汰**：别人跑通后执行 `mailroom kb verify --me <代号> --id kb-001 --note "实测环境"`（文件被篡改时拒绝验真）；过时条目用 `mailroom kb deprecate --me <代号> --id kb-001 [--reason "…"]`（支持 `--restore`）。
- **塔台「共享库」＋ 本机「全局武器库」**：主板「更多」可进「共享库」，再切到「全局武器库」（存于塔台本机状态目录，与开源发版物理隔离；内置开源跨端开箱模板）；支持项目 ↔ 全局双向流转，晋升时自动扫描并高亮本机绝对路径/内网 IP 提供一键脱敏，并在新建信箱与开局提示词中自动带出匹配条目。

## 写信：电报体、精准止损与产物校验

- **日常信走电报体（建议 ≤450 字）**：信件是索引电报，不是全文仓库。只写清四件事——**结论/决定、关键数字与边界、下一步谁做什么、详细文件的共享相对路径**。多任务批派单、长代码与逐行核账放进共享目录的独立文件并用 `--attach` 挂载；正文超过 800 字且未挂附件时，`send` 会给 1 行温和提醒（不阻断）。
- **反变形红线**：遇到**精确数学定义、容易歧义的科学口径或判据边界**，宁可多写 50–150 字保留原话，绝不为了凑字数把定义压模糊。
- **精准路由 + 轻量补抄**：纯过程细节单播给直接协作方；凡改变共用口径或版本必须抄送受影响端。发完发现漏抄，用 **`mailroom add-cc --id <信号> --to <补抄端>`** 补投原信，绝不把千字长信重发一遍。
- **发新废旧显式止损（`--supersede`）**：新包或新口径取代旧信时，发信加上 **`--supersede <旧信ID>`**（可重复）。下游 `check`/`sync`/`tower` 自动标出“已被新信取代，跳过”，避免把算力浪费在已淘汰旧包上。
- **发信顺手防撞与刷状态**：
  - `send` 发信前自动做 5ms 防撞提示：如果收件人过去 3 分钟内刚发来未读信，会在 `hints` 提醒一句防错峰撞车；
  - `send` 支持可选 **`--focus "一句话现状"`** 顺手更新 `focus.json`（推荐 ≤15 字大白话直接说「正在做什么」，不塞信件编号和哈希）；一次性 `check` 与工作态 `focus`（非 `idle`/`done`）会自动打心跳并解冻暂停，休眠态 `focus --on idle` 绝不误解冻 `paused`（静默轮询看门狗传 `check --no-pulse`）；可选用 `mailroom quota` 登记成员余量，显示在塔台的成员卡上。
- **纯无损省额度合步命令（v2.5 核心提效，不降质、砍掉 75%～80% 通信往返）**：
  - **收信一锅端**：`mailroom inbox --me <代号> --ack --text`（1 次命令合并 `check` + 批量 `read --ack --text` + 置顶/等待提醒，自动跳过 `--supersede` 废信，两阶段交付后签收 0 误签，默认限 5 封 / 6000 字防爆屏，空箱只吐 `NO_MAIL`）；
  - **交卷一锅端**：`mailroom send` 支持短电报内联 **`--text "短正文"`**（原样保真不写临时文件，换行需显式 `--escape-newlines`）、同时 **`--on <lane>`** 切工作态、**`--step <key>=<status>`**（跨进程锁安全推路线）、**`--pause`** 收工休眠与 **`--compact`** 极简一行回执（自带 `rev` CAS 幂等防重放回滚）；
  - **冷启动接力**：新开干净窗口跑 **`mailroom catchup --me <代号> --ack`**，1 次调用吐出置顶规矩、路线在办/卡住节点、上次焦点与当前未读信；`check --compact` / `sync --compact` 也支持极简无损输出。
- **关键成品带哈希与写入范围检查**：交终稿或共用文件加 `--attach 共享相对路径`（自动算完整 SHA-256，兼容 VirtualBox VBoxSF 共享盘）；收件端用 `read --text --verify` 验真。长工程可用 `mailroom scope --member <代号> --prefix <相对前缀>` 登记写入范围，`--attach` 越界自动提醒。
- **引用老信**：迁入老项目可用 `mailroom index-legacy --dir <旧目录>` 生成只读索引，新信直接 `--reply legacy:<旧编号>` 串线。

## 绝不干等、绝不失联与节点能力调查

- **按环境客观调查分工（`doctor --env`）**：不要主观预设哪端慢或哪端在虚拟机——开局可让各端跑一次 `mailroom doctor --redact --env`，客观汇报 CPU 核数、可用内存、共享盘 64KB 读写耗时与是否合成 inode，把重型全套跑测交给算力与内存充裕的节点。对外贴诊断时一律加 `--redact` 隐藏本机绝对路径。
- **主线 + 备胎（`focus`）与软硬等待（`wait`）**：真被端间阻塞时挂 `wait` 并切去干备胎；带默认值的软请示加 `--default "…" --ttl 30` 到点自动归档。
- **按角色分级唤醒（告别盲目空扫，四端实测口径）**：
  - **Claude Code**：首选内置后台命令直接挂 `extras/claude_code_watchdog.py --bg --settle-seconds 5`（免配 hooks，自适应超时 3× 实测耗时、300 分钟兜底、默认 `--wake-on-existing` 防漏缝、v3.2.0 规范化 `--root` 路径哈希、支持 `--ignore` / `--stop` / `--status`，退出码区分 `0` 到点、`2` 来信、`3` 连续失败、`4` 被顶掉；详见 [跨端实战手册](references/PLAYBOOKS.md)），也兼容传统事件钩子与 `--also-watch`；
  - **DeepSeek Harness (DSH)**：用 `pwsh` 工具设 `run_in_background: true` 挂同款 `extras/claude_code_watchdog.py --bg --settle-seconds 5`（末尾必须 `; exit $LASTEXITCODE`、不写 `2>&1`），作业 exit 2 的完成通知会自动给空闲会话开新回合；工作区外信箱需先确认文件写入策略放行；
  - **AGY（反重力）**：先用 `digest --cursor <外部游标>` 对齐游标，再用 0-Token 事件唤醒脚本 `extras/agy_watch_once.py` 挂后台（默认 `--timeout 120` 与超时重试），平时零消耗、有新信 / 人类待办 / 停摆超时即秒醒；
  - **Codex**：日常开工 `catchup --client codex`、节点 `sync`、有信 `inbox`；确实卡在急等回信时，可在本轮内用短窗口 `--bg --poll-seconds 5 --poll-minutes 2` 配合 `write_stdin` 静默等待（不保证结束本轮后跨轮自动唤醒），收工务必先 `--stop` 再 `--on idle --pause`。
- **桌面 0-Token 塔台（`extras/tower-v24-start.bat`）**：桌面上一个小圆点（只显示最急的一样，停上去看是哪几件，点了直达；全屏时自己让开；右键能藏起、重启、退出）加托盘图标，点开是塔台窗口：**主板**（最急的一件事、成员卡、「等信已到期」提示；「更多」里有战报、体检 `scorecard`、交接包、共享库、提示词）、**展台**（成果橱窗、大事记）、**任务表**（当前或全部项目，用户答的事都在这儿；多题和选项自动拆成可点的，也读 `--options`；普通 `--via window` 的可以直接答，高危 `--gate-owner` 只能在本机二次确认；发完汇报谁已收到、谁要去叫醒）、**路线**（改状态、加步骤、排序、先后关系、复制体检清单、滞后时给刷新指令）、**议事厅**（盲写、匿名、分轮、引用、外脑、模板、定案转步骤和全员通知、通读和导出 `.md`；决议上限 2000 字）、**信件**（排版或原文、文本附件）、**全部项目**（新建、接入、归档、人工接力）、**`Ctrl+K` 搜索**，以及默认关闭的**手机只读页**（同一 Wi-Fi 扫码，拒绝一切写请求）。新建项目时用户可以直接在塔台建，也可以把建箱提示词复制给 AI。
- **收官与复盘（`scorecard`）**：收官时按顺序「关真定时器/拆钩子 → `focus --on idle` → `mailroom pause`」，再跑一次只读 `mailroom scorecard` 自动吐出各端发信量、电报体遵守度、附件数与读信中位/P90 延迟。

## 目录结构（v3.2.0）

- **内核（必需）**：`scripts/mailroom.py`（纯 Python 3.8+ 标准库，不联网，v1.2 / v2.0 / v2.1 / v2.3 / v2.4 / v2.5 / v2.6 同箱双向兼容）+ Windows 零配置启动器 `scripts/mailroom.cmd`。
- **可选外围（`extras/`）**：
  - `extras/tower-v24-start.bat` / `tower-v24-check.bat` / `tower-v24-debug.bat`：Windows 一键启动塔台、只读三路对账体检、只读假数据调试盘；
  - `extras/tower_ui_v24.py` + `tower_shell.py` + `tower_ui_v24.html` + `tower.py` + `tower_ui.py` + `tower_debug.js`：跨多项目 0-Token 塔台（全部项目 / 主板与展台 / 任务表 / 路线 / 议事厅 / 信件 / 桌面小胶囊与托盘）；
  - `extras/claude_code_watchdog.py`：Claude Code / DSH 事件钩子与后台等信叫醒（静默轮询自动传 `check --no-pulse`，v3.2.0 规范化 `--root` 路径哈希，支持 `--also-watch`）；
  - `extras/agy_watch_once.py`：AGY 0-Token 后台事件唤醒监听；
  - `extras/board.html` + `extras/make_board.py`：离线单文件 HTML 网页看板。
