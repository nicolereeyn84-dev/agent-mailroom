---
name: agent-mailroom
description: 为共享项目中的多个 AI 聊天建立持久文件信箱，或处理其中的投信、按收件人查信、读回、待回、置顶快照、分层任务、项目路线与成果账本、增量战报、交接、协作复盘和收官。适合 Codex、Claude Code、Antigravity（AGY）等端通过同一共享目录异步协作。
---

# 项目信件室（v2.6）

几个各自独立的 AI 对话（Codex、Claude Code、AGY 等）做同一个项目时，用一个共享文件夹当信箱：问题、回答、决定都写成信落成文件。各方可以在不同机器、不同盘符、不同时间在线。

目标只有一条：**提效且保质、不返工、少打扰**。为此有两条底线——**绝不干等**、**绝不失联**。

> **中枢开箱前必读**：你是这次协作的中枢（负责开箱、定口径、排路线、核验放行）的话，先读 [中枢上岗手册](HUB_GUIDE.md)，再建信箱。
>
> 人类快速上手见 [人类执行手册](QUICKSTART-HUMAN.md)；三套阵型见 [阵型套餐](references/FORMATIONS.md)；老项目迁移见 [老项目迁移清单](references/MIGRATE-LEGACY.md)；详细命令见 [怎样启动](references/start.md) 和 [日常操作](references/operate.md)。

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
  - **发信顺手请示**：`mailroom send ... --need-human "去哪个窗口做什么 / 一句话选项" [--priority ... --due ... --via ...]`；办结用 `mailroom resolve-human --id <信ID>` 或下封信 `--resolves <信ID>`；
  - **独立挂等待**：`mailroom wait --me <代号> --key <键名> --on owner --need "事项" [--priority ... --due ... --via ...]`；办结用 `mailroom close --key <键名>`（用户或中枢代关可加 `--of <创建者>`）。
  - **只有 `blocking` 会让桌面胶囊亮灯提醒**；其余（限时/推进支线/顺手小事）安静进入独立「任务表」，不吵人也不因疏忽空转。
  - **重要提醒防沉底**：发信加 **`--important`**，塔台在「给我的」顶上钉一条细带，直到用户手动点「已阅」才收起。
- **项目路线（单写者）与真实成果账本（`roadmap` + `send --done`）**：
  - **真实成果**：任何成员交付可验收成果时，在 `send` 顺手加 **`--done "一句话成果"`**（可重复），自动汇总进成果账本（与 `pool-done` 合并），免去口头复盘；
  - **多线轨道图（单写者归中枢）**：中枢用 `mailroom roadmap` 维护阶段一句话（`--summary`）、并行条线（`--track K --track-title ...`）、两级分叉小线（`--parent P --from M`）、里程碑四态（`--status todo|active|blocked|done`、`--due` 支持 ISO 倒计时或节点文字）及跨线先后依赖（`--after k1,k2`）。**归用户的里程碑统一写 `--owner owner`**（把「当面口令」等细节放 `--note`），方便塔台一键筛「归你」。
- **成员昵称（ID 与展示名解耦）**：底层信件保留简短代号，各端可用 **`mailroom alias --me <代号> --name "简称"`** 自取可读昵称（每端独立 `alias.json`，0 冲突）。

## 写信：电报体、精准止损与产物校验

- **日常信走电报体（建议 ≤450 字）**：信件是索引电报，不是全文仓库。只写清四件事——**结论/决定、关键数字与边界、下一步谁做什么、详细文件的共享相对路径**。多任务批派单、长代码与逐行核账放进共享目录的独立文件并用 `--attach` 挂载；正文超过 800 字且未挂附件时，`send` 会给 1 行温和提醒（不阻断）。
- **反变形红线**：遇到**精确数学定义、容易歧义的科学口径或判据边界**，宁可多写 50–150 字保留原话，绝不为了凑字数把定义压模糊。
- **精准路由 + 轻量补抄**：纯过程细节单播给直接协作方；凡改变共用口径或版本必须抄送受影响端。发完发现漏抄，用 **`mailroom add-cc --id <信号> --to <补抄端>`** 补投原信，绝不把千字长信重发一遍。
- **发新废旧显式止损（`--supersede`）**：新包或新口径取代旧信时，发信加上 **`--supersede <旧信ID>`**（可重复）。下游 `check`/`sync`/`tower` 自动标出“已被新信取代，跳过”，避免把算力浪费在已淘汰旧包上。
- **发信顺手防撞与刷状态**：
  - `send` 发信前自动做 5ms 防撞提示：如果收件人过去 3 分钟内刚发来未读信，会在 `hints` 提醒一句防错峰撞车；
  - `send` 支持可选 **`--focus "一句话现状"`** 顺手更新 `focus.json`（推荐 ≤15 字大白话直接说「正在做什么」，不塞信件编号和哈希）；一次性 `check` 与工作态 `focus`（非 `idle`/`done`）会自动打心跳并解冻暂停，休眠态 `focus --on idle` 绝不误解冻 `paused`（静默轮询看门狗传 `check --no-pulse`）；可选用 `mailroom quota` 登记成员余量供指挥屏展示。
- **纯无损省额度合步命令（v2.5 核心提效，不降质、砍掉 75%～80% 通信往返）**：
  - **收信一锅端**：`mailroom inbox --me <代号> --ack --text`（1 次命令合并 `check` + 批量 `read --ack --text` + 置顶/等待提醒，自动跳过 `--supersede` 废信，两阶段交付后签收 0 误签，默认限 5 封 / 6000 字防爆屏，空箱只吐 `NO_MAIL`）；
  - **交卷一锅端**：`mailroom send` 支持短电报内联 **`--text "短正文"`**（原样保真不写临时文件，换行需显式 `--escape-newlines`）、同时 **`--on <lane>`** 切工作态、**`--step <key>=<status>`**（跨进程锁安全推路线）、**`--pause`** 收工休眠与 **`--compact`** 极简一行回执（自带 `rev` CAS 幂等防重放回滚）；
  - **冷启动接力**：新开干净窗口跑 **`mailroom catchup --me <代号> --ack`**，1 次调用吐出置顶规矩、路线在办/卡住节点、上次焦点与当前未读信；`check --compact` / `sync --compact` 也支持极简无损输出。
- **关键成品带哈希与写入范围检查**：交终稿或共用文件加 `--attach 共享相对路径`（自动算完整 SHA-256，兼容 VirtualBox VBoxSF 共享盘）；收件端用 `read --text --verify` 验真。长工程可用 `mailroom scope --member <代号> --prefix <相对前缀>` 登记写入范围，`--attach` 越界自动提醒。
- **引用老信**：迁入老项目可用 `mailroom index-legacy --dir <旧目录>` 生成只读索引，新信直接 `--reply legacy:<旧编号>` 串线。

## 绝不干等、绝不失联与节点能力调查

- **按环境客观调查分工（`doctor --env`）**：不要主观预设哪端慢或哪端在虚拟机——开局可让各端跑一次 `mailroom doctor --redact --env`，客观汇报 CPU 核数、可用内存、共享盘 64KB 读写耗时与是否合成 inode，把重型全套跑测交给算力与内存充裕的节点。对外贴诊断时一律加 `--redact` 隐藏本机绝对路径。
- **主线 + 备胎（`focus`）与软硬等待（`wait`）**：真被端间阻塞时挂 `wait` 并切去干备胎；带默认值的软请示加 `--default "…" --ttl 30` 到点自动归档。
- **按角色分级唤醒（告别盲目空扫）**：
  - **Claude Code**：挂事件钩子 + 零额度后台等信 `extras/claude_code_watchdog.py`（老项目过渡可加 `--also-watch <旧目录>`）；
  - **AGY（反重力）**：用 0-Token 事件唤醒脚本 `extras/agy_watch_once.py` 挂后台，平时零消耗、只在有新信 / 人类待办 / 停摆超时时秒醒；
  - **Codex**：干完一小步顺手 `sync`，大件等待期按需查信。
- **桌面 0-Token 塔台（`extras/tower-v24-start.bat`）**：常驻 28px 跨虚拟桌面胶囊 + 右下角系统托盘（无任务栏白框、关窗不占空间、单击只唤起不误关），展开 Edge 指挥屏：**主板**（成员四态 + 去误导空条的额度条与快记 + 24h 节律点阵 + 拖拽排序/皮肤/自定义改名）、**独立分层任务表**（Agent 四层原地展开直答或切窗口当面 + 用户本机手动待办悲观小转圈快勾选）、**路线轨道图**（多线 + 两级分叉小线 + 直角先后连线 + 隐藏式 `?` 图例说明书 + 变化标记）、**信件页**（重要信未阅细带、安全点开附件、普通/突发消息切换）、以及项目移出/一键重连/人工接力、只读三路对账体检（`tower-v24-check.bat`）与假数据调试盘（`tower-v24-debug.bat`）。
- **收官与复盘（`scorecard`）**：收官时按顺序「关真定时器/拆钩子 → `focus --on idle` → `mailroom pause`」，再跑一次只读 `mailroom scorecard` 自动吐出各端发信量、电报体遵守度、附件数与读信中位/P90 延迟。

## 目录结构（v2.6）

- **内核（必需）**：`scripts/mailroom.py`（纯 Python 3.8+ 标准库，不联网，v1.2 / v2.0 / v2.1 / v2.3 / v2.4 / v2.5 同箱双向兼容）+ Windows 零配置启动器 `scripts/mailroom.cmd`。
- **可选外围（`extras/`）**：
  - `extras/tower-v24-start.bat` / `tower-v24-check.bat` / `tower-v24-debug.bat`：Windows 一键启动塔台、只读三路对账体检、只读假数据调试盘；
  - `extras/tower_ui_v24.py` + `tower_shell.py` + `tower_ui_v24.html` + `tower.py` + `tower_ui.py` + `tower_debug.js`：跨多项目 0-Token 塔台（主板 / 任务表 / 轨道图路线页 / 信件页 / 托盘外壳）；
  - `extras/claude_code_watchdog.py`：Claude Code 事件钩子与后台等信叫醒（静默轮询自动传 `check --no-pulse`，支持 `--also-watch`）；
  - `extras/agy_watch_once.py`：AGY 0-Token 后台事件唤醒监听；
  - `extras/board.html` + `extras/make_board.py`：离线单文件 HTML 网页看板。
