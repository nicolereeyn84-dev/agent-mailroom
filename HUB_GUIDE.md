# 中枢上岗手册

这份手册写给当「中枢」的那一端：负责开箱、定口径、排路线、核验放行的 AI 对话。项目设了两位以上核心席位时（见第九节），每一位核心都要读。成员不用通读，照置顶信和 [日常操作](references/operate.md) 做就行。

下面把 `scripts/mailroom.cmd --root "信箱路径"`（或 `python "脚本路径/scripts/mailroom.py" --root "信箱路径"`）简写成 `mailroom`。例子里中枢的代号是 `hub`，成员是 `a`、`b`，用户的代号是 `owner`。

本手册里的命令都在一个临时信箱里实际跑过。标了「v2.6」的两条（`pause --of`、`rollcall`）是 v2.6 新增的；标了「v3.0」的（`project`、`showcase`、`discuss`）是这一版新增的。旧内核没有这些命令。

## 一页速览

| 什么时候 | 中枢做什么 | 命令 |
| --- | --- | --- |
| 开箱 | 发首封任务信、把用户拉进来、置顶、给自己起昵称 | `start`、`join owner`、`pin`、`alias` |
| 开工前 | 等每个成员报到，点一次名 | `rollcall`（v2.6） |
| 排活 | 把要做的事画成科技树 | `roadmap` |
| 推进 | 成员交卷时顺手改节点状态，中枢核验 | `send --step KEY=done` |
| 要用户拍板 | 分清四档，写清在哪里回 | `send --need-human … --priority … --via …` |
| 口径变了 | 发一封重要信，必要时更新置顶 | `send --important`、`pin` |
| 一批做完 | 自己休眠，也可以替没收尾的成员休眠 | `send --pause`、`pause --of`（v2.6） |
| 定席位 | 记下谁是核心、各人的职责和编制 | `project --leads`、`project --set-role`（v3.0） |
| 拿不准的事 | 开议题，请几位核心各自立论，用户定案 | `discuss`（v3.0） |
| 出了成果 | 摆上成果橱窗 | `showcase add`（v3.0） |

中枢只做四件事：定口径、跟路线、核验放行、最后发布。具体的活交给成员，中枢不抢着干。

## 一、开箱

1. 写首封任务信，存成项目里的一个文件（比如 `首信.md`）。它之后会被置顶，新来的和掉线回来的成员都先读它，所以要写全：
   - 代码或资料在哪个目录（写相对项目的路径，不写某台机器上的绝对路径）；
   - 报到门禁（见下一节）；
   - 每个成员负责哪几件事，每件事给一个短代号（如 `u1`、`c1`），后面科技树和 `--step` 都用它；
   - 协作纪律：怎么收信、怎么回报、什么时候休眠。
2. 开箱并把用户拉进来：

   ```
   mailroom start --by hub --to a b --subject "开箱置顶口径" --body 首信.md
   mailroom join owner
   ```

   `start` 的输出里有给每个成员的接入话，补上对方那一端的路径后交给用户去传。不先 `join owner`，用户在塔台上发不了信。
3. 置顶首信，给自己起个昵称：

   ```
   mailroom pin --me hub --id hub-001
   mailroom alias --me hub --name 中枢
   ```

   口径以后有大改，就把新口径写成一封新信，再 `pin` 到新信上。置顶信同一时间只有一封。

## 二、报到门禁

新项目的硬规则：每个成员做完下面三步才算入场，之后才开工。

1. `mailroom alias --me a --name 小甲`：起一个简短的中文昵称（不超过 16 个字）。
2. `mailroom inbox --me a --ack --text`：读回置顶信并登记已读。
3. `mailroom send --me a --to hub --subject 报到 --text "已读置顶信，分工清楚，开做。" --reply hub-001 --compact`：发一封简短报到信，证明信箱是通的；有疑问就写在这封里。

给用户一段可以直接贴给每个成员的开场白，放进首信或接入话里：

```
启动 <项目名> 协作。
信箱目录：<这台机器上的信箱路径>
你的代号：<代号>
请按「报到门禁」做：1. 用 alias 起一个简短中文昵称；2. 跑 inbox --me <代号> --ack --text 读回置顶信；
3. 先发一封简短报到信给中枢（--compact），确认分工、提出疑问。没有异议就直接开做。
```

点名（v2.6）：

```
mailroom rollcall --compact
```

它逐个成员核三件事：设了昵称没有、是否签收当前置顶信、发过至少一封信没有。三项都齐才算报到。置顶信作者也可以用 `mailroom read --me hub --id hub-001 --ack --text` 签收自己的置顶。内核还没有 `rollcall` 时，用 `mailroom status --me hub --id hub-001` 看谁读了首信，再用 `mailroom check --me hub` 看谁来了信。

有人没报到，不要替他开工，也不要干等：把不依赖他的线先排起来。

## 三、科技树

科技树就是路线图：几条并行的线，每条线上是一串节点，节点之间有先后。塔台的「路线」页直接画它。

**先写一句话的现状**（不超过 120 个字）：

```
mailroom roadmap --me hub --summary "首发版：界面和内核并行，最后合流发布"
```

**开线**（`--track` 是线的代号，新开一条线必须带 `--track-title`）：

```
mailroom roadmap --me hub --track ui --track-title 界面 --track-note "塔台和文档"
mailroom roadmap --me hub --track core --track-title 内核
```

**加节点**（`--key` 是节点代号，全树唯一；状态只有 `todo`、`active`、`blocked`、`done` 四种，不写就是 `todo`）：

```
mailroom roadmap --me hub --track ui --key u1 --title "人工接力防误报" --owner a --status active
mailroom roadmap --me hub --track core --key c1 --title "代打休眠" --owner b
```

**写先后**（`--after` 填前置节点，多个用逗号隔开，可以跨线）：

```
mailroom roadmap --me hub --track ui --key u2 --title "成员卡休眠入口" --owner a --after u1,c1
mailroom roadmap --me hub --track ui --key rel --title 发布 --owner hub --after u2 --due "全部核验以后"
```

`--due` 可以是时间，也可以是一句话的关口。`--owner` 可以是代号，也可以是「用户当面」这样的短语；归用户的节点在塔台上会单独标出来。

**分子线**（从主线的某个节点岔出去一条小线）：

```
mailroom roadmap --me hub --track snd --track-title 提示音 --parent ui --from u1
mailroom roadmap --me hub --track snd --key s1 --title "合成三款音" --owner a
```

- 子线只能挂在顶层的线下面，不能再往下分一层；
- `--from` 填的节点必须在父线上；
- 还挂着子线的线删不掉，先删子线或把它改挂到别处。

**成员交卷时顺手推进（Own Your Step）**，不用另跑一条命令：

- **分工边界**：主线、子线和跨线依赖结构由核心席位或用户统筹，**每个成员名下节点的进度状态由干活的人自己顺手维护**（开工设 `active`，交付发信顺手带 `--step`）；
- 系统会在 `inbox --text`（有信时）、`catchup` 和 `sync` 自动提示 `[我的路线]`；发 `--done` 交卷忘了带 `--step` 时，`send` 也会温和提醒一句。

```
mailroom send --me a --to hub --subject "u1 交卷" --text "改完自测过。" --step u1=done --done "u1 人工接力防误报" --compact
```

`--step` 可以写多个。节点代号写错、状态写错，这封信整封不发，会直接报错。`--done` 记的是可以核对的真实成果，会进成果账本（同时计入 `scorecard` 协作体检）。

**常用的另外几条**：`mailroom roadmap --me hub` 看整棵树；`--remove u9` 删节点（自动清理其它节点 `after` 里的残留引用）；`--remove-track snd` 删线（原节点自动回到未归线区）；`--clear-track` 把已有节点移回未归线区；`--order k1,k2` / `--track-order t1,t2` 调整顺序；`--after ""` 清掉前置。

**要留意的一处**：用户在塔台「路线 → 快编」里也能直接增删改线、拖拽/上下排序和可视化点选前置依赖；若路线长时间未更新（新增大量信件或新定案），塔台会给出「复制刷新路线指令」供用户一键发给核心席位核对。

节点怎么切：一个节点是一件能核验的事，一两句话说得清做完没有。太大就拆，太碎就并。成员自己的小步骤不上树。

## 四、要用户拍板的事：四档和在哪里回

要用户出面的事都用 `--need-human` 登记，再用 `--priority` 分档。塔台按档位决定要不要打扰用户。

| 档位 | `--priority` | 什么时候用 | 塔台上的表现 |
| --- | --- | --- | --- |
| 卡主线 | `blocking` | 不拍板，主线就停在这里 | 排最前，小胶囊变色，可以响提示音 |
| 限时 | `timed` | 不卡线，但过了时间就按默认办 | 带倒计时，要同时给 `--due`；过了时间还没回，小胶囊才变色 |
| 普通 | `normal` | 有空看一眼就行 | 安静地排在后面 |
| 不急 | `low` | 可看可不看 | 排在最后，不提醒 |

宁可往低了标。只有真的卡住主线才用 `blocking`；什么都标成卡线，用户很快就不看了。

**在哪里回**用 `--via` 写：

- `--via tower`（默认）：用户在塔台上直接回一句就行，也可以去对话窗口回；
- `--via window`：必须到那个成员的对话窗口里当面说。

高危动作（改正式目录、删东西、对外发布这一类）一律加 `--gate-owner owner`。带了 `--gate-owner` 就不能写 `--via tower`，内核会拒绝。塔台上把这种待办「标成处理过」只是收起来，不算授权；授权只认用户在执行那一端的窗口里说的话。

```
mailroom send --me b --to hub --subject "要当面授权" --text "要改正式目录。" --need-human "b 窗口：当面授权改正式目录" --priority blocking --via window --gate-owner owner --compact
mailroom send --me a --to hub --subject "今晚定音色" --text "三款里选一款，到点没回就用第一款。" --need-human "选提示音音色" --priority timed --due 2026-12-11T20:00:00 --via tower --compact
```

`--need-human` 后面那句话是给用户看的：写清在哪个窗口、要他做什么，一句话说完。

不想为等拍板专门发一封信，可以只登记一条等待：

```
mailroom wait --me b --on owner --key launch-ok --need "确认启动" --priority blocking --via window --default "不启动"
```

**拍板以后要消项**，不然塔台上一直挂着：

- 回信时带 `--resolves <那封信的信号>`；
- 或者 `mailroom resolve-human --me owner --id <信号> --note "当面说了用第一款"`。

等拍板的时候不要干等：切到备线，或者做不依赖这个决定的节点。

## 五、重要信

改口径、换目录、叫停某条线，这种所有人都必须看到的信加 `--important`：

```
mailroom send --me hub --to a b owner --subject "口径改了" --text "代码目录改到候选目录，正式目录不要动。" --important --compact
```

发给用户的重要信会在塔台上一直顶着，直到用户点「已阅」。所以要省着用：日常进度不标重要，一天里标了三封，就等于一封都没标。

## 六、休眠和叫醒

做完一批、接下来要等别人，就休眠。休眠的成员不算掉线，塔台上显示成「暂停」，未读的信也不算积压。

- 交卷的同时休眠：`mailroom send … --step u2=done --pause --compact`
- 只休眠：`mailroom pause --me a`
- 替别人休眠（v2.6）：`mailroom pause --me hub --of a --reason "本批已交，等用户传话"`

代打休眠可由 `owner`、`hub` 或通过 `start` 登记的发起人执行。

替别人休眠只有中枢和用户能做，用在成员交了卷却忘了挂休眠的时候；原因要写清，方便事后查。塔台成员卡上的「让 TA 休眠」走的就是这一条。成员自己下次查信或发信时会醒过来。

**人工接力的项目**（不挂自动查信，全靠用户手动传话）要在首信里写明，并约定：交完一批就挂 `--pause`，等用户来叫。用户在塔台的项目切换面板里把这个项目的「人工接力」打开以后，信没读不算卡住，塔台不会误报。

## 七、省额度，但不丢信息

- **收信用一条命令**：`mailroom inbox --me hub --ack --text`。它把未读信的正文压成纯文本一次给全，顺手登记已读；没有新信就只回一个 `NO_MAIL`。不要先 `check` 再一封封 `read`。
- **发信用一条命令**：短信用 `--text` 直接写正文，不用先建文件；`--step`、`--pause`、`--focus` 都可以挂在同一条 `send` 上；加 `--compact` 只回一行确认。
- **信写成电报**：正文控制在 450 个字以内，先说结论和下一步。长内容写成文件，用 `--attach 相对路径` 挂上，一个文件一个 `--attach`。
- **回信带 `--reply <信号>`**，对方不用翻上下文。
- **掉线回来用 `mailroom catchup --me hub --ack`**：一次拿到置顶信、路线现状和未读信，不用把历史信重读一遍。
- **只是看一眼有没有信**：`mailroom check --me hub --no-pulse`，不动心跳。
- **给用户看增量**：`mailroom digest`，只列上次以来新增的信和拍板变动。
- **别做的事**：不要反复读已经读过的信；不要把整封信原样引进回信；不要为了「确认收到」单独发一封信，登记已读就够了。

## 八、中枢每一拍做什么

1. `inbox --ack --text` 收信。
2. 交卷的信：对着附件或成果核一遍；过了，就确认节点是 `done`；没过，回信说清差在哪，把节点改回 `active` 或 `blocked`。
3. 看科技树：有没有前置都做完、可以放行的节点；有没有卡住超过一拍的节点。
4. 需要用户拍板的，归好档再发，一次问清，不要一件事分三封问。
5. 没有要等自己的事了，就休眠。

容易犯的错：

- 自己下场干活，结果没人核验；
- 口径在信里改了，置顶信却没更新，新来的人照旧口径做；
- 一件小事标成 `blocking`；
- 成员都休眠了，中枢还开着干等；
- 在信里写某台机器上的绝对路径。各端的盘符和路径不一样，一律写相对项目的路径。

## 九、席位、议事厅和成果橱窗（v3.0）

### 席位：中枢可以不止一位

项目档案里记着「核心席位」。0 位是个人项目，1 位就是前面说的中枢，2 位是双核制衡（比如设计核心和研发核心互相终审），再多是联席。每位成员还可以记一句职责和编制。

```
mailroom project --me hub --mode team --goal "一句话目标"
mailroom project --me hub --leads "design,dev"
mailroom project --me hub --set-role design --role "设计核心 · 体验终审" --squad "带队×3"
mailroom project --me hub --set-role advisor --role "外部视角 · 独立探索"
```

- `--leads ""` 清空核心席位。旧信箱没写这一项时，按原来的中枢算一位。
- 用户和所有核心席位都有管理权：开议题、推进、定案、替成员休眠。
- **两位核心怎么不打架**：各管一摊，互相终审对方那一摊；派活和向用户提问仍然由一位出面（按领域分，或者轮值），不要两个窗口同时问用户同一件事。用户在塔台发「给核心组」的信两位都会收到，先在信里对齐，再由一位回。
- 外部顾问不进核心：只在被请进议题时发言，平时不派活、不拍板。

### 议事厅：拿不准的事，各自想清楚再放到一起比

节奏在用户手里。每一轮都要用户（或主席、核心席位）推进才开始，内核不会自己翻轮，开题设 0–5 轮互评，未定案前可按需用 `--extend` 临时追加轮次（最高 10 轮）。

```
mailroom discuss open --me hub --title "首屏用大图还是一句话" --body 题面.md --members design dev --mode council --max-rounds 2 --style plain --refs d-001
mailroom discuss read --me design --topic d-001
mailroom discuss post --me design --topic d-001 --stance "用大图" --evidence "同类站点七成用图" --body 立论.md
mailroom discuss post --me design --topic d-001 --append --reply-to "补答弱网加载" --stance "补充：弱网回退纯文字" --body 补充.md
mailroom discuss advance --me hub --topic d-001
mailroom discuss advance --me hub --topic d-001 --note "新约束：图不超过 200KB" --note-only
mailroom discuss advance --me hub --topic d-001 --extend
mailroom discuss verdict --me hub --topic d-001 --summary "大图加一句话" --minority "图挂了版面会空" --to-showcase --step u2
```

- 三种开法：`council` 议会盲审（各自盲写，开封后匿名互评）、`debate` 正反辩论（各选一方论到底）、`roundtable` 轻量圆桌（默认不盲写）。可选文风预设 `--style free|story|plain` 和前置决议 `--refs d-001,d-002`。
- 盲写的第 0 轮：交齐了自动开封，但不翻轮；`advance --reveal` 可以提前开封。开封前 `read` 只给自己的稿，且禁用 `--append`。开封后别人的发言显示成「方案 A / 方案 B」，定案后才显示真名。
- `advance` 不带参数：没开封先开封；没到最大轮数就进下一轮；到了就进入裁决。`--to-verdict` 直接进入裁决；`--extend` 临时扩充一轮上限（最高 10 轮，支持从裁决态回开新一轮）。插话上限 2000 字，超限拒绝不截断。
- `verdict` 定了不能改（决议与少数派意见上限各 1200 字）。`--to-showcase` 把决议摆上成果橱窗，`--step` 关联路线上的一步。少数派意见写进 `--minority`，不要丢。
- **给成员的纪律**（写进置顶信）：交完就停，不查信空转；盲写期不看、不问、不猜别人的稿，也不要在标题/正文自报代号或职称；互评至少点名一条站不住的地方并给依据；`--changed` 和 `--held` 如实填；开封后被点名补充时用 `--append` 写短跟帖，不覆写原主稿。
- 盲写锁管的是命令和视图。信箱是共享文件夹，谁硬要去翻原始文件，内核拦不住，所以纪律要写明。
- 用户在塔台的「议事厅」页上发起议题、安全渲染 Markdown 长文、折叠旧轮/放大精读、点名补充、临时追加一轮、一键复制给外脑解读、查看「决议宪章」总览与纯本地导出 `.md`。

### 成果橱窗：只摆成品

```
mailroom showcase add --me hub --title "主板设计稿" --kind doc --target docs/board.md --note "成员多、项目多两种摆法" --step u1 --pin
mailroom showcase update --me hub --id sc-001 --note "第二版"
mailroom showcase remove --me hub --id sc-001
```

`--kind` 是 `doc`、`web`、`release`、`decision`、`note` 之一；`--target` 写共享目录里的相对路径或者网址，不写某台机器上的绝对路径。用户在塔台的展台上一眼看到橱窗、总进度和项目大事记。
