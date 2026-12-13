# AGENTS.md

给任何 AI agent 的操作手册：怎么自己开一局《恶魔轮盘》的 Bot 牌桌、怎么自定义这一局的规则、怎么出牌、怎么收尾。

面向人类读者的介绍在 [README.md](README.md)；这里只写"你要执行什么"。

---

## 0. 先确认环境

```bash
python bot_agent.py status
```

- 能打印出「游戏：D:\...\Buckshot Roulette_windows」就说明已找到游戏本体
- 「会话：没有在跑的对局」是正常状态
- 如果找不到游戏目录，用 `--game "<含 Buckshot Roulette.exe 的文件夹>"` 指定

> 游戏必须安装在本机，并且当前没有在运行。补丁、还原都由 CLI 自动处理，不要手动改游戏目录。

### 0.1 权限边界（DSH 沙箱下怎么跑）

- 通道文件（`BotTableAgentState.json` / `BotTableAgentAction.json`）、HUD 快照、旁观流水现在都写在**本工作区**，所以 `wait` / `act` / `status` / `spectate_watch.py` 只需要工作区权限，可以在 `workspace-write` 沙箱里直接跑。
- `play` / `stop` 仍必须写游戏目录（exe 补丁、`override.cfg`、`BotTableRuntime.json`）。在 `workspace-write` 下会报「游戏主程序当前不可写 … ③」；用一次 `danger-full-access` 执行这两条，或把游戏目录加入可写白名单。
- 游戏进程由 `play` 拉起；如果它写不了工作区里的通道文件，说明 `play` 是以受限令牌启动的，改用越权会话重开即可。
- 如果看到 `__pycache__\...pyc: Permission denied`，那是本机 ACL 残留（工作区被标了低完整性），不影响功能；用 `python -B` 或设 `PYTHONDONTWRITEBYTECODE=1` 可消掉这行噪音。

---

## 1. 最短路径（打完一局）

```bash
python bot_agent.py play --total 4          # 开桌，AGENT 坐 0 号位
python bot_agent.py wait                    # 等我行动，打印这一手看到的局面
python bot_agent.py act pickup              # 拾枪
python bot_agent.py act shoot 2             # 打 2 号位
python bot_agent.py stop                    # 收工：关游戏 + 还原原版
```

每一手都是「`wait` 看局面 → `act` 下指令」的循环，直到 `stop`。

`wait` 会一直阻塞到**真正轮到你**（跳过还在播动画的等待期）。它默认最多等 180 秒，超时返回退出码 4，再 `wait` 一次即可。

---

## 2. 自定义这一局

`play` 支持这些旋钮，全部可以组合：

| 参数 | 取值 | 说明 |
|---|---|---|
| `--total` | `2` / `3` / `4` | 上桌人数，默认 4 |
| `--seat` | 该人数的自然座位之一 | AGENT 坐哪（默认 0，主视角）；2 人是 `0,2`，3 人是 `0,1,3`，4 人是 `0,1,2,3` |
| `--personas` | 逗号分隔的性格名 | 其余座位依次坐谁，默认 `Blinky,Pinky,Inky,Clyde` 循环 |
| `--preset` | 预设名 | 用哪套规则；默认沿用 `presets.json` 里正在用的那份 |
| `--rules` | JSON 文件路径或内联 JSON | **完全自定义规则**，优先级高于 `--preset` |
| `--pace` | `human` / `normal` / `fast` | 动作节奏档，默认 `human`（3–5 秒） |
| `--pacing` | `action=3000,5000;grab=2000,3200` | 逐项覆盖节奏，单位毫秒 |
| `--timeout` | 秒 | 单步等待外部指令的超时，默认 45；超时回退内置策略 |
| `--auto` | 开关 | 不开外部接管，让内置 bot 代打（配合 `--watch` 等打完） |
| `--no-hud` | 开关 | 不显示右上角的战况面板 |
| `--watch` | 开关 | 前台等到游戏结束并自动还原 |

性格名只有四个：`Blinky`（激进收割）、`Pinky`（谨慎伏击）、`Inky`（情报算计）、`Clyde`（混沌醉步）。可以重复，比如 `--personas Clyde,Clyde`。

### 2.1 自定义规则：先拿模板

```bash
python bot_agent.py rules --out rules.json        # 导出当前规则
python bot_agent.py rules --preset "原版标准规则" --out rules.json   # 或基于某个预设
```

内置预设名：`原版标准规则`、`纯枪法 · 零道具`、`道具狂欢 · 满配桌`、`一血生死局`、`侦察与算计`。

然后改 `rules.json`，再用它开桌：

```bash
python bot_agent.py play --rules rules.json
```

也可以一次内联，不落盘：

```bash
python bot_agent.py play --rules '{"number_of_rounds":1,"round_property_array":[{"round_index":0,"starting_health":1}]}'
```

> 没写的字段会自动补成默认值，所以上面这条就是「1 回合、1 血、其余原版」的一血生死局。

### 2.2 规则字段

```jsonc
{
  "number_of_rounds": 3,            // 1–3 场，打完这么多回合就结算
  "skipping_intro": true,           // 固定为 true，省掉 17 秒开场
  "round_property_array": [         // 每一场的规则，索引 0–2
    {
      "round_index": 0,
      "starting_health": 3,         // -1 随机，或 1–6
      "item_properties": [
        {
          "item_id": 1,
          "max_per_player": 2,      // 每人上限 1–8
          "max_on_table": 32,       // 桌面总量 1–32
          "is_ingame": true         // 这场是否启用
        }
      ],
      "shell_load_properties": [    // 四轮装填配比，sequence_index 0–3
        {
          "sequence_index": 0,
          "number_of_lives": -1,    // -1 随机，或 0–10
          "number_of_blanks": -1,   // -1 随机，或 0–10
          "number_of_items": -1     // -1 随机，或 0–8（这轮发几件道具）
        }
      ]
    }
  ]
}
```

道具 id：

| id | 道具 | id | 道具 |
|---|---|---|---|
| 1 | 手锯 | 6 | 一次性电话 |
| 2 | 放大镜 | 8 | 肾上腺素 |
| 3 | 干扰器 | 9 | 逆变器 |
| 4 | 香烟 | 10 | 遥控器 |
| 5 | 啤酒 | | |

### 2.3 几个现成的玩法

```bash
# 内置预设：纯枪法 / 一血生死局 / 道具狂欢
python bot_agent.py play --preset "纯枪法 · 零道具"
python bot_agent.py play --preset "一血生死局"

# 自定义：一场定胜负、1 血
python bot_agent.py play --rules '{"number_of_rounds":1,"round_property_array":[{"round_index":0,"starting_health":1}]}'

# 自定义：三场都关掉道具
# 注意：只写 round_index 0 时，后两场仍按默认（全开）；要三场一致就每个场次都写
python bot_agent.py rules --out rules.json    # 导出后把三场的 is_ingame 全改成 false
python bot_agent.py play --rules rules.json
```

### 2.4 战况面板

`play` 会在游戏右上角拉起一块实况面板（和纯观战模式同一个窗口）：

- 显示每个人的血量、道具数、当前阶段、最近几条关键事件
- 弹序区显示的是**你这个座位已知的弹序**：实/空/`?`，不会把真实弹序写进面板文件，免得外部程序读文件偷看答案
- 游戏里按 `H` 随时开关；`stop` 会一并关掉面板；不想要就加 `--no-hud`

---

## 3. 出牌接口

### 3.1 `wait` 给什么

```
第 2/3 场 · 你的座位 AGENT (s0) · 阶段 对枪中 · 观察 seq=21 · 轮到你了
你    HP 2/3 · 未持枪 · 道具：逆变器<inverter>、手锯<handsaw>
对手  s2 Pinky HP 1/3 · 道具×2
弹夹  本轮装填 3实4空 · 还剩 4 发（2实2空） · 已知 [0]=空 · P(下一发实弹)=0.667
弹序  1:空(镜) 2:? 3:实(推) 4:实(电翻1)
下一发确认：空包（放大镜看到）
你上一手：shoot → 实弹
这一手之间：
      - Pinky 拾枪瞄准
      - Pinky 打出 空包
可做：pickup | use handsaw | use inverter | pass
也可以一次给一串：act plan "use handsaw" "pickup" "shoot 2"
（外部动作请回传 seq=21；超时 45000ms 后内置策略接手）
```

- **第 N/M 场**：这一局一共 M 场，现在是第 N 场；每场血量重置、全员复活
- **阶段**：`对枪中` 才会轮到你；`装填弹夹` / `分发道具` / `场次结算` 时 `wait` 会继续等，不会拿旧快照骗你
- **这一手之间**：从你上一手结束到现在的全场事件（开枪、实/空包、伤害、道具、干扰、装填）
- **弹序**：见下面 3.2
- **你上一手**：上一枪/上一口啤酒的实际结果（实弹还是空包，以及这一发的来源）
- **上一场赢家**：每场结算时事件流会写「第 N 场结束：X 获胜」，下一场开局时 `wait` 也会带一行「上一场赢家：sN」
- **对局结束**：整局打完时 `wait` 会直接打印「对局结束（最后一场赢家是 sN）」，退出码 0，不会一直等到超时
- `--json` 输出原始字段；`--any` 允许在对手回合、装填/分发道具阶段也打印快照
- `--now` 跳过「还在播动画」的等待，立刻拿当前快照（此时 `ready_in_ms` 可能仍大于 0）

### 3.2 弹序表

`弹序 1:空(镜) 2:? 3:实(推) 4:实(电翻1)` 这一行就是弹序表：从左到右是**这一轮装填后按打出顺序排的每一发**，已经打出的会从表里移走。

| 记号 | 含义 |
|---|---|
| `实` / `空` | 这一发是实弹 / 空包 |
| `?` | 还不知道 |
| `(镜)` | 放大镜看到的 |
| `(电)` | 一次性电话预告的 |
| `(推)` | 推断的：剩余实弹全标完后，剩下的必然都是空包（反之亦然） |
| `(翻1)` | 这一发被逆变器翻过 1 次；**表里记的始终是最初的状态**，翻偶数次等于没翻 |

几条约定：

- **逆变器不写值**：翻几次都只累加 `翻N`，表里的原始状态不动。判断"这一发实际是什么"看 `下一发确认`（放大镜/电话证实过的）或 `下一发推断`（按配比推的），两者都会把翻转次数算进去
- **退弹也进表**：啤酒退掉的那一发会从表里移除，并在事件里记成「喝啤酒，退掉一发实弹/空包」
- **推断是实时刷新的**：某一轮只剩实弹（或只剩空包）时，表里剩下的 `?` 会立刻标成对应值，来源记为 `(推)`
- **推断会被校准**：驱动自己发起的动作打出的弹与表里记的不一致时，会清空该座位的已知弹位；如果表里的已知数与 belief 计数矛盾（例如被人类动作扣减过），也会自愈清空。两种情况都会在「这一手之间」留一条提示
- **`确认` 和 `推断` 不是一回事**：`下一发确认：实弹（放大镜看到）` 是事实，可以照此下注；`下一发推断：实弹（按配比推算，未证实）` 只是按剩余配比推出来的，可能被下一发推翻。推断只在某一类弹全部定位后才出现，计数对不上时驱动直接报「未知」，不硬猜

### 3.2.1 每个 Bot 各记各的账

弹序表不是全场共用一份，每个座位都有自己的 `live/blank/known` 和一条观察管线：

- **同一个起点**：装填配比是桌面上人人可见的，所有座位从这里开始记账
- **各看各的**：之后每打出一发，各座位自己决定记不记得。自己动手那一下必然看见；别人那几枪要「注意到」才算数（性格里的 `aware`：Inky 0.99、Blinky 0.95、Pinky 0.88、Clyde 0.68）
- **没看清就不猜**：漏看一发时不动账面（宁可多留几发「不知道」），并把本轮标记为不可信——之后不再拿这份账目下「必是实弹/必是空包」的结论，只按剩余配比估概率。避免一个猜错的数把整条弹序带偏
- **私密侦察只归自己**：放大镜/电话的结果只写进使用者的表，别人看不到
- **推断力也不同**：`infer` 决定它愿不愿意把剩余弹序补全。Inky 会把整条标死，Clyde 常常只剩一个概率

所以同一时刻，不同 Bot 对「下一发」可能给出不同答案，这是设计使然，不是 bug。调试时控制台会打一行 `[DRV] 各自信念：Pinky #1 3实/1空(漏1)  Blinky 2实/1空  ...`，数字不一样就说明分叉了。

另外，驱动确认「这一发打出了什么」时优先用**上一帧弹夹首发**（`sequence_in_shotgun[0]`），再用一轮的装填配比做硬校验：读到的弹种若会让本轮某一类超过装填量，就按另一类处理，并在控制台打「实弹数已到装填上限，这一发按空包处理」。`MAIN_shell_to_eject` / `MAIN_shooter_shell` 在打出后会短暂挂着上一发的值，不能单独信。

### 3.3 `act` 单动作

```bash
python bot_agent.py act pickup
python bot_agent.py act shoot 2          # 打自己用 shoot 0
python bot_agent.py act use beer
python bot_agent.py act use jammer 1     # 干扰器，目标 1 号位
python bot_agent.py act use adrenaline 2 # 肾上腺素，优先偷 2 号位的道具
python bot_agent.py act pass             # 这一手不动
```

道具短名：`handsaw` `magnifier` `jammer` `cigarettes` `beer` `phone` `adrenaline` `inverter` `remote`。

### 3.4 `act plan` 动作组合

一次交一整串，Bot 按动画节奏逐步执行，中间不用你再发指令：

```bash
python bot_agent.py act plan "use handsaw" "pickup" "shoot 2"
python bot_agent.py act plan "use beer" "pickup" "shoot 2" "pass"
```

- 写了 `shoot` 但手上还没枪时，会自动补一步 `pickup`
- 哪一步不合法就立即停手，并在「这一手之间」里留一条「计划中断」
- 如果这一手已经结束（轮不到自己），剩余步骤直接作废

### 3.5 时序规则

- 观察带 `seq`；`act` 会自动回传当前 `seq`。**拿旧观察下指令会被判 `stale` 拒掉**，不会打出莫名其妙的一枪
- 动作提交后如果游戏还在播上一步的动画，会排队，等动画结束自动执行；CLI 超时返回退出码 4 时不要重试，先 `wait`
- 退出码：`0` 成功；`2` 动作被拒（看输出原因）；`3` 过期；`4` 还在等待

### 3.6 旁观一局：事件流水落盘

驱动会把整局的事件流水逐行写进**工作区**的 `BotTableSpectate.jsonl`（runtime 里的 `bot_table_dir`），**人类自己玩的局也记**——这条通道不依赖 agent 接管，也不依赖右上角 HUD 是否开着。

```bash
python spectate_watch.py                    # 跟读工作区里的默认日志
python spectate_watch.py "<其他日志路径>"     # 指定别的日志（例如旧版留在游戏目录的那份）
```

每行一个 JSON：

```jsonc
{"t":123,"kind":"open","human_seat":0,"human_controller":"human","bots":[{"seat":1,"persona":"Blinky"}],"rounds":3}
{"t":456,"r":0,"text":"第 1 场 · 第 1 轮装填：4 实 2 空"}
{"t":789,"r":0,"text":"Blinky 开枪 → olafzhang  (P实=0.5)"}
{"t":800,"r":0,"text":"olafzhang 受到 1 点伤害（4→3，被 Blinky 打中）"}
```

- `kind: "open"` 是表头，每次开桌写一次，记下人类坐哪、对手是谁、总共几场（`rounds` 是实际场数，不再是 0）
- 表头每次开桌都会变，`spectate_watch.py` 据此判断新的一局，不会因为「新局比旧局长」而错位
- 之后每条事件一行：`r` 是场次索引（从 0 起），`text` 是战况文本
- 装填事件带「第 k 轮」；一场最多 4 轮，同一场的 4 次装填不会再都写成「第 1 场装填」
- 事件里的 `P实=` 是**当时这个 bot 的后验概率**，复盘决策靠它
- 每条写完即关文件，游戏中途崩掉也不丢已经记下的部分
- **每次开桌会截断重写**，一局一个文件；要留档就提前复制一份

有了这份流水就能做三件事：查某个 bot 在什么概率下开的枪、查伤害到底是谁打的、按性格设定审计 bot 有没有反常行为。

> 人类的开枪和退弹也会被记成 `<名字> 打出 实弹/空包`（驱动用「当前回合座位」反推开枪者，因为拦不到人类走原版 UI 发的请求包）。人类喝啤酒仍统一记作「打出」；Bot 自己的啤酒现在会记成「喝啤酒，退掉一发…」。

---

## 4. 收尾与故障

- **一局结束一定 `stop`**：它会关游戏并把 exe、`override.cfg`、临时 json 全部还原
- 如果 `stop` 失败或进程卡死：`python br_patch_tool.py restore "<游戏目录>\Buckshot Roulette.exe"`
- 不会同时开两局：会话 PID 仍存活时 `play` 拒绝；上次进程已退出时允许新开（`status` 会显示「上次残留」）
- 不要用启动器（`bot_launcher.pyw`）和 CLI 同时开桌
- 不要手动编辑游戏目录里的 `BotTableRuntime.json`；通道文件 `BotTableAgentState.json` / `BotTableAgentAction.json` 现在在工作区，同样不要手改

自检：

```bash
python bot_agent.py status
python bot_agent.py play --auto --watch     # 全程内置 bot，验证环境是否正常
```

---

## 5. 它在背后怎么跑（需要排查时再看）

```
BotTable
├── bot_launcher.pyw      图形启动器（人类用；agent 不需要）
├── bot_agent.py          ← 你用的入口：开桌 / 观察 / 出牌 / 收桌
├── spectate_watch.py     旁观日志跟读：把 BotTableSpectate.jsonl 转成可读流水
├── mods/bot_arena.gd     进游戏后注入规则、挂载驱动
├── mods/bot_driver.gd    游戏内驱动：信念、性格、道具协议、节奏表、agent 通道
├── hud_overlay.py        实况悬浮窗的渲染与 Win32 样式
├── hud_runner.py         独立拉起的悬浮窗进程（agent 模式用）
├── presets_manager.py    规则数据模型与预设
├── br_patch_tool.py      exe 等长字节补丁与还原
└── presets.json          规则预设与最近使用
```

游戏与 CLI 之间靠两个 json 通信，默认都落在**工作区**（runtime 里的 `bot_table_dir`）：

- `BotTableAgentState.json`：游戏写、你读（局面 + `seq`）
- `BotTableAgentAction.json`：你写、游戏读（动作 + 同一个 `seq`）

同一目录下还有 `BotTableHud.json`（面板快照）和 `BotTableSpectate.jsonl`（复盘流水）。只有 `BotTableRuntime.json`、`override.cfg` 和 exe 补丁仍留在游戏目录。

节奏表（毫秒，可在 `--pacing` 里覆盖）：`action` 3000–5000、`grab` 2000–3200、`pickup` 2800–3800、`secondary` 3000–5000。慢是故意的：每个动作都要等抬箱、落箱、举枪、上膛的动画播完。
