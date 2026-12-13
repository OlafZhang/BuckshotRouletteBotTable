<div align="center">

<img src="readme_img/gameplay.jpg" alt="BotTable in-game table" width="900">

# BotTable · An Offline Bot Table for Buckshot Roulette

**Buckshot Roulette, but there's always someone at the table.**
Four AI opponents with distinct personalities, playing inside the real game — same rules, same gun, no shortcuts.

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Godot](https://img.shields.io/badge/Godot-4-478CBF?logo=godotengine&logoColor=white)
![Offline](https://img.shields.io/badge/Offline-No%20network%20needed-4ade80)
![License](https://img.shields.io/badge/License-GPLv3-blue)

![Gemini 4 Carbon](https://img.shields.io/badge/Gemini_4-Carbon-8E75B2)
![Gemini 4 Neon](https://img.shields.io/badge/Gemini_4-Neon-4285F4)
![DeepSeek V4.1 Flash 1017](https://img.shields.io/badge/DeepSeek-V4.1_Flash_1017-4D6BFE)

<a href="README.md">简体中文</a> · **English**

</div>

---

## Overview

The multiplayer table in **Buckshot Roulette** is a great time — if you can get two to four people together.
**BotTable gives that table to AI.** It opens a match in your own copy of the game, seats bots in the empty chairs, and plays a full match with you (or against each other while you watch).

This isn't a separate simulator, and it isn't a re-implementation of the rules. Every shot fired, every shell ejected, every item used is executed by **the game itself**. Bots act through the game's own request → verification → broadcast path — the same path your mouse clicks take.

What you actually get:

- **Fully offline** — no lobbies, no servers, no accounts
- **No permanent patches** — changes are applied when you open the table and reverted when the game closes; Steam launches stay vanilla
- **Two ways to play** — join as a player (you take the main seat) or spectate (all four ghosts play each other)
- **All nine multiplayer items** — handsaw, magnifier, jammer, cigarettes, beer, burner phone, adrenaline, inverter, remote
- **Adjustable rules** — five built-in presets, or tune every number yourself

<div align="center">
<img src="readme_img/demo.jpg" alt="BotTable in action" width="860">
<sub>In action: bots fighting in the real game (spectator mode also shows the live overlay in the top-right)</sub>
</div>

---

## Usage

### Requirements

- Windows 10 / 11
- A legitimate copy of Buckshot Roulette (the Steam version is fine)
- Python 3.10 or newer to run the launcher (**no `pip install` needed** — standard library only)

### Three steps

1. **Copy the whole `BotTable` folder anywhere** — desktop, D: drive, a USB stick; it does not go inside the game folder
2. **Double-click `bot_launcher.pyw`**
3. Pick mode, table size, who sits where, and the rules, then hit **Open Table & Launch**

On first run the launcher finds the game through the Steam registry and common library paths; if it can't, use **Change Folder**.

Close the game when you're done and **the launcher restores the vanilla install automatically**. Next time, just open the table again.

> If the game lives in a protected folder like `Program Files`, the launcher will ask for UAC once to write the patch.
> Keep the launcher window open while you play — it's the one that cleans up. If it gets closed, click **Restore Vanilla** next time.

<div align="center">
<img src="readme_img/launcher.jpg" alt="BotTable launcher" width="520">
<sub>The launcher: mode, table size, which ghost sits where, and the rules — all in one place</sub>
</div>

### What you can tune

| Option | What it does |
|---|---|
| **Mode** | Join as a player (seat 0) / Spectate (bots take over everything) |
| **Table size** | Heads-up 2P / symmetric 3P / full 4P — extra seats are actually removed, and the original per-player-count HP and ammo rules apply |
| **Who sits where** | Any ghost in any seat, including duplicates |
| **Rules** | Five presets, or open the rule editor to change rounds, starting HP, item caps, and per-round shell loads |
| **Skip intro** | On by default; saves ~17 seconds of intro cinematic |

<div align="center">
<img src="readme_img/editor.jpg" alt="Rule editor" width="640">
<sub>Rule editor: rounds, starting HP, on/off and caps for all nine items, four-round shell loads</sub>
</div>

### Once the match starts

- **As a player**: play normally; bots wait their turn and never take yours
- **Spectating**: a crisp live panel floats in the top-right with the full shell order, everyone's HP and items, and the last three decisions; **press `H` in-game to toggle it**

### Let an AI take the seat

Besides the launcher, there is a command-line entry point, `bot_agent.py`. Any agent that can open a terminal (Claude Code, Codex, any DSH agent, or you typing by hand) can start a table, sit in seat 0 and actually play a match, then restore the game to vanilla.

```bash
python bot_agent.py play                 # start: 4-player table, AGENT takes the first-person seat
python bot_agent.py wait                 # wait for my turn, print everything I can see
python bot_agent.py act use magnifier    # use the magnifier
python bot_agent.py act pickup           # pick up the shotgun
python bot_agent.py act shoot 2          # shoot seat 2; shoot 0 to shoot yourself
python bot_agent.py act plan "use handsaw" "pickup" "shoot 2"   # a whole combo at once
python bot_agent.py stop                 # finish: close the game, restore exe and override.cfg
```

It sends exactly the same request packets as the built-in bots; only the choice of play comes from the model outside:

| Command | What it does |
|---|---|
| `play` | Writes `BotTableRuntime.json`, patches the exe, launches the game, marks the first-person seat as `AGENT` |
| `wait` | Blocks until it is really my turn (skipping animation waits), then prints the table; `--json` for raw data |
| `act` | Submits `pickup` / `shoot <seat>` / `use <item> [target]` / `pass` and waits for confirmation |
| `act plan` | Submits a whole combo; the driver executes it step by step at the same human pace |
| `status` | Session, process and latest observation |
| `stop` | End the game and restore |

**Item grabbing is not the model's job.** Crate opening, item distribution and placing are all handled by the driver, so a slow model only has to read the table and decide on its own turn.

`wait` hands the model exactly what a human sitting there could see:

- **Which round and phase**: round N of M, and whether the table is loading, dealing items, in the gunfight or settling
- **What happened since my last action**: a running log of the table (who fired, live or blank, who took how much damage, which items were used, who got jammed)
- **How the magazine looks**: shells loaded this round, shells still in the chamber, public ratio, the probability that the next one is live, and a **shell table** — every shell's value plus where that knowledge came from (magnifier, phone, inference), with inverter flips marked `flip N` while the table keeps the original value
- **The result of my last action**: whether that shot or that beer actually came out live or blank
- **What I may do now**: legal items, shootable targets, and how to chain them
- **Game over**: when the whole match ends, `wait` reports it immediately instead of timing out

Safety nets:

- **Stale actions are rejected**: every observation carries a `seq`; an action submitted against an old observation is refused instead of firing a shot nobody asked for
- **The table never stalls**: if no external action arrives within `--timeout` (45 s by default), the built-in policy takes that step over; `play --auto --watch` hands the whole match to the built-in bots to validate your setup
- **Same pacing as the built-in bots**: pick-ups, items and grab/place actions still wait for their animations, so a fast model cannot chain actions into nonsense; `act plan` walks the same steps at the same pace
- **Plans stay safe**: if a step in `act plan` becomes illegal the driver stops the plan and logs it; if the turn has already passed, the remaining steps are dropped
- **"Confirmed" and "inferred" are kept apart**: `wait` words the next shell differently depending on where the knowledge came from — a *confirmed* shell was actually seen (magnifier or phone) and is safe to bet on, while an *inferred* one is only extrapolated from the remaining ratio and may be overturned by the very next shot. The driver only infers once one kind of shell is fully accounted for, and says "unknown" rather than guessing when the shell table's counts no longer match the chamber

Item keys: `handsaw` `magnifier` `jammer` `cigarettes` `beer` `phone` `adrenaline` `inverter` `remote`.

### Spectate a match and review it afterwards

The driver writes the whole match's event stream, one line at a time, into `BotTableSpectate.jsonl` in the BotTable folder (the workspace) — **including matches you play yourself**, with no agent hand-over and regardless of whether the HUD panel is open. `spectate_watch.py` turns that file into something readable in real time:

```bash
python spectate_watch.py            # follow the default log in the BotTable folder
python spectate_watch.py "<path>"    # follow another log
```

```text
[open] human at s0 (controller human)
[Bots] s1=Blinky, s2=Pinky, s3=Inky

  [R1] match 1 · load 1: 4 live 2 blank
  [R1] Inky fires at olafzhang  (P(live)=1)
  [R1] olafzhang takes 1 damage (4->3, hit by Inky)
  [R1] Blinky uses inverter (blank -> live)
  [R1] olafzhang fires a live shell
```

Two uses:

- **Audit a bot's decisions**: every shot carries the posterior probability `P(live)=` it acted on, so you can see exactly what it knew when it pulled the trigger — and compare that against the four ghosts' personalities to spot behaviour that doesn't fit its character
- **Find out who actually dealt the damage**: who shot whom and how much HP moved, unambiguously. Your own shot is recorded too, as `olafzhang fires a live shell` (the driver infers the shooter from the current turn seat, because it cannot intercept the packets the human client sends through the vanilla UI)

Caveats:

- The file is **truncated and rewritten** on every new match, so it holds one match; copy it beforehand if you want to keep it
- Each event is flushed and closed immediately, so nothing already logged is lost even if the game crashes mid-match
- A human's shot and a human drinking beer are indistinguishable and both recorded as "fires"; a bot drinking beer is recorded as "drinks beer, discards a …"

The full field reference for agents lives in section 3.6 of [AGENTS.md](AGENTS.md).

### Troubleshooting

To watch bot decision logs, run this from the game folder:

```bash
"Buckshot Roulette.exe" --headless
```

If you need to force a restore (handy when the launcher was killed):

```bash
python br_patch_tool.py restore "Buckshot Roulette.exe"
```

---

## The core idea: putting Pac-Man's four ghosts at the table

### Why Pac-Man

Pac-Man has four ghosts chasing you, and **each one chases differently**: one is glued to your tail, one cuts ahead to block you, one takes a shortcut from the side, and one you can never quite predict. Play long enough and you can identify them by the direction they appear from.

That's exactly what table opponents should feel like — not three difficulty sliders, but **four behaviour patterns you can recognise**.

There's an even better parallel: Pac-Man's ghosts are never omniscient. They only see a small slice of the maze and guess where you are. **Our bots are the same** — each one keeps its own little notebook with only what it's allowed to see. Nobody can peek at your hand.

<div align="center">
<img src="readme_img/ghost.jpg" alt="The ghosts have arrived" width="620">
<sub>The ghosts have arrived</sub>
</div>

### Four ghosts, four playstyles

| Ghost | In Pac-Man | At the table |
|---|---|---|
| 🔴 **Blinky** (red) | Chases your tail, speeding up as the level progresses | **Aggressive finisher**: hunts low HP, saws the barrel when a live shell is confirmed, rarely hoards |
| 🩷 **Pinky** (pink) | Doesn't follow you — cuts to where you're heading | **Patient ambusher**: hoards key items, picks targets by threat, waits one more round |
| 🟦 **Inky** (cyan) | Uses Blinky and your position to set up a pincer | **Information broker**: burns magnifiers and phones, goes after the strongest player |
| 🟠 **Clyde** (orange) | Backs off when close, wanders unpredictably | **Chaotic drift**: high risk appetite, gets muddled when the odds are murky — which makes it the hardest to read |

Their differences aren't scripted — they're **five tunable weights**:

| Parameter | Controls |
|---|---|
| `aggr` | Aggression — how early it commits to a kill |
| `risk` | Risk appetite — will it shoot a target on an unknown shell |
| `info` | Info preference — how much it spends on scouting |
| `hoard` | Hoarding — use items now or save them for the decisive round |
| `pick` | Target selection — weakest / strongest / most threatening / random |

Add a little noise, and the same ghost in the same position can choose differently twice. Clyde carries the most noise, so when the odds sit right at 50/50 it often does something inexplicable — very Clyde.

---

## How it works

### 01 · How a bot sees the world: everyone keeps their own notebook

If a bot could read the whole table, it wouldn't be playing cards — it'd be reading the answer key. So each bot has its own **Belief**, and only three kinds of things go in:

1. **Public information**: how many live and blank shells were loaded, what came out of every ejection, who used an inverter
2. **Private information**: the shell it saw with its own magnifier, the shells its own phone call announced
3. **Who hit it**: who shot me, how many times (for grudges)

Beliefs are isolated — if A looks through a magnifier, B never learns the result. Whenever a shell is fired or ejected, the chamber shortens, and every bot's "shell #N is X" notes shift down one slot and recompute.

So "the chance the next shell is live" isn't a guess — it's a real **posterior probability**. Say there are 4 live and 2 blanks and you know shell #3 is blank: the next shell is live with probability `4 / (6 - 1) = 0.8`. Bots actually compute this and decide with it.

### 02 · The decision state machine: a priority list, not a tree

A bot's brain isn't a giant if-else maze. It's a plain loop that runs every frame, in four stages:

```mermaid
flowchart TD
    T["every frame tick"] --> A["sync world state<br/>update each belief"]
    A --> B{"item on the table?"}
    B -- yes --> C["grab one, then place it"]
    B -- no --> D{"a two-step action pending?"}
    D -- yes --> E["wait for the picker<br/>send the second packet"]
    D -- no --> F{"my turn?"}
    F -- no --> T
    F -- yes --> G["ask the 7 priority questions"]
    G --> H["act once"]
    H --> I["idle 3–5 s<br/>simulate human thinking"]
    I --> T
```

Those seven questions are the entire decision chain. **The first "yes" triggers an action, and the rest are skipped**:

```mermaid
flowchart TD
    Q1{"1 HP low<br/>or bag full?"} -- yes --> A1["cigarettes"]
    Q1 -- no --> Q2{"2 don't know<br/>this shell?"}
    Q2 -- yes --> A2["magnifier / phone"]
    Q2 -- no --> Q3{"3 known blank?"}
    Q3 -- yes --> A3["inverter"]
    Q3 -- no --> Q4{"4 unknown and risky?"}
    Q4 -- yes --> A4["beer"]
    Q4 -- no --> Q5{"5 someone in the way?"}
    Q5 -- yes --> A5["jammer / remote / adrenaline"]
    Q5 -- no --> Q6{"6 live shell confirmed?"}
    Q6 -- yes --> A6["handsaw"]
    Q6 -- no --> A7["7 pick up and fire"]
```

That order defines the bot's "common sense": **survive first, gather intel, then optimise, then control, and only then deal damage**. Change the order and the bot turns into a mindless brawler.

This structure instead of a huge tree is easier to read, tune, and explain — adding a new item means inserting one check, and nothing else changes.

**Hesitation at the trigger** is modelled too: a known blank means shoot yourself (no damage, turn continues), a known live means shoot an opponent, and an unknown shell is decided by comparing probability with a personality threshold:

```
self-shot threshold = 0.32 + risk × 0.14 − aggr × 0.06
if P(live) < threshold → shoot self
```

Blinky's high `aggr` pushes the threshold down, so it only points the gun at itself when it's quite sure. Clyde's high `risk` raises it, so it gambles more often.

**Targets aren't random either.** Each bot scores every player:

```
0.38 × HP ratio + 0.27 × item count + 0.20 × "they're next" + 0.15 × "they hit me N times"
```

Once chosen, a target is **locked for 12 seconds** — real players hold grudges too. And "they hit me N times" is a genuine grudge: shoot someone and their threat score permanently rises.

| Ghost | Target strategy |
|---|---|
| Blinky | Lowest HP first (finisher) |
| Pinky | Highest threat score |
| Inky | Highest HP first (strongest) |
| Clyde | Random |

**One easy-to-miss detail: two-step items.** Jammer and adrenaline aren't one-click — you use the item, the game opens a target picker, and only then do you pick. A bot can't fire both packets at once or the game rejects it. So the code keeps a small "pending action" state: who acts, what they're doing, when to wait, and when to give up. If the window closes, it cleans up after itself instead of freezing the table.

### 03 · Why it has to start from the launcher

This is the most counter-intuitive part of the project: **you can't just double-click the game and get a bot table.**

The multiplayer table entry is a debugging switch hidden in the code, off by default; and the bot code isn't in the game package at all. To make it run, a few things have to be welded on right before the game starts:

| Step | Vanilla reality | What the launcher does | Why only it can |
|---|---|---|---|
| 1. Reach the multiplayer table | `mp_debugging = false`, no UI for it | Opens the game exe and flips one byte inside the packed script | The switch has no UI — it only exists in the file |
| 2. Make the game load our code | The game only loads what's in its own package | Writes an `override.cfg` declaring an extra startup script | That config needs a **local absolute path** — different on every PC |
| 3. Tell the bots how to play this match | The game has no idea how many seats, who sits where, which rules | Generates `BotTableRuntime.json` into the game folder | The "mission brief" is written from your checkboxes |
| 4. Actually put the bots at the table | Bot code isn't in the game package | After startup, **compiles** `bot_driver.gd` from the path in the json and attaches it | Only the launcher knows where `mods` lives |
| 5. Give you back a vanilla game | — | Watches the process, restores the exe and deletes the config on exit | Forget to restore and Steam launches land in debug mode |

In one sentence: **the launcher doesn't "launch the game" — it straps an exoskeleton onto it, helps it to the table, and takes it off afterwards.**

**Why is the patch safe?** The game is a Godot single-file exe, and the script source sits unencrypted at the end of the file. The launcher does exactly one thing: turns `var mp_debugging = false` into `var mp_debugging = true ` (one trailing space). **Same byte count**, so no offsets, file tables or checksums need to change; restoring just writes the same bytes back. No memory reading, no DLL injection, no hooks — and the patch is read back and verified before finishing.

**Does that make the bots cheaters?** No — they don't even have a channel for it. Every bot action is a standard request packet (grab, use item, pick up, shoot, secondary interaction) validated by the game's own logic and then broadcast. Everything a bot knows is something a human in that seat could see. **If a human couldn't make that play, neither can the bot.**

### 04 · Why the spectator HUD is a separate window

The game renders at `960×540` and stretches to your monitor, so anything drawn inside its own canvas looks blurry.

So spectator mode steps outside: the bot writes the table state into a small json every 0.2 seconds, and a **native window** renders it — vector-crisp text at 1080p/2K/4K. It uses Windows extended window styles to be 100% click-through, never steal focus, and stay out of the taskbar. It hides when you alt-tab away, snaps back to the game's top-right corner when you return, and **`H`** toggles it.

### 05 · Why the bots used to look jerky

Requests are millisecond-fast, but every action in the game has choreography: the crate opens, the item is lifted, the crate closes, the shotgun is raised and racked. With only tens of milliseconds between requests you get "the crate is still closing while the next item is already in hand" or "the gun fires before it is raised".

So every wait lives in one **pacing table** (milliseconds):

| Key | Covers | Default |
|---|---|---|
| `action` | thinking pause between items and shots | 3000–5000 |
| `grab` | one grab / one place (crate animations) | 2000–3200 |
| `pickup` | pickup to trigger (raise and rack animations) | 2800–3800 |
| `secondary` | jammer / adrenaline: first step finishing before targeting | 3000–5000 |

Override any of them in `BotTableRuntime.json`:

```json
"pacing": { "action": [3000, 5000], "grab": [2000, 3200] }
```

The pickup window is deliberately generous: an earlier build waited 1.75 s and occasionally fired before the shotgun was up, which read as a shot out of nowhere. It also only fires once the game really has `is_holding_shotgun` set.

### 06 · How an external agent plugs in

There is no network port and no debug console. The external agent talks through **two json files**, the same trick as the spectator HUD. They live in the BotTable folder by default (`bot_table_dir` in the runtime config), not in the game install directory:

```
BotTableAgentState.json   game writes → agent reads: what I see, what I may do, my seq
BotTableAgentAction.json  agent writes → game reads: what to do, echoing the same seq
```

When the `AGENT` seat has the turn, the driver writes everything a human sitting there would see: own HP and inventory, opponents' HP and item counts, public shell ratio, shells confirmed with a magnifier or phone, and the posterior probability that the next shell is live. Then it waits for an action with a matching `seq` and sends the exact same `PipeData` packets the built-in bots use.

If nobody answers, `timeout_ms` in the observation hands that step back to the built-in policy, so a stalled model never freezes the table. That is also why `play --auto` can finish a match on its own.

---

## Files

| File | Role |
|---|---|
| `bot_launcher.pyw` | Dark GUI launcher (double-click) |
| `bot_agent.py` | Command-line agent entry: start, observe, act, restore |
| `spectate_watch.py` | Spectate-log follower: turns `BotTableSpectate.jsonl` into readable play-by-play for reviews |
| `mods/bot_arena.gd` | First hop inside the game: validate config, restore locale, inject rules, switch to the table scene |
| `mods/bot_driver.gd` | The bot brain: beliefs, persona weights, all nine item protocols, decision state machine |
| `hud_overlay.py` | High-DPI click-through overlay (shared by spectator and agent modes) |
| `hud_runner.py` | Standalone overlay process for agent mode |
| `presets_manager.py` | Rule data model, five built-in presets, `presets.json` persistence |
| `preset_editor.py` | Rule editor dialog |
| `br_patch_tool.py` | Parse the embedded game package, inspect state, equal-length byte patching and restore |
| `presets.json` | Your saved custom rules (travels with the folder) |
| `readme_img/` | Images used by the README |

## Limitations

- **Windows only** — the patch touches an exe and the overlay uses Win32 APIs
- **Four players max** — the game itself has four seats
- **You need the game** — no game files are bundled or distributed
- **Coexists with other mods** — `override.cfg` is merged and only manages its own line; the exe patch is equal-length and reverted on exit

## License

Released under the **GNU General Public License v3.0** — full terms in [LICENSE](LICENSE).

You're free to use, modify and redistribute it, provided derivative distributions stay open under the same license.

---

<div align="center">

### Built with

This project was built with the help of:

![Gemini 4 Carbon](https://img.shields.io/badge/Gemini_4-Carbon-8E75B2)
![Gemini 4 Neon](https://img.shields.io/badge/Gemini_4-Neon-4285F4)
![DeepSeek V4.1 Flash 1017](https://img.shields.io/badge/DeepSeek-V4.1_Flash_1017-4D6BFE)

<sub>Unofficial project, not affiliated with the game's developers. For single-player entertainment — please buy the game.</sub>

</div>
