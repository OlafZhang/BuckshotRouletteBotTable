"""BotTable · 让任意 AI agent 接管牌桌的命令行入口。

游戏里的 BotTable 驱动会把「主视角座位」的观察写进游戏目录的
`BotTableAgentState.json`，并等待 `BotTableAgentAction.json` 里的动作。
这个脚本就是读写这两个文件、顺带负责开桌与还原的那层胶水。

典型用法（agent 在终端里一步步来）：

    python bot_agent.py play                 # 开桌并让 AGENT 坐上 0 号位
    python bot_agent.py wait                 # 等轮到我，打印当前局面
    python bot_agent.py act use magnifier    # 用放大镜
    python bot_agent.py act pickup           # 拾枪
    python bot_agent.py act shoot 2          # 打 2 号位
    python bot_agent.py stop                 # 收工，游戏退出并还原成原版

也可以 `python bot_agent.py play --auto --watch`：不开外部接管，
直接让内置四鬼替你打完并自动还原，用来验证环境是否正常。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import br_patch_tool  # noqa: E402
from presets_manager import BUILTIN_PRESETS, PresetStore, normalize_customization  # noqa: E402

EXE_NAME = "Buckshot Roulette.exe"
RUNTIME_NAME = "BotTableRuntime.json"
AGENT_STATE_NAME = "BotTableAgentState.json"
AGENT_ACTION_NAME = "BotTableAgentAction.json"
HUD_STATE_NAME = "BotTableHud.json"
SESSION_NAME = ".bot_agent_session.json"

SEATS_BY_TOTAL = {2: [0, 2], 3: [0, 1, 3], 4: [0, 1, 2, 3]}
DEFAULT_PERSONAS = ["Blinky", "Pinky", "Inky", "Clyde"]

# 节奏档位：毫秒区间。human 是默认的「像个人」节奏，其余留给调试。
PACE_PROFILES = {
    "human": {
        "action": [3000, 5000],
        "grab": [2000, 3200],
        "pickup": [2800, 3800],
        "secondary": [3000, 5000],
    },
    "normal": {
        "action": [2200, 3800],
        "grab": [1500, 2600],
        "pickup": [2400, 3200],
        "secondary": [2200, 3800],
    },
    "fast": {
        "action": [400, 900],
        "grab": [300, 600],
        "pickup": [1700, 2000],
        "secondary": [400, 900],
    },
}


# ---------------------------------------------------------------- 基础工具
def _utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _steam_libraries() -> list[str]:
    libs: list[str] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = winreg.QueryValueEx(key, "SteamPath")[0]
    except Exception:
        steam = ""
    if steam:
        libs.append(os.path.normpath(steam))
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        if os.path.exists(vdf):
            try:
                with open(vdf, encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if '"path"' in line:
                            parts = line.split('"')
                            if len(parts) >= 4:
                                libs.append(os.path.normpath(parts[3].replace("\\\\", "\\")))
            except Exception:
                pass
    return libs


def find_game_dir() -> str | None:
    parent = os.path.dirname(BASE)
    if os.path.exists(os.path.join(parent, EXE_NAME)):
        return parent
    for lib in _steam_libraries():
        cand = os.path.join(lib, "steamapps", "common", "Buckshot Roulette", "Buckshot Roulette_windows")
        if os.path.exists(os.path.join(cand, EXE_NAME)):
            return cand
    for drive in "CDEFGH":
        cand = rf"{drive}:\SteamLibrary\steamapps\common\Buckshot Roulette\Buckshot Roulette_windows"
        if os.path.exists(os.path.join(cand, EXE_NAME)):
            return cand
    return None


def can_write_file(path: str) -> bool:
    try:
        with open(path, "r+b"):
            return True
    except Exception:
        return False


def write_probe_error(path: str) -> str | None:
    """可写返回 None，否则返回原始异常描述；用来区分「被占用」「没权限」「沙箱限制」。"""
    try:
        with open(path, "r+b"):
            return None
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"


def read_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def remove_quietly(path: str) -> str | None:
    try:
        os.remove(path)
    except FileNotFoundError:
        return None
    except Exception as exc:
        return str(exc)
    return None


def merge_override_cfg(game_dir: str) -> None:
    """把 BotArena autoload 合并进 override.cfg，保留其它 mod 的配置。"""
    path = os.path.join(game_dir, "override.cfg")
    entry = 'BotArena="%s"' % os.path.join(BASE, "mods", "bot_arena.gd").replace("\\", "/")
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("BotArena=")]
    stripped = [ln.strip() for ln in lines]
    if "[autoload]" in stripped:
        lines.insert(stripped.index("[autoload]") + 1, entry)
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += ["[autoload]", entry]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def remove_bot_autoload(game_dir: str) -> None:
    path = os.path.join(game_dir, "override.cfg")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8", errors="ignore") as fh:
        text = fh.read()
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("BotArena=")]
    meaningful = [ln for ln in lines if ln.strip() and not ln.strip().startswith("[")]
    if not meaningful:
        os.remove(path)
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- 会话
def session_path() -> str:
    return os.path.join(BASE, SESSION_NAME)


def load_session() -> dict | None:
    return read_json(session_path())


def save_session(data: dict) -> None:
    write_json(session_path(), data)


def clear_session() -> None:
    remove_quietly(session_path())


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            code = ctypes.c_ulong(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel32.CloseHandle(handle)
            return bool(ok) and code.value == 259
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def resolve_game(explicit: str | None) -> str:
    if explicit:
        path = os.path.abspath(os.path.expanduser(explicit))
        if os.path.isfile(path):
            path = os.path.dirname(path)
        if os.path.exists(os.path.join(path, EXE_NAME)):
            return path
        raise SystemExit(f"这个目录里没有 {EXE_NAME}：{path}")
    sess = load_session()
    if sess and sess.get("game") and os.path.exists(os.path.join(str(sess["game"]), EXE_NAME)):
        return str(sess["game"])
    found = find_game_dir()
    if not found:
        raise SystemExit("没有自动找到游戏目录，请用 --game 指定包含 Buckshot Roulette.exe 的文件夹")
    return found


def channel_dir() -> str:
    """agent 通道文件所在目录。

    driver 现在把观察/动作写到 runtime 的 bot_table_dir（工作区），CLI 也读写这里，
    这样 wait/act 只需要工作区权限，不必越权写游戏安装目录。
    """
    return BASE


def agent_state_path(game: str | None = None) -> str:
    return os.path.join(channel_dir(), AGENT_STATE_NAME)


def agent_action_path(game: str | None = None) -> str:
    return os.path.join(channel_dir(), AGENT_ACTION_NAME)


# ---------------------------------------------------------------- 开桌 / 收桌
def _pace_from_args(args: argparse.Namespace) -> dict:
    pace = dict(PACE_PROFILES[getattr(args, "pace", "human")])
    raw = getattr(args, "pacing", None)
    if raw:
        for chunk in str(raw).split(";"):
            chunk = chunk.strip()
            if not chunk or "=" not in chunk:
                continue
            key, val = chunk.split("=", 1)
            parts = [p.strip() for p in val.split(",") if p.strip()]
            if len(parts) == 1:
                lo = hi = int(parts[0])
            elif len(parts) >= 2:
                lo, hi = int(parts[0]), int(parts[1])
            else:
                continue
            pace[key.strip()] = [lo, hi]
    return pace


def _load_rule_source(raw: str) -> dict:
    """--rules 既可以是 json 文件，也可以直接是一段 json 文本。"""
    text = raw.strip()
    path = os.path.abspath(os.path.expanduser(text))
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise SystemExit(f"规则文件不是 JSON 对象：{path}")
        return data
    try:
        data = json.loads(text)
    except Exception as exc:
        raise SystemExit(f"--rules 既不是存在的文件、也不是合法 JSON：{exc}")
    if not isinstance(data, dict):
        raise SystemExit("--rules 需要一段 JSON 对象")
    return data


def _match_customization(preset: str | None, rules: str | None = None) -> dict:
    """规则来源：--rules 自定义 > --preset 指定预设 > 启动器里正在用的那份。"""
    store = PresetStore()
    if rules:
        cfg = _load_rule_source(rules)
    elif preset:
        if preset not in store.all_names():
            names = "、".join(store.all_names())
            raise SystemExit(f"没有这个预设：{preset}（可选：{names}）")
        cfg = store.get_preset(preset)
    else:
        cfg = store.working_config
    out = normalize_customization(cfg)
    out["skipping_intro"] = True
    return out


def _seat_plan(total: int, seat: int, personas: list[str]) -> tuple[list[int], list[dict]]:
    seats = SEATS_BY_TOTAL[total]
    bots: list[dict] = []
    idx = 0
    for s in seats:
        if s == seat:
            continue
        name = personas[idx % len(personas)] if personas else DEFAULT_PERSONAS[idx % 4]
        bots.append({"seat": s, "persona": name})
        idx += 1
    return seats, bots


def cmd_play(args: argparse.Namespace) -> int:
    game = resolve_game(args.game)
    exe = os.path.join(game, EXE_NAME)
    sess = load_session()
    if sess and pid_alive(int(sess.get("pid", 0))):
        print(f"已经有一局在跑（PID {sess.get('pid')}）。先 python bot_agent.py stop")
        return 2
    if not can_write_file(exe):
        reason = write_probe_error(exe) or "未知原因"
        print(f"游戏主程序当前不可写（{reason}）")
        print("  可能是：① 游戏进程仍在后台占用 exe；")
        print("          ② 目录需要管理员权限（如 Program Files）；")
        print("          ③ 当前会话/沙箱限制了该目录写入 —— 表现为读得到、写不了，errno 13。")
        print("  如果是 ③，用带 danger-full-access 的会话执行 play/stop（或把游戏目录加入可写白名单）。")
        print("  wait/status 只读，可以在工作区沙箱内跑；通道文件也已经挪到工作区。")
        return 2

    total = int(args.total)
    seat = int(args.seat)
    if total not in SEATS_BY_TOTAL:
        print("人数只能是 2 / 3 / 4")
        return 2
    if seat not in SEATS_BY_TOTAL[total]:
        print(f"{total} 人桌的自然座位是 {SEATS_BY_TOTAL[total]}，{seat} 号位坐不上")
        return 2

    personas = [p.strip() for p in (args.personas or "").split(",") if p.strip()]
    for p in personas:
        if p not in DEFAULT_PERSONAS:
            print(f"没有这只鬼：{p}（可选：{'、'.join(DEFAULT_PERSONAS)}）")
            return 2
    if args.agent_persona not in DEFAULT_PERSONAS:
        print(f"没有这只鬼：{args.agent_persona}（可选：{'、'.join(DEFAULT_PERSONAS)}）")
        return 2

    seats, bots = _seat_plan(total, seat, personas)
    pace = _pace_from_args(args)
    runtime = {
        "bot_table_dir": BASE.replace("\\", "/"),
        "human_seat": seat,
        "human_autopilot": bool(args.auto),
        "human_controller": "bot" if args.auto else "external",
        "agent_timeout_ms": int(float(args.timeout) * 1000),
        "active_seats": seats,
        "bots": bots,
        "match_customization": _match_customization(args.preset, args.rules),
        "pacing": pace,
    }

    if args.auto:
        bots.append({"seat": seat, "persona": args.agent_persona})
        runtime["bots"] = bots

    write_json(os.path.join(game, RUNTIME_NAME), runtime)
    br_patch_tool.apply_patches(exe, mp_debugging=True, skip_intro=False)
    merge_override_cfg(game)
    for name in (AGENT_STATE_NAME, AGENT_ACTION_NAME, AGENT_STATE_NAME + ".tmp", AGENT_ACTION_NAME + ".tmp"):
        remove_quietly(os.path.join(channel_dir(), name))
        remove_quietly(os.path.join(game, name))  # 旧版本把通道写在游戏目录，顺手清掉

    proc = subprocess.Popen([exe], cwd=game)
    hud_pid = 0 if args.no_hud else _launch_hud(int(proc.pid))
    save_session({
        "game": game,
        "exe": exe,
        "pid": int(proc.pid),
        "hud_pid": hud_pid,
        "mode": "auto" if args.auto else "agent",
        "seat": seat,
        "total": total,
        "started_at": int(time.time()),
        "timeout_ms": runtime["agent_timeout_ms"],
    })

    mode_text = (
        f"内置 {args.agent_persona} 代打 {seat} 号位"
        if args.auto
        else f"AGENT 接管 {seat} 号位（单步超时 {args.timeout}s，超时会回退内置策略）"
    )
    print(f"已开桌：{total} 人局，{mode_text}")
    print(f"游戏目录：{game}")
    print(f"进程 PID：{proc.pid}")
    if hud_pid:
        print(f"战况面板：已在右上角开启（进程 {hud_pid}，游戏里按 H 可隐藏）")
    print(f"节奏：{args.pace} 档" + (f"，并按 --pacing 覆盖" if args.pacing else ""))
    if args.auto:
        print("下一步：python bot_agent.py status 看进度；--watch 会等打完自动还原")
    else:
        print("下一步：python bot_agent.py wait  （等轮到我，拿到局面后再 act）")

    if args.watch:
        return _watch_process(proc, game, exe)
    return 0


def _watch_process(proc: subprocess.Popen, game: str, exe: str) -> int:
    print("等待游戏结束…（Ctrl+C 可提前收桌）")
    try:
        while proc.poll() is None:
            time.sleep(1.0)
    except KeyboardInterrupt:
        _terminate(proc.pid)
    sess = load_session() or {}
    _kill_hud(int(sess.get("hud_pid", 0) or 0))
    errors = restore_game(game, exe)
    clear_session()
    if errors:
        print("收桌完成，但有以下残留：", "；".join(errors))
        return 1
    print("游戏已退出，已还原为原版。")
    return 0


def _pythonw() -> str:
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        alt = exe[:-10] + "pythonw.exe"
        if os.path.exists(alt):
            return alt
    return exe


def _launch_hud(game_pid: int) -> int:
    """拉起战况悬浮窗（独立进程），返回它的 PID；失败就静默跳过。

    HUD 快照现在写在 bot_table_dir（工作区），所以传的是工作区而不是游戏目录。
    """
    runner = os.path.join(BASE, "hud_runner.py")
    if not os.path.exists(runner):
        return 0
    try:
        proc = subprocess.Popen(
            [_pythonw(), runner, "--state-dir", BASE, "--pid", str(game_pid)],
            cwd=BASE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return int(proc.pid)
    except Exception:
        return 0


def _kill_hud(hud_pid: int) -> None:
    if hud_pid and pid_alive(hud_pid):
        _terminate(hud_pid)


def _terminate(pid: int) -> None:
    if not pid_alive(pid):
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=20,
        )
    except Exception:
        pass
    for _ in range(10):
        if not pid_alive(pid):
            return
        time.sleep(0.5)
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=20,
        )
    except Exception:
        pass


def restore_game(game: str, exe: str) -> list[str]:
    errors: list[str] = []
    last_err = ""
    for _ in range(4):
        try:
            state = br_patch_tool.inspect_patch_state(exe)
            if state.get("valid") and state.get("any_patched"):
                br_patch_tool.apply_patches(exe, mp_debugging=False, skip_intro=False)
            last_err = ""
            break
        except Exception as exc:
            last_err = str(exc)
            time.sleep(1.0)
    if last_err:
        errors.append(f"exe 还原失败：{last_err}")
    try:
        remove_bot_autoload(game)
    except Exception as exc:
        errors.append(f"override.cfg：{exc}")
    for name in (
        RUNTIME_NAME, AGENT_STATE_NAME, AGENT_ACTION_NAME,
        AGENT_STATE_NAME + ".tmp", AGENT_ACTION_NAME + ".tmp",
        HUD_STATE_NAME, HUD_STATE_NAME + ".tmp",
    ):
        err = remove_quietly(os.path.join(game, name))
        if err:
            errors.append(f"{name}：{err}")
    # 通道/HUD 现在都落在工作区；旁观流水故意保留，供事后复盘。
    for name in (
        AGENT_STATE_NAME, AGENT_ACTION_NAME,
        AGENT_STATE_NAME + ".tmp", AGENT_ACTION_NAME + ".tmp",
        HUD_STATE_NAME, HUD_STATE_NAME + ".tmp",
    ):
        remove_quietly(os.path.join(channel_dir(), name))
    return errors


# ---------------------------------------------------------------- 观察与动作
def _fmt_items(items: list[dict]) -> str:
    if not items:
        return "（空）"
    return "、".join(f"{it.get('name')}<{it.get('key')}>" for it in items)


_SRC_MARK = {"magnifier": "镜", "phone": "电", "inference": "推", "inverted": "翻"}


def _fmt_table(table: list[dict]) -> str:
    """把弹序表排版成 1:实(镜) 2:? 3:空(推) 这样的一行。"""
    if not table:
        return "（还没装填）"
    out = []
    for row in table:
        v = str(row.get("value") or "unknown")
        mark = "实" if v == "live" else ("空" if v == "blank" else "?")
        tag = _SRC_MARK.get(str(row.get("source") or ""), "")
        flip = int(row.get("flipped") or 0)
        extra = (tag or "") + (f"翻{flip}" if flip else "")
        pos = int(row.get("pos") or 0) + 1
        out.append(f"{pos}:{mark}" + (f"({extra})" if extra else ""))
    return " ".join(out)


def parse_step(text: str) -> dict:
    """把 “use handsaw” / “shoot 2” 这样的短句解析成驱动认识的动作字典。"""
    parts = [p for p in str(text).replace("，", " ").replace(",", " ").split() if p]
    if not parts:
        raise ValueError("空步骤")
    verb = parts[0].lower()
    if verb in ("pickup", "pick"):
        return {"action": "pickup"}
    if verb in ("pass", "end", "结束"):
        return {"action": "pass"}
    if verb == "shoot":
        if len(parts) < 2:
            raise ValueError("shoot 需要目标座位，例如 shoot 2")
        return {"action": "shoot", "target": int(parts[1])}
    if verb == "use":
        if len(parts) < 2:
            raise ValueError("use 需要道具名，例如 use handsaw")
        step = {"action": "use", "item": parts[1]}
        if len(parts) > 2:
            try:
                step["target"] = int(parts[2])
            except ValueError as exc:
                raise ValueError(f"目标座位必须是数字：{parts[2]}") from exc
        if len(parts) > 3:
            step["steal_item"] = parts[3]
        return step
    raise ValueError(f"看不懂这一步：{text}")


def print_observation(st: dict) -> None:
    you = st.get("you", {}) or {}
    if st.get("game_over"):
        winner_note = ""
        if st.get("last_winner") is not None and int(st.get("last_winner", -1)) >= 0:
            winner_note = "，最后一场赢家是 s%d" % int(st.get("last_winner"))
        turn_log = st.get("turn_log", []) or []
        if turn_log:
            print("终局事件：")
            for line in turn_log[-8:]:
                print(f"      - {line}")
        print(
            f"对局结束（打到第 {st.get('round', '?')}/{st.get('round_total', '?')} 场{winner_note}）。"
            "用 python bot_agent.py stop 收桌，或者再 play 一局。"
        )
        return
    if not st.get("your_turn", True):
        print("（现在不是我的回合，下面是这张牌桌的最新快照）")
    print(
        f"第 {st.get('round', '?')}/{st.get('round_total', '?')} 场"
        f" · 你的座位 {st.get('label', 'AGENT')} (s{st.get('seat', '?')})"
        f" · 阶段 {st.get('stage', '?')}"
        f" · 观察 seq={st.get('seq', '?')}"
        + (" · 轮到你了" if st.get("your_turn", True) else " · 等对手行动")
    )
    print(
        f"你    HP {you.get('hp', '?')}/{you.get('max_hp', '?')}"
        f" · {'已持枪' if you.get('holding_shotgun') else '未持枪'}"
        + (" · 被干扰" if you.get("jammed") else "")
        + f" · 道具：{_fmt_items(you.get('items', []) or [])}"
    )
    opp_lines = []
    for o in st.get("opponents", []) or []:
        flags = []
        if o.get("jammed"):
            flags.append("被干扰")
        elif o.get("jam_immune"):
            flags.append("干扰免疫")
        if o.get("holding"):
            flags.append("持枪")
        suffix = (" · " + " · ".join(flags)) if flags else ""
        item_list = o.get("item_list") or []
        items_detail = f"（{_fmt_items(item_list)}）" if item_list else ""
        opp_lines.append(
            f"      s{o.get('seat')} {o.get('label')} HP {o.get('hp')}/{o.get('max_hp')}"
            f" · 道具×{o.get('items')}{items_detail}{suffix}"
        )
    print("对手  " + ("\n".join(opp_lines).lstrip() if opp_lines else "（无）"))
    pub = st.get("public_shells", {}) or {}
    mag = st.get("magazine", {}) or {}
    loaded = mag.get("loaded", {}) or {}
    remain = mag.get("remaining", {}) or {}
    known = st.get("known", []) or []
    known_text = " ".join(
        f"[{k.get('offset')}]={'实' if k.get('shell') == 'live' else '空'}" for k in known
    )
    if loaded and (int(loaded.get("live") or 0) + int(loaded.get("blank") or 0)) > 0:
        print(
            f"弹夹  本轮装填 {loaded.get('live', '?')}实{loaded.get('blank', '?')}空"
            f" · 还剩 {st.get('shells_left', '?')} 发（{remain.get('live', '?')}实{remain.get('blank', '?')}空）"
            + (f" · 已知 {known_text}" if known_text else "")
            + f" · P(下一发实弹)={st.get('p_live_next', '?')}"
            + (" · 枪管已锯" if st.get("sawed_off") else "")
        )
    else:
        print(
            f"弹夹  剩 {st.get('shells_left', '?')} 发 · 公开 {pub.get('live', '?')}实/{pub.get('blank', '?')}空"
            + (f" · 已知 {known_text}" if known_text else "")
            + f" · P(下一发实弹)={st.get('p_live_next', '?')}"
        )
    table = st.get("shell_table", []) or []
    if table:
        print(f"弹序  {_fmt_table(table)}")
    nxt = str(st.get("next_shell", "unknown"))
    orig = str(st.get("next_shell_original", nxt))
    nxt_src = str(st.get("next_shell_src", "") or "")
    nxt_cn = {"live": "实弹", "blank": "空包"}.get(nxt, "未知")
    flip_note = f"（原始 {orig}，被逆变器翻过）" if (nxt != orig and orig != "unknown") else ""
    if nxt == "unknown":
        print("下一发：未知")
    elif nxt_src in ("magnifier", "phone"):
        who = "放大镜看到" if nxt_src == "magnifier" else "电话预告"
        print(f"下一发确认：{nxt_cn}（{who}）{flip_note}")
    else:
        # inference：按剩余配比推出来的，belief 与真实弹夹漂移时会失准，不能当事实下注
        print(f"下一发推断：{nxt_cn}（按配比推算，未证实）{flip_note}")
    last = st.get("last_result") or {}
    if last:
        print(f"你上一手：{last.get('action')} → {last.get('shell_cn', '?')}")
    winner = st.get("last_winner")
    if winner is not None and int(winner) >= 0:
        print(f"上一场赢家：s{int(winner)}" + ("（你）" if st.get("you_won") else ""))

    turn_log = st.get("turn_log", []) or []
    print("这一手之间：" if turn_log else "这一手之间：（没有新事件）")
    for line in turn_log[-14:]:
        print(f"      - {line}")
    feed = st.get("feed", []) or []
    if feed:
        print("最近：")
        for line in feed[-3:]:
            print(f"      {line}")

    acts = []
    for a in st.get("legal_actions", []) or []:
        if a.get("action") == "use":
            tlist = a.get("targets")
            if isinstance(tlist, list) and tlist:
                seats_s = "/".join(str(t.get("seat")) for t in tlist if isinstance(t, dict) and t.get("seat") is not None)
                acts.append(f"use {a.get('item')} <{seats_s}>")
            elif a.get("target") is not None:
                acts.append(f"use {a.get('item')} {a.get('target')}")
            else:
                note = f"({a.get('note')})" if a.get("note") else ""
                acts.append(f"use {a.get('item')}{note}")
        elif a.get("action") == "shoot":
            acts.append(f"shoot {a.get('target')}")
        else:
            acts.append(str(a.get("action")))
    print("可做：" + " | ".join(acts))
    if st.get("your_turn", True):
        print('也可以一次给一串：act plan "use handsaw" "pickup" "shoot 2"')
    print(f"（外部动作请回传 seq={st.get('seq')}；超时 {st.get('timeout_ms')}ms 后内置策略接手）")


def cmd_wait(args: argparse.Namespace) -> int:
    game = resolve_game(args.game)
    state = agent_state_path(game)
    start_seq = 0
    if args.new:
        cur = read_json(state) or {}
        start_seq = int(cur.get("seq", 0))
    deadline = time.time() + float(args.timeout)
    last_stage = ""
    while time.time() < deadline:
        st = read_json(state)
        if st:
            if bool(st.get("game_over")):
                if args.json:
                    print(json.dumps(st, ensure_ascii=False, indent=2))
                else:
                    print_observation(st)
                return 0
            seq = int(st.get("seq", 0))
            ready = int(st.get("ready_in_ms", 0) or 0)
            stage = str(st.get("stage") or "对枪中")
            last_stage = stage
            my_turn = bool(st.get("your_turn", True)) or args.any
            # --any 也要放宽阶段过滤：装填 / 分发道具时同样能看快照，
            # 否则文档说的「对手回合也能打印」在这两个阶段会失效。
            stage_ok = stage == "对枪中" or args.any
            if my_turn and stage_ok and (ready <= 0 or args.now) and seq > start_seq:
                if args.json:
                    print(json.dumps(st, ensure_ascii=False, indent=2))
                else:
                    print_observation(st)
                return 0
        time.sleep(0.25)
    hint = f"当前阶段：{last_stage}" if last_stage else "还没读到观察文件"
    print(f"等待超时（{hint}）。还没轮到我，或游戏还在播上一步动作。稍后再 wait 一次即可。")
    return 4


def cmd_act(args: argparse.Namespace) -> int:
    game = resolve_game(args.game)
    state = agent_state_path(game)
    st = read_json(state)
    if not st:
        print("还没有观察文件：先 python bot_agent.py wait 等轮到我。")
        return 4

    payload: dict = {
        "seq": int(st.get("seq", 0)),
        "status": "pending",
        "action": args.action,
        "source": "cli",
        "ts": int(time.time() * 1000),
    }
    targets = list(args.targets or [])
    if args.action == "plan":
        steps = []
        for raw in targets:
            try:
                steps.append(parse_step(raw))
            except Exception as exc:
                print(f"解析计划失败：{exc}")
                return 2
        if not steps:
            print('plan 至少要一步，例如：act plan "use handsaw" "pickup" "shoot 2"')
            return 2
        payload["steps"] = steps
    elif args.action == "use":
        if not targets:
            print("use 需要道具名，例如：act use magnifier")
            return 2
        payload["item"] = targets[0]
        if len(targets) > 1:
            try:
                payload["target"] = int(targets[1])
            except ValueError:
                print(f"目标座位必须是数字（如 1 / 2），收到：{targets[1]}")
                return 2
        if len(targets) > 2:
            payload["steal_item"] = targets[2]
    elif args.action == "shoot":
        if not targets:
            print("shoot 需要目标座位，例如：act shoot 2（打自己用 shoot 0）")
            return 2
        try:
            payload["target"] = int(targets[0])
        except ValueError:
            print(f"shoot 目标座位必须是数字（如 0 / 2），收到：{targets[0]}")
            return 2
    elif targets:
        print(f"{args.action} 不接受额外参数")
        return 2

    write_json(agent_action_path(game), payload)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))

    deadline = time.time() + float(args.wait)
    action_file = agent_action_path(game)
    while time.time() < deadline:
        d = read_json(action_file)
        if d and int(d.get("seq", 0)) == payload["seq"]:
            status = str(d.get("status", "pending"))
            if status != "pending":
                result = d.get("result", {}) or {}
                ok = bool(result.get("ok", False))
                if status == "stale":
                    print("这一手已经过期（局面变了），请重新 wait 后再下指令。")
                    return 3
                if ok:
                    if args.action == "plan":
                        print("计划已受理：" + " → ".join(targets))
                    else:
                        print(f"已执行：{payload['action']} " + (" ".join(targets)).strip())
                    note = result.get("note")
                    if note:
                        print(f"说明：{note}")
                    # 开枪 / 喝啤酒这类动作，等动画播完再读一次实际结果
                    wait_result = args.action == "shoot" or (
                        args.action == "use" and targets and targets[0].lower() in ("beer", "eject")
                    )
                    if wait_result:
                        res_deadline = time.time() + 4.5
                        matched_st = None
                        while time.time() < res_deadline:
                            st2 = read_json(state)
                            if st2:
                                res = st2.get("last_result") or {}
                                if res and int(res.get("action_seq", -1)) == payload["seq"]:
                                    matched_st = st2
                                    break
                                if bool(st2.get("game_over")):
                                    matched_st = st2
                                    break
                            time.sleep(0.2)
                        if matched_st:
                            res = matched_st.get("last_result") or {}
                            if res and int(res.get("action_seq", -1)) == payload["seq"]:
                                print(
                                    f"结果：打出{res.get('shell_cn', '?')}"
                                    f"（弹夹剩 {matched_st.get('shells_left')} 发）"
                                )
                            if bool(matched_st.get("game_over")):
                                print("对局已结束，记得 stop 收桌。")
                    return 0
                print(f"没执行成：{result.get('error', '未知原因')}")
                return 2
        time.sleep(0.12)
    print(
        "动作已排队：游戏还在播上一步的动画（或暂时轮不到我），等它空下来会自动执行。"
        "稍后 `wait` 一下就能看到结果。"
    )
    return 4


def cmd_status(args: argparse.Namespace) -> int:
    sess = load_session()
    game = resolve_game(args.game)
    running = bool(sess and pid_alive(int(sess.get("pid", 0))))
    payload = {
        "running": running,
        "game": game,
        "session": sess or {},
        "observation": read_json(agent_state_path(game)),
        "last_action": read_json(agent_action_path(game)),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if running:
        print(f"会话：运行中（PID {sess.get('pid')}，模式 {sess.get('mode')}）")
    elif sess:
        print(f"会话：上次残留（PID {sess.get('pid')} 已退出），play 会覆盖")
    else:
        print("会话：没有在跑的对局")
    print(f"游戏：{game}")
    if sess:
        print(f"配置：{sess.get('total')} 人局，AGENT 坐 s{sess.get('seat')}，单步超时 {int(sess.get('timeout_ms', 0)) // 1000}s")
    obs = payload["observation"]
    if obs:
        if obs.get("game_over"):
            print(f"对局：已结束（第 {obs.get('round')}/{obs.get('round_total')} 场）")
        print(
            f"观察：seq={obs.get('seq')} · 第 {obs.get('round')}/{obs.get('round_total')} 场 · "
            f"阶段 {obs.get('stage')} · "
            f"HP {obs.get('you', {}).get('hp')} · "
            f"{'持枪' if obs.get('you', {}).get('holding_shotgun') else '未持枪'} · "
            f"轮到={'我' if obs.get('your_turn') else '对手'} · "
            f"可行动={'是' if int(obs.get('ready_in_ms', 0) or 0) <= 0 else '否'} · "
            f"事件 {len(obs.get('turn_log', []) or [])} 条"
        )
        table = obs.get("shell_table", []) or []
        if table:
            print(f"弹序：{_fmt_table(table)}")
        if obs.get("you_died"):
            print("状态：你已倒下，等这一场结算后复活")
    else:
        print("观察：还没有（游戏可能还在启动 / 分发道具）")
    last = payload["last_action"]
    if last:
        print(f"上一动作：{last.get('action')} → {last.get('status')}")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    sess = load_session()
    game = resolve_game(args.game)
    exe = os.path.join(game, EXE_NAME)
    pid = int((sess or {}).get("pid", 0) or 0)
    if pid and pid_alive(pid):
        print(f"结束游戏进程 {pid}…")
        _terminate(pid)
    _kill_hud(int((sess or {}).get("hud_pid", 0) or 0))
    errors = restore_game(game, exe)
    clear_session()
    if errors:
        print("已收桌，但有以下残留：", "；".join(errors))
        return 1
    print("已收桌：游戏退出、exe 与 override.cfg 都还原为原版。")
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    """导出一份可以直接改的规则 JSON，配合 play --rules 用。"""
    store = PresetStore()
    if args.preset:
        if args.preset not in store.all_names():
            print(f"没有这个预设：{args.preset}（可选：{'、'.join(store.all_names())}）")
            return 2
        cfg = store.get_preset(args.preset)
    else:
        cfg = store.working_config
    out = normalize_customization(cfg)
    out["skipping_intro"] = True
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.out:
        path = os.path.abspath(os.path.expanduser(args.out))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"规则已写到 {path}")
        print(f"改完用：python bot_agent.py play --rules \"{path}\"")
        return 0
    print(text)
    print("\n把上面这段存成 rules.json，改好后：python bot_agent.py play --rules rules.json")
    return 0


# ---------------------------------------------------------------- 入口
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bot_agent.py",
        description="BotTable 的 agent 入口：开桌、观察、出牌、收桌。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python bot_agent.py play --total 4\n"
            "  python bot_agent.py wait\n"
            "  python bot_agent.py act pickup\n"
            "  python bot_agent.py act shoot 2\n"
            '  python bot_agent.py act plan "use handsaw" "pickup" "shoot 2"\n'
            "  python bot_agent.py stop\n"
            "  python bot_agent.py play --auto --watch   # 内置四鬼替你打完\n"
        ),
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    play = sub.add_parser("play", help="开桌并启动游戏")
    play.add_argument("--game", help="游戏目录（含 Buckshot Roulette.exe）")
    play.add_argument("--total", type=int, default=4, choices=[2, 3, 4], help="上桌人数，默认 4")
    play.add_argument("--seat", type=int, default=0, help="AGENT 坐哪个座位，默认 0（主视角）")
    play.add_argument("--personas", help="其它座位的鬼，按逗号分隔，如 Blinky,Pinky,Inky")
    play.add_argument("--preset", help="规则预设名（默认沿用 presets.json 里正在用的规则）")
    play.add_argument("--rules", help="自定义规则：JSON 文件路径，或直接一段 JSON 文本（优先于 --preset）")
    play.add_argument("--timeout", type=float, default=45.0, help="AGENT 单步超时秒数，默认 45；超时回退内置策略")
    play.add_argument("--pace", default="human", choices=sorted(PACE_PROFILES), help="动作节奏档位，默认 human")
    play.add_argument("--pacing", help="逐项覆盖节奏，如 action=4000,8000;grab=2600,4200")
    play.add_argument("--auto", action="store_true", help="不开外部接管，让内置 bot 坐主视角代打")
    play.add_argument("--no-hud", action="store_true", help="不显示右上角战况面板")
    play.add_argument("--agent-persona", default="Pinky", choices=DEFAULT_PERSONAS, help="--auto 时代打的性格，默认 Pinky")
    play.add_argument("--watch", action="store_true", help="前台等到游戏结束并自动还原")
    play.set_defaults(func=cmd_play)

    wait = sub.add_parser("wait", help="等我行动，打印当前局面")
    wait.add_argument("--game", help="游戏目录")
    wait.add_argument("--timeout", type=float, default=180.0, help="最多等多少秒，默认 180")
    wait.add_argument("--new", action="store_true", help="忽略已有观察，等下一手")
    wait.add_argument("--any", action="store_true", help="即使还没轮到我，也打印最新牌桌快照")
    wait.add_argument("--now", action="store_true", help="即使游戏还在播动画也立刻返回")
    wait.add_argument("--json", action="store_true", help="输出原始 JSON")
    wait.set_defaults(func=cmd_wait)

    act = sub.add_parser("act", help="提交一个动作，或一串动作组合")
    act.add_argument("action", choices=["pickup", "shoot", "use", "pass", "plan"])
    act.add_argument("targets", nargs="*", help='shoot 的目标座位；use 的道具名；plan 的步骤，如 "use handsaw" "shoot 2"')
    act.add_argument("--game", help="游戏目录")
    act.add_argument("--wait", type=float, default=20.0, help="等待游戏确认的秒数，默认 20")
    act.add_argument("--json", action="store_true", help="同时打印提交的 JSON")
    act.set_defaults(func=cmd_act)

    status = sub.add_parser("status", help="查看会话与当前观察")
    status.add_argument("--game", help="游戏目录")
    status.add_argument("--json", action="store_true", help="输出原始 JSON")
    status.set_defaults(func=cmd_status)

    stop = sub.add_parser("stop", help="结束游戏并还原为原版")
    stop.add_argument("--game", help="游戏目录")
    stop.set_defaults(func=cmd_stop)

    rules = sub.add_parser("rules", help="导出规则 JSON 模板，改完配合 play --rules 用")
    rules.add_argument("--preset", help="基于某个预设生成模板（默认用当前规则）")
    rules.add_argument("--out", help="写入文件而不是打印")
    rules.set_defaults(func=cmd_rules)
    return p


def main(argv: list[str] | None = None) -> int:
    _utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except KeyboardInterrupt:
        print("已中断")
        return 130
    except Exception as exc:  # 让 agent 看到完整原因，而不是一屏 traceback
        print(f"出错了：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
