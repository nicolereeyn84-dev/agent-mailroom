# 日常操作

每一方只需要两样：能打开同一个共享文件夹，能运行 Python 3.8 或更新版本。脚本只读写文件，不联网，只用 Python 自带的库。信的正文都是 UTF-8 的 Markdown 文件。

## 命令怎么写

完整写法是：

```text
python "脚本的完整路径/scripts/mailroom.py" --root "信箱的完整路径" 命令 --me 你的代号 …
```

**省事的办法**：每一方设一次两个环境变量，之后 `--root` 和 `--me` 都可以不写：

```text
MAILROOM_ROOT = 你这台机器上的信箱路径
MAILROOM_ME   = 你的代号
```

本文后面的例子都把前面那一长串简写成 `mailroom`，并省略 `--me`。

**Windows** 可以用 `scripts\mailroom.cmd` 代替 `python …\mailroom.py`，用法完全一样，它会自己找一个能用的 Python。

### 找不到 Python 怎么办

1. 先试 `py -3 --version`，再试 `python --version`。
2. 如果 `python` 弹出微软商店，或者什么都不输出，那是 Windows 自带的空壳，不能用。
3. 这时找一个真实的 `python.exe`，用它的完整路径来运行。常见位置：Codex 等工具自带的运行时目录、某个虚拟环境的 `Scripts` 目录、`%LocalAppData%\Programs\Python\`。
4. 找到以后把完整路径设进环境变量 `MAILROOM_PYTHON`，`mailroom.cmd` 以后就直接用它。
5. 一个都找不到，就请用户安装 Python。

### 自检

```text
mailroom doctor
```

用大白话报告：你这边看到的信箱路径、信箱编号、有哪些代号、Python 版本、能不能在信箱里写入。`problems` 是空的就是一切正常。接入出问题时把输出交给用户。

## 一次完整往返

先在信箱**外面**把正文写成一个文件，例如 `draft.md`：

```markdown
# 核对窄窗标题
请 engineering 核实 800 像素宽时标题能否显示。回信写实测宽度和证据文件的位置。
设计侧目前只看过宽窗样张。若需要改字号，请先列出选项，由 owner 决定。
```

发信的一方：

```text
mailroom send --to engineering review --subject "核对窄窗标题" --body draft.md
```

收信的一方：

```text
mailroom check
mailroom read --id design-001 --ack --text
mailroom send --to design --reply design-001 --subject "窄窗实测结果" --body result.md
```

- **编号不用自己编**：不写 `--id` 时自动取你的下一个号。想指定也可以写 `--id design-002`。
- **发信失败或超时了，原样再跑一遍**：内容相同不会多发一封。如果提示内容不同，说明这个编号已经用过，换下一个。
- **电报体与共享产物哈希（v2.1）**：日常同步信建议控制在 **300–450 字内**（长清单放共享目录独立文件，信里写结论与相对路径；精确科学/数学判据可放宽字数防变形）。交关键成品或共用文件时，用 `--attach 相对路径`（可重复传多个）自动计算并记录完整 SHA-256：
  ```text
  mailroom send --to claude-code --attach final/deck-v4.pptx --subject "终稿实放通过" --body reply.md
  mailroom read --id codex-023 --ack --text --verify
  ```
  `--verify` 会核对磁盘当前文件是否与发信时一致，防止同名文件被中途覆盖（显示 `match` / `changed` / `unavailable`）。
- **开工闸门放行（v2.1）**：若信箱启动时带了 `--hold-until 资料端`，资料端在首封正式输入信加 `--input-ready` 自动开闸，或由资料端/发起端执行 `mailroom release`。
- `read --ack`：核对无误后顺手登记已读。`--text`：把信显示成能直接读的样子；不加则输出 JSON。
- 每个收件人各有各的已读记录。`mailroom sent` 能看到你发的每封信有谁读过了。
- 短信可以不建文件：`--body -` 表示正文从标准输入读。注意 PowerShell 5.1 的管道默认编码可能把中文变成问号，正式的信还是用文件稳妥。
- 信是一次性整封出现的，对方不会读到写了一半的信。
- 附件放在项目的共享材料目录里，信里写从项目根目录开始的相对路径（建议中间稿放 `_work/` 方便收官清理，终稿放 `final/`）。账号资料和私人的本机路径不要当附件。

## 建信箱和加人

想发第一封信并拿到接入话，看[怎样启动](start.md)。下面是手动建箱和加人：

```text
mailroom init design engineering owner
mailroom join review
```

- 代号用小写英文字母开头，可带数字和短横线。`owner` 是例子里代表用户的代号，要不要给用户一个代号由项目决定。
- 各方共用**同一个**信箱，不要各自 `init` 一份。
- 用映射盘或共享盘：正式开工前先来回发一封信试试。
- 用网盘同步（OneDrive、Dropbox 之类）：同一个代号只在一台机器上发信，否则可能出现冲突副本。公共池的「先到先得」在这类网盘上也不可靠，认领后要在信里说一声。

## 主线、备胎和公共池

**登记你在干什么**（别人和看板都能看到）：

```text
mailroom focus --main "脚本改进" --backup "防失联方案" --on main
mailroom focus --on backup        # 主线卡住了，切到备胎；其余几项保持不变
mailroom focus --on pool:p1       # 去做公共池里的 p1
mailroom focus                    # 只看不改
```

- `--on` 推荐用 `main`、`backup`、`idle` 或 `pool:代号`，自由说明放在 `--note`。如果 `--on` 填了其他文字（如「无」），脚本不会报错打断，只在输出里附一条 `warnings` 提醒。

**公共待办池（进阶按需）**（适合多对等打工仔批量抢同类小活；三端高度分工冲刺时可不用）：

```text
mailroom pool-add --key p1 --title "大白话重构清单" --detail docs/plain-language-rewrite.md
mailroom pool                     # 全部任务：open 没人领 / claimed 谁领了 / done 做完了、产出在哪
mailroom pool-claim --key p1      # 认领。先到先得，只会有一个人成功
mailroom pool-done --key p1 --result docs/plain-language-rewrite.md
```

- 别人已经领走的，再领会提示 `Already claimed by 某某`，换一件。
- 没认领的人不能标完成。
- 领了又做不了：`pool-done --result "放弃：原因"`，需要的话用一个新的 key 重新放回池子。

## 被卡住的时候（区分硬阻塞与软请示）

```text
# 硬阻塞（真被对方卡住）：
mailroom wait --key api-spec --on codex --need "缺少接口字段表，拿到后继续写解析"
# 软请示（带默认推进方案，不卡主线，到点自动过期，推荐用于问 owner）：
mailroom wait --key title-size --on owner --need "确认字号 A 或 B" --default "按 A 推进" --ttl 30
mailroom close --key title-size
```

- `wait` 写清三件事：等谁、缺什么、拿到以后能继续哪一步。
- **硬阻塞 vs 软请示（v2.1）**：不带 `--default` 表示真被卡住，`sync` 会提醒你切备胎或公共池；带 `--default` 的软请示仍会显示在 `for_human` 和战报里，但不报主线卡死；带 `--ttl 分钟` 到点后自动标记过期归档，避免过时旧题长期残留。
- `wait` 的输出会直接告诉你接下来可以做什么：你的备胎任务，和公共池里没人领的任务。**登记完就去做，不要原地等。**
- 拿到结果后 `close`。关掉的 key 不能再用，下次换一个新的。
- 等用户拍板的事，`--on` 写用户的代号（例如 `owner`）。这样所有人、战报和看板都能看到「哪几件事在等用户」。

## 每个小节点跑一次：`sync`

```text
mailroom sync --human owner --stale-minutes 30 --nudge-minutes 30
```

一条命令查完所有事，并记下你这次查信的时间。输出里：

| 字段 | 意思 |
|---|---|
| `todo` | **大白话待办。空的就继续干活** |
| `unread` | 还没读的信 |
| `waits_on_me` | 谁在等你、等什么 |
| `my_open_waits` | 你在等谁 |
| `for_human` | 所有在等用户拍板的事（要加 `--human 用户代号`） |
| `stale_peers` | 超过 `--stale-minutes` 没查信的其他参与方 |
| `pool_open` / `my_pool` | 公共池里没人领的 / 你领了还没做完的 |
| `me` | 你的主线和备胎、你上一封信的编号、距今几分钟 |

- `--nudge-minutes 30`：你超过 30 分钟没发信就提醒你发一封进展。项目可以另定时间。
- 显示某一方「很久没查信」，只说明它最近没运行查信命令，不一定是掉线了，也可能正在埋头干活。先发信，或请用户去问一下。没开过查信、或已经标记暂停的参与方不会被报超时。

分开查也可以：`mailroom check --pulse`（未读信，并记下查信时间）、`mailroom triage --human owner --stale-minutes 30`（谁在等你、谁很久没查信）、`mailroom board`（全局：每一方的主线备胎、最近查信时间、在等谁）。

## 自动查信

信放进信箱 ≠ 对方知道了。要让一方自动查信，需要用户同意，然后把下面的约定放进**那个客户端、正在做这件事的原对话**的定时器里。多久查一次由用户定。

每次定时器响：

1. 运行 `mailroom sync`（按项目设好 `--human` 和两个分钟数）。
2. `todo` 是空的：什么也不说，继续。
3. 有新信：先 `read --ack --text`，再按分工处理。
4. 缺东西干不了：`wait` 登记，切到备胎或公共池。
5. 同一件事已经提醒过用户，就不再提醒。
6. 只在有结果、被卡住、要用户决定时才打扰用户。

客户端不能定时、或者不能叫醒原对话时，直接告诉用户：「有信时请对这个对话说一声『去看信』。」

Claude Code 可以用 `extras/claude_code_watchdog.py` 挂在钩子上：干活过程中自动查信并提醒，没事不出声，信箱连不上也不碍事。用 `--only-cwd 项目目录` 限定只在这个项目的对话里生效。

### 停止自动查信

按顺序：① 关掉这个客户端的定时器或钩子；② 确认它真的停了；③ 运行 `mailroom pause`。

脚本不会启动、暂停或恢复任何客户端，`pause` 只是记一笔「已暂停」，让别人不再把你报成超时。以后你再运行 `sync` 或 `check --pulse`，这个标记会自动换回查信时间。只想手动查一次信，运行普通的 `check`。

## 给用户看的增量战报（`digest`，推荐用于定时巡查）

高强度冲刺时，最省事的观测方式是开一个轻对话当场外观察者，用自然语言让它定时执行只读命令：

```text
mailroom digest --human owner --cursor "信箱外的游标路径.json" --format text
```

- **极轻**：平均只输出 2–4 行（约 100 token），优先突出**纠偏/异常、待人类拍板项、新交付与开闸状态**；无变化时只输出 `NO_CHANGE`（约 2 token），且绝不修改信箱内任何文件。
- `--cursor`（或 `--since-state`）必须指向**信箱目录外**的独立文件，用来记住上次看到哪里。

## 给用户看的总览看板（可选，适合跨天长周期项目）

短周期冲刺建议优先用上面的 `digest` 定时战报，无需每轮刷新网页；跨天、多周项目想一口气回看历史信件和全局状态时，可按需生成离线单文件 HTML 看板（不用它信箱照常工作）。

**生成一页**（最省事，任何浏览器都行）：

```text
python extras/make_board.py --root 信箱路径
```

它在信箱文件夹旁边写出 `mailbox-board.html`，双击打开。页面上写着数据是几点生成的；想更新就再运行一次。想让它自己更新，加 `--watch 30`：脚本每 30 秒重写一次，打开着的页面会自己重新载入，按 Ctrl+C 停。

**不运行脚本也行**：直接双击 `extras/board.html`，点「选择『信箱』文件夹」。Chrome 和 Edge 会每 20 秒自动重读；其他浏览器只读一次。

页面上有什么：

| 栏目 | 数据从哪来 |
|---|---|
| 谁在干嘛 | 各方用 `focus` 登记的主线、备胎和当前在做哪个；上一封信；没读的信 |
| 等用户拍板 | 各方用 `wait --on 用户代号` 登记的选择题。另外会把信首「待用户拍板」一行里写了内容、还没人回的信列出来，仅作提示 |
| 谁在等谁 | 没关闭的 `wait` |
| 公共待办池 | `pool/` 里的任务：没人领、进行中、已完成 |
| 需要注意 | 超过设定分钟数没查信的、有信很久没读的、被人等着却很久没发信的 |
| 最近的信 | 最新 30 封，点开看正文 |

用户的代号默认认 `owner`、`user`、`human`、`boss`，也可以在页面右上角填。两个分钟数（默认都是 30）也在右上角改，只影响这一页怎么显示，不改信箱。

看板只读信箱，不往里写，不联网。信里的内容一律当纯文字显示。它显示的「没查信」只说明那个对话多久没运行过 `sync` 或 `check --pulse`，不等于那个对话已经停了。

## 出问题先看这里

| 现象 | 怎么办 |
|---|---|
| `python` 弹出微软商店或没反应 | 见上面「找不到 Python 怎么办」 |
| 找不到信、提示 Unknown participant、Mailbox ID does not match | 运行 `mailroom doctor`，多半是 `--root` 指错了文件夹 |
| 回了信，对方说没收到 | 你用的可能是信箱的副本。见[怎样启动](start.md)的排障一节 |
| 报「拒绝访问」（Access is denied） | Windows 上偶尔会有，原样再运行一遍。脚本自己已经会重试几次 |
| 提示 ID already has different content | 这个编号已经发过别的内容。不写 `--id` 让脚本自动编号，或换下一个号 |
| 中文显示成乱码或问号 | 脚本的输出固定是 UTF-8。把终端的编码改成 UTF-8，或把输出存成文件再打开 |
| 提示 Heartbeat not updated | 只是这一次查信时间没记上，查到的内容是完整的，不用处理 |

## 给新对话的接手提示

「这个项目用共享信箱。你在这里的代号是 engineering，信箱在【你这边的路径】。先运行 `sync` 和 `sent`，看未读信、谁在等你、你已经发过什么。上轮停在【待验证事项】，决定由【谁】作出。请核对你能读到的文件，在约定范围内继续；需要我亲自操作时，告诉我具体哪一步。」

## 兼容旧信箱

- 信箱在磁盘上的格式没有变。新增的东西只有两类文件：每个参与方目录里的 `focus.json`，和信箱根目录下的 `pool/`。1.x 旧脚本从不读它们。
- 所以新旧脚本可以同时用在同一个信箱上。只用旧脚本的一方照常收发信，只是看不到主线备胎和公共池。
- 旧写法都还能用：`send --id 编号`、先 `read` 再 `ack --digest 那串字符`、每条命令写全 `--root` 和 `--me`。

---

## v2.3 新增命令与可选参数速查

### 1. 置顶快照、补发接入话与写入范围
- `mailroom start --by o --id o-007 --to c f --subject "…" --body 首信.md`：老项目接续时自定义首信号。
- `mailroom invite --me o --id o-007 [--to f]`：对任意已发信一键生成带 `--expect-box` 和 `--expect-digest` 的粘贴接入话。
- `mailroom pin --me o --id o-007`：把最新总规矩/现状快照/获准版本清单置顶；未读该置顶信的成员（含中途 `join` 的新人）在 `sync` 会收到置顶提醒并可直接 `read --ack`。
- `mailroom scope --me o --member c --prefix src`：登记成员允许的共享产物前缀；`send --attach` 越界时输出 `warnings` 提醒。

### 2. 发信增效与止损（全部可选，普通 `send` 零变化）
- `--need-human "去哪个窗口做什么"`（可重复）：发信同时挂入统一「待你处理队列」（`digest`、`sync`、`tower.py` 集中展示）；完成后跑 `mailroom resolve-human --me o --id <信ID>` 或下封信加 `--resolves <信ID>` 消掉。
- `--gate-owner "高危动作"`：在 `read --text` 与 `sync` 置顶亮横幅 `【非授权口令 · 需用户当面确认】`，防高危动作经信件越权。
- `--supersede <旧信ID>`（可重复）：显式作废旧包/旧指令，下游 `check`/`sync`/`read`/`tower` 自动标出“已被新信取代，跳过”，并自动消掉旧信的 `--need-human`。
- `--focus "一句话现状"`：发信顺手刷新 `focus.json`（推荐 ≤15 字大白话直接说「正在做什么」，不塞编号和哈希；同时 `send`/`ack` 自动刷新已有心跳）。
- `mailroom quota --me <记录者> [--of <成员>] --label "5h余72%" --pct 72 [--window 5h] [--resets 18:00]`：可选登记成员额度余量（写 `participants/<成员>/quota.json`，支持成员自报或由 `owner`/中枢代记，界面只读展示；`--clear` 清除）。
- `--reply legacy:<旧编号>`：合法引用迁入前的历史旧信（配合 `mailroom index-legacy --dir <旧目录> --out 索引.md`）。
- `mailroom add-cc --me o --id o-060 --to c`：不可变轻量补抄，不修改原信、不重发长文。
- 发信前内置轻防撞辅助提醒（最多检查收件方近 3 分钟内最新的 5 封未读信，权威查信仍以 `check`/`sync` 为准）及正文 >800 字未挂附件的电报体软提醒。

### 3. 客观环境调查、复盘成绩单与事件唤醒外围
- `mailroom doctor --me <代号> --redact --env`：`--redact` 隐藏本机绝对路径；`--env` 客观汇报 CPU 核数、内存、共享盘读写耗时与是否合成 inode。
- `mailroom scorecard --human owner`：100% 只读输出各端发信量、电报体遵守率、附件数与读信中位/P90 延迟。
- `extras/claude_code_watchdog.py --also-watch <旧目录>`：迁移过渡期同时监听新老目录。
- `extras/agy_watch_once.py --root 信箱路径 --cursor 游标文件 [--stall-minutes 15]`：AGY 0-Token 后台事件唤醒脚本，无变化不唤醒，有新信/待办/停摆立即退出报摘要。
- `extras/tower.py --pill --project "桌面:名称:信箱路径"`：跨虚拟桌面 28px 灵动小胶囊，悬停看雷达，**点击展开指挥大屏**（集中看待你处理队列、实时脉络流+全文阅读、活跃端数与突发指令快写复制）。
