"""恶魔轮盘 · Bot 牌桌启动器（双击运行）。

将整个 BotTable 文件夹放在任意位置均可运行：
  - 自动定位 Steam / 常见目录中的 Buckshot Roulette.exe
  - 支持 2 / 3 / 4 人真实牌桌，支持「亲自参战」与「纯观战」模式
  - 退出游戏后自动还原 exe 补丁并清理注入，不影响原版游戏
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import br_patch_tool  # noqa: E402
from hud_overlay import HUD_STATE_NAME, SpectatorHudOverlay  # noqa: E402
from preset_editor import PresetEditorDialog  # noqa: E402
from presets_manager import (  # noqa: E402
    PresetStore,
    is_default_rule,
    normalize_customization,
    summarize_customization,
)

MODS = os.path.join(BASE, "mods")
ARENA = os.path.join(MODS, "bot_arena.gd")
DRIVER = os.path.join(MODS, "bot_driver.gd")
PATCHER = os.path.join(BASE, "br_patch_tool.py")
RUNTIME_NAME = "BotTableRuntime.json"
EXE_NAME = "Buckshot Roulette.exe"

# 4 个座位的 3D 牌桌方位（以 0 号位为主视角）
SEAT_LABELS = [
    "0 号位 · 南（主视角）",
    "1 号位 · 西（左侧）",
    "2 号位 · 北（正对面）",
    "3 号位 · 东（右侧）",
]

# 不同总人数对应的自然对称入座方案
ACTIVE_SEATS_BY_TOTAL = {
    2: [0, 2],           # 正面对决
    3: [0, 1, 3],        # 左右对称三人桌
    4: [0, 1, 2, 3],     # 满桌四人
}

PERSONAS = [
    ("Blinky", "Blinky · 红鬼（激进收割，专打残血）"),
    ("Pinky", "Pinky · 粉鬼（谨慎伏击，囤道具挑威胁）"),
    ("Inky", "Inky · 青鬼（情报算计，重侦察打强敌）"),
    ("Clyde", "Clyde · 橙鬼（混沌醉步，高风险易犯浑）"),
]
PERSONA_LABELS = [label for _, label in PERSONAS]
LABEL_TO_PERSONA = {label: key for key, label in PERSONAS}
DEFAULT_SEAT_PERSONA = [0, 0, 1, 2]  # 0:Blinky, 1:Blinky, 2:Pinky, 3:Inky

# 深色工业风调色板
C_BG = "#141518"
C_CARD = "#1c1e24"
C_BORDER = "#2b2e37"
C_SURFACE = "#252832"
C_SURFACE_HOVER = "#313544"
C_SURFACE_DIM = "#181a20"
C_FG = "#f1f3f5"
C_FG_MUTED = "#9aa0ab"
C_FG_DIM = "#666c78"
C_ACCENT = "#c93b3b"
C_ACCENT_HOVER = "#df4b4b"
C_ACCENT_ACTIVE = "#a62c2c"
C_ACCENT_DIM = "#52282a"

BADGE_STYLES = {
    "clean": ("#173123", "#6ee7a8", "#27583d"),
    "running": ("#17293d", "#7dd3fc", "#284c72"),
    "patched": ("#362616", "#fbbf24", "#6b4721"),
    "error": ("#3a1c20", "#fca5a5", "#703039"),
}


# ---------------------------------------------------------------- DPI 与工具
def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _shorten_path(path: str, max_len: int = 54) -> str:
    if len(path) <= max_len:
        return path
    head = max_len // 2 - 2
    tail = max_len - head - 3
    return f"{path[:head]}...{path[-tail:]}"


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
    # 1) BotTable 就在游戏目录内
    parent = os.path.dirname(BASE)
    if os.path.exists(os.path.join(parent, EXE_NAME)):
        return parent
    # 2) Steam 库
    for lib in _steam_libraries():
        cand = os.path.join(lib, "steamapps", "common", "Buckshot Roulette", "Buckshot Roulette_windows")
        if os.path.exists(os.path.join(cand, EXE_NAME)):
            return cand
    # 3) 常见盘符路径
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


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _win_arg_quote(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def run_elevated_patcher(patch_args: list[str]) -> tuple[bool, str]:
    """通过 PowerShell -EncodedCommand 安全提权运行 br_patch_tool.py 并返回真实退出码。"""
    py_exe = sys.executable
    # pythonw 提权时也可正常执行脚本，优先同目录 python.exe 避免静默异常
    if py_exe.lower().endswith("pythonw.exe"):
        alt = py_exe[:-11] + "python.exe"
        if os.path.exists(alt):
            py_exe = alt
    arg_str = " ".join(_win_arg_quote(a) for a in ["-X", "utf8", PATCHER, *patch_args])
    script = (
        f"$p = Start-Process -FilePath {_ps_quote(py_exe)} "
        f"-ArgumentList {_ps_quote(arg_str)} "
        "-WindowStyle Hidden -Verb RunAs -Wait -PassThru; "
        "if ($null -eq $p) { exit 1 } else { exit $p.ExitCode }"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        msg = ((out.stdout or "") + "\n" + (out.stderr or "")).strip()
        return out.returncode == 0, msg
    except Exception as exc:
        return False, str(exc)


def has_bot_autoload(game_dir: str) -> bool:
    path = os.path.join(game_dir, "override.cfg")
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return any(line.strip().startswith("BotArena=") for line in fh)
    except Exception:
        return False


def merge_override_cfg(game_dir: str) -> None:
    """将 BotArena autoload 合并进 override.cfg，保留其它 mod 配置。"""
    path = os.path.join(game_dir, "override.cfg")
    entry = 'BotArena="%s"' % ARENA.replace("\\", "/")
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
    """仅移除 BotArena 一行；若文件已无其它有效条目则删除 override.cfg。"""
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


# ---------------------------------------------------------------- 简易 Tooltip
class ToolTip:
    def __init__(self, widget: tk.Widget, text_fn) -> None:
        self.widget = widget
        self.text_fn = text_fn
        self.win: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show)
        widget.bind("<Leave>", self._hide)

    def _show(self, _event=None) -> None:
        text = self.text_fn()
        if not text:
            return
        self._hide()
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.win = tk.Toplevel(self.widget)
        self.win.wm_overrideredirect(True)
        self.win.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(
            self.win,
            text=text,
            bg="#0e0f12",
            fg=C_FG,
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            relief="solid",
            bd=1,
        )
        lbl.pack()

    def _hide(self, _event=None) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None


# ---------------------------------------------------------------- 主窗口
class Launcher(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("恶魔轮盘 · Bot 牌桌")
        self.configure(bg=C_BG)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.game: str | None = find_game_dir()
        self.exe: str = os.path.join(self.game, EXE_NAME) if self.game else ""
        self.proc: subprocess.Popen | None = None
        self.hud_overlay: SpectatorHudOverlay | None = None
        self._restoring_retries = 0
        self.preset_store = PresetStore()

        self.mode_var = tk.StringVar(value="play")      # "play" | "spectate"
        self.total_var = tk.IntVar(value=4)             # 2 | 3 | 4
        self.skip_intro_var = tk.BooleanVar(
            value=bool(self.preset_store.working_config.get("skipping_intro", True))
        )
        self.preset_var = tk.StringVar(value=self.preset_store.selected_name)
        self.slot_vars: list[tk.StringVar] = [
            tk.StringVar(value=PERSONA_LABELS[DEFAULT_SEAT_PERSONA[i]]) for i in range(4)
        ]

        self._setup_style()
        self._build_ui()
        self._refresh_seat_rows()
        self._refresh_preset_ui()
        self._refresh_status()
        self._fit_and_center()

    # ---- 深色主题样式 ----
    def _setup_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")

        # 让 Combobox 弹出列表同样使用深色主题
        self.option_add("*TCombobox*Listbox.background", C_SURFACE)
        self.option_add("*TCombobox*Listbox.foreground", C_FG)
        self.option_add("*TCombobox*Listbox.selectBackground", C_ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.option_add("*TCombobox*Listbox.font", ("Microsoft YaHei UI", 9))

        style.configure("TLabel", background=C_CARD, foreground=C_FG, font=("Microsoft YaHei UI", 9))
        style.configure("Bg.TLabel", background=C_BG, foreground=C_FG, font=("Microsoft YaHei UI", 9))
        style.configure("Title.TLabel", background=C_BG, foreground=C_FG, font=("Microsoft YaHei UI", 14, "bold"))
        style.configure("Sub.TLabel", background=C_BG, foreground=C_FG_MUTED, font=("Microsoft YaHei UI", 9))
        style.configure("Section.TLabel", background=C_CARD, foreground=C_FG_MUTED, font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Muted.TLabel", background=C_CARD, foreground=C_FG_MUTED, font=("Microsoft YaHei UI", 9))
        style.configure("Dim.TLabel", background=C_CARD, foreground=C_FG_DIM, font=("Microsoft YaHei UI", 9))
        style.configure("Foot.TLabel", background=C_BG, foreground=C_FG_DIM, font=("Microsoft YaHei UI", 8))

        style.configure(
            "TCheckbutton",
            background=C_CARD,
            foreground=C_FG,
            font=("Microsoft YaHei UI", 9),
            indicatorcolor=C_SURFACE,
            indicatorrelief="flat",
            padding=(2, 2),
        )
        style.map(
            "TCheckbutton",
            background=[("active", C_CARD), ("disabled", C_CARD)],
            foreground=[("disabled", C_FG_DIM)],
            indicatorcolor=[("selected", C_ACCENT), ("active", C_SURFACE_HOVER)],
        )

        style.configure(
            "TRadiobutton",
            background=C_CARD,
            foreground=C_FG,
            font=("Microsoft YaHei UI", 9),
            indicatorcolor=C_SURFACE,
            padding=(4, 2),
        )
        style.map(
            "TRadiobutton",
            background=[("active", C_CARD), ("disabled", C_CARD)],
            foreground=[("disabled", C_FG_DIM)],
            indicatorcolor=[("selected", C_ACCENT), ("active", C_SURFACE_HOVER)],
        )

        style.configure(
            "TCombobox",
            fieldbackground=C_SURFACE,
            background=C_SURFACE,
            foreground=C_FG,
            arrowcolor=C_FG_MUTED,
            bordercolor=C_BORDER,
            lightcolor=C_BORDER,
            darkcolor=C_BORDER,
            selectbackground=C_SURFACE,
            selectforeground=C_FG,
            padding=(8, 4),
            font=("Microsoft YaHei UI", 9),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", C_SURFACE), ("disabled", C_SURFACE_DIM)],
            foreground=[("readonly", C_FG), ("disabled", C_FG_DIM)],
            background=[("active", C_SURFACE_HOVER), ("readonly", C_SURFACE)],
            bordercolor=[("focus", C_ACCENT), ("hover", "#454a59")],
            arrowcolor=[("disabled", C_FG_DIM)],
        )

        style.configure(
            "Primary.TButton",
            background=C_ACCENT,
            foreground="#ffffff",
            bordercolor=C_ACCENT,
            lightcolor=C_ACCENT,
            darkcolor=C_ACCENT,
            focuscolor=C_ACCENT_HOVER,
            font=("Microsoft YaHei UI", 10, "bold"),
            padding=(16, 8),
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", C_ACCENT_DIM), ("pressed", C_ACCENT_ACTIVE), ("active", C_ACCENT_HOVER)],
            foreground=[("disabled", "#b08a8c")],
            bordercolor=[("disabled", C_ACCENT_DIM), ("active", C_ACCENT_HOVER)],
        )

        style.configure(
            "Secondary.TButton",
            background=C_SURFACE,
            foreground=C_FG,
            bordercolor=C_BORDER,
            lightcolor=C_SURFACE,
            darkcolor=C_SURFACE,
            focuscolor=C_SURFACE_HOVER,
            font=("Microsoft YaHei UI", 9),
            padding=(12, 6),
        )
        style.map(
            "Secondary.TButton",
            background=[("disabled", C_SURFACE_DIM), ("pressed", "#1f222a"), ("active", C_SURFACE_HOVER)],
            foreground=[("disabled", C_FG_DIM)],
            bordercolor=[("active", "#454a59")],
        )

    def _make_card(self, parent: tk.Widget, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1)
        outer.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(outer, bg=C_CARD)
        inner.pack(fill="x", padx=14, pady=10)
        ttk.Label(inner, text=title, style="Section.TLabel").pack(anchor="w", pady=(0, 6))
        return inner

    # ---- 构建布局 ----
    def _build_ui(self) -> None:
        container = tk.Frame(self, bg=C_BG)
        container.pack(fill="both", expand=True, padx=16, pady=14)

        # 顶栏：标题 + 右上角状态徽章
        header = tk.Frame(container, bg=C_BG)
        header.pack(fill="x", pady=(0, 10))
        title_col = tk.Frame(header, bg=C_BG)
        title_col.pack(side="left", fill="x", expand=True)
        ttk.Label(title_col, text="BUCKSHOT ROULETTE · BOT 牌桌", style="Title.TLabel").pack(anchor="w")
        ttk.Label(title_col, text="本地离线 2–4 人多人桌 · 独立性格与全道具 AI", style="Sub.TLabel").pack(anchor="w", pady=(2, 0))

        self.badge_frame = tk.Frame(header, bg="#173123", highlightbackground="#27583d", highlightthickness=1)
        self.badge_frame.pack(side="right", anchor="ne", pady=(2, 0))
        self.badge_label = tk.Label(
            self.badge_frame,
            text="● 检测中",
            bg="#173123",
            fg="#6ee7a8",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        self.badge_label.pack()

        # 卡片 1：游戏目录
        c1 = self._make_card(container, "游戏目录")
        path_row = tk.Frame(c1, bg=C_CARD)
        path_row.pack(fill="x")
        self.path_label = tk.Label(
            path_row,
            text="未定位游戏目录",
            bg=C_SURFACE_DIM,
            fg=C_FG_MUTED,
            font=("Consolas", 9),
            anchor="w",
            padx=10,
            pady=6,
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        self.path_label.pack(side="left", fill="x", expand=True)
        ToolTip(self.path_label, lambda: self.game or "点击右侧按钮手动选择包含 Buckshot Roulette.exe 的目录")
        self.btn_pick = ttk.Button(path_row, text="更改目录", style="Secondary.TButton", command=self.pick_dir, width=10)
        self.btn_pick.pack(side="right", padx=(10, 0))

        # 卡片 2：牌桌与座位配置
        c2 = self._make_card(container, "牌桌与座位配置")
        cfg_grid = tk.Frame(c2, bg=C_CARD)
        cfg_grid.pack(fill="x")
        cfg_grid.columnconfigure(0, minsize=92)
        cfg_grid.columnconfigure(1, weight=1)

        # 模式行
        ttk.Label(cfg_grid, text="游玩模式", style="Muted.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        mode_row = tk.Frame(cfg_grid, bg=C_CARD)
        mode_row.grid(row=0, column=1, sticky="w", pady=(0, 8))
        self.rb_play = ttk.Radiobutton(
            mode_row,
            text="亲自参战（我坐 0 号位）",
            variable=self.mode_var,
            value="play",
            command=self._refresh_seat_rows,
        )
        self.rb_play.pack(side="left", padx=(0, 16))
        self.rb_spec = ttk.Radiobutton(
            mode_row,
            text="纯观战（全 Bot 混战）",
            variable=self.mode_var,
            value="spectate",
            command=self._refresh_seat_rows,
        )
        self.rb_spec.pack(side="left")

        # 总人数行
        ttk.Label(cfg_grid, text="上桌人数", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(0, 8))
        total_row = tk.Frame(cfg_grid, bg=C_CARD)
        total_row.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        self.total_rbs: list[ttk.Radiobutton] = []
        for num in (2, 3, 4):
            rb = ttk.Radiobutton(
                total_row,
                text=f"{num} 人桌",
                variable=self.total_var,
                value=num,
                command=self._refresh_seat_rows,
            )
            rb.pack(side="left", padx=(0, 12))
            self.total_rbs.append(rb)
        self.summary_label = ttk.Label(total_row, text="", style="Dim.TLabel")
        self.summary_label.pack(side="right")

        # 分隔线
        tk.Frame(c2, bg=C_BORDER, height=1).pack(fill="x", pady=(2, 10))

        # 座位两列对齐网格
        seat_grid = tk.Frame(c2, bg=C_CARD)
        seat_grid.pack(fill="x")
        seat_grid.columnconfigure(0, minsize=168)
        seat_grid.columnconfigure(1, weight=1)

        self.seat_combos: list[ttk.Combobox] = []
        self.seat_static: list[tk.Label] = []
        for i in range(4):
            ttk.Label(seat_grid, text=SEAT_LABELS[i], style="TLabel").grid(
                row=i, column=0, sticky="w", pady=3, padx=(0, 10)
            )
            cell = tk.Frame(seat_grid, bg=C_CARD, height=32)
            cell.pack_propagate(False)
            cell.grid(row=i, column=1, sticky="ew", pady=3)
            combo = ttk.Combobox(
                cell,
                textvariable=self.slot_vars[i],
                values=PERSONA_LABELS,
                state="readonly",
                width=38,
            )
            static_lbl = tk.Label(
                cell,
                text="",
                bg=C_SURFACE_DIM,
                fg=C_FG_DIM,
                font=("Microsoft YaHei UI", 9),
                anchor="w",
                padx=10,
                highlightbackground=C_BORDER,
                highlightthickness=1,
            )
            self.seat_combos.append(combo)
            self.seat_static.append(static_lbl)

        # 分隔线 + 对局规则预设行
        tk.Frame(c2, bg=C_BORDER, height=1).pack(fill="x", pady=(8, 8))
        rule_grid = tk.Frame(c2, bg=C_CARD)
        rule_grid.pack(fill="x")
        rule_grid.columnconfigure(0, minsize=92)
        rule_grid.columnconfigure(1, weight=1)

        ttk.Label(rule_grid, text="对局规则", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        rule_ctrl = tk.Frame(rule_grid, bg=C_CARD)
        rule_ctrl.grid(row=0, column=1, sticky="ew")
        self.preset_combo = ttk.Combobox(
            rule_ctrl,
            textvariable=self.preset_var,
            values=self.preset_store.all_names(),
            state="readonly",
            width=26,
        )
        self.preset_combo.pack(side="left", fill="x", expand=True)
        self.preset_combo.bind("<<ComboboxSelected>>", self._on_preset_selected)
        self.btn_edit_rule = ttk.Button(
            rule_ctrl,
            text="⚙ 编辑规则…",
            style="Secondary.TButton",
            command=self.open_preset_editor,
            width=12,
        )
        self.btn_edit_rule.pack(side="right", padx=(8, 0))

        self.rule_summary_label = tk.Label(
            rule_grid,
            text="",
            bg=C_CARD,
            fg=C_FG_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        )
        self.rule_summary_label.grid(row=1, column=1, sticky="ew", pady=(4, 0))

        # 卡片 3：启动与维护
        c3 = self._make_card(container, "启动与维护")
        opt_row = tk.Frame(c3, bg=C_CARD)
        opt_row.pack(fill="x", pady=(0, 10))
        self.chk_skip = ttk.Checkbutton(
            opt_row,
            text="跳过开场动画（省去约 17 秒入场演出）",
            variable=self.skip_intro_var,
        )
        self.chk_skip.pack(side="left")

        btn_row = tk.Frame(c3, bg=C_CARD)
        btn_row.pack(fill="x")
        self.btn_start = ttk.Button(
            btn_row,
            text="▶  开桌并启动游戏",
            style="Primary.TButton",
            command=self.start,
        )
        self.btn_start.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.btn_restore = ttk.Button(
            btn_row,
            text="↺  还原为原版",
            style="Secondary.TButton",
            command=self.restore,
            width=15,
        )
        self.btn_restore.pack(side="right")

        # 实时状态条
        self.status_bar = tk.Label(
            c3,
            text="",
            bg=C_SURFACE_DIM,
            fg=C_FG,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            padx=10,
            pady=7,
            wraplength=540,
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        self.status_bar.pack(fill="x", pady=(10, 0))

        # 底部精简提示
        ttk.Label(
            container,
            text="关闭游戏后会自动还原原版并清理注入，游戏运行期间请保持本启动器开启。",
            style="Foot.TLabel",
        ).pack(anchor="center", pady=(2, 0))

    def _fit_and_center(self) -> None:
        self.update_idletasks()
        w = max(610, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    # ---- 状态刷新与联动 ----
    def _set_badge(self, kind: str, text: str) -> None:
        bg, fg, border = BADGE_STYLES[kind]
        self.badge_frame.configure(bg=bg, highlightbackground=border)
        self.badge_label.configure(bg=bg, fg=fg, text=f"● {text}")

    def _set_status(self, text: str, tone: str = "normal") -> None:
        fg_map = {
            "normal": C_FG,
            "ok": "#6ee7a8",
            "warn": "#fbbf24",
            "error": "#fca5a5",
            "info": "#7dd3fc",
        }
        self.status_bar.configure(text=text, fg=fg_map.get(tone, C_FG))

    def _set_controls_locked(self, locked: bool) -> None:
        state = "disabled" if locked else "normal"
        self.btn_pick.configure(state=state)
        self.btn_start.configure(state=state)
        self.btn_restore.configure(state=state)
        self.btn_edit_rule.configure(state=state)
        self.preset_combo.configure(state="disabled" if locked else "readonly")
        self.rb_play.configure(state=state)
        self.rb_spec.configure(state=state)
        self.chk_skip.configure(state=state)
        for rb in self.total_rbs:
            rb.configure(state=state)
        for combo in self.seat_combos:
            combo.configure(state="disabled" if locked else "readonly")

    def _refresh_preset_ui(self) -> None:
        names = self.preset_store.all_names()
        self.preset_combo.configure(values=names)
        if self.preset_store.selected_name in names:
            self.preset_var.set(self.preset_store.selected_name)
        elif names:
            self.preset_var.set(names[0])
        summary = summarize_customization(self.preset_store.working_config)
        if is_default_rule(self.preset_store.working_config):
            self.rule_summary_label.configure(text=f"默认：{summary}", fg=C_FG_DIM)
        else:
            self.rule_summary_label.configure(text=f"生效规则：{summary}", fg="#fbbf24")

    def _on_preset_selected(self, _event=None) -> None:
        name = self.preset_var.get()
        if name == "自定义（未保存）":
            return
        self.preset_store.select_preset(name)
        self._refresh_preset_ui()

    def open_preset_editor(self) -> None:
        if self.proc is not None:
            return
        current = normalize_customization(self.preset_store.working_config)
        current["skipping_intro"] = bool(self.skip_intro_var.get())

        def _on_apply(new_cfg: dict, saved_name: str | None) -> None:
            new_cfg["skipping_intro"] = bool(self.skip_intro_var.get())
            self.preset_store.set_working_config(new_cfg, matched_name=saved_name)
            self._refresh_preset_ui()

        PresetEditorDialog(self, self.preset_store, current, _on_apply)

    def _refresh_seat_rows(self) -> None:
        total = self.total_var.get()
        spectating = self.mode_var.get() == "spectate"
        active_seats = ACTIVE_SEATS_BY_TOTAL[total]

        if spectating:
            self.summary_label.configure(text=f"{total} 名 Bot 混战（纯观战）")
        else:
            bot_num = total - 1
            layout_hint = "正面对决" if total == 2 else ("左右夹击" if total == 3 else "全员满桌")
            self.summary_label.configure(text=f"你 + {bot_num} 名 Bot（{layout_hint}）")

        for i in range(4):
            combo = self.seat_combos[i]
            static_lbl = self.seat_static[i]
            combo.pack_forget()
            static_lbl.pack_forget()

            if i == 0 and not spectating:
                static_lbl.configure(
                    text="玩家本人（手动操作）",
                    bg="#173123",
                    fg="#6ee7a8",
                    highlightbackground="#27583d",
                )
                static_lbl.pack(fill="both", expand=True)
            elif i not in active_seats:
                static_lbl.configure(
                    text="空位（本局不入座）",
                    bg=C_SURFACE_DIM,
                    fg=C_FG_DIM,
                    highlightbackground=C_BORDER,
                )
                static_lbl.pack(fill="both", expand=True)
            else:
                combo.configure(state="disabled" if self.proc is not None else "readonly")
                combo.pack(fill="both", expand=True)

    def _inspect_environment(self) -> dict:
        if not self.game or not os.path.exists(self.exe):
            return {"found": False}
        pck = br_patch_tool.inspect_patch_state(self.exe)
        autoload = has_bot_autoload(self.game)
        runtime = os.path.exists(os.path.join(self.game, RUNTIME_NAME))
        return {
            "found": True,
            "pck": pck,
            "autoload": autoload,
            "runtime": runtime,
            "dirty": bool(pck.get("any_patched") or autoload or runtime),
        }

    def _refresh_status(self) -> None:
        if not self.game:
            self.path_label.configure(text="未自动找到游戏，请点击右侧「更改目录」手动选择", fg="#fca5a5")
            self._set_badge("error", "未定位游戏")
            self._set_status("未找到 Buckshot Roulette.exe，请手动指定游戏目录。", "error")
            return

        self.path_label.configure(text=_shorten_path(self.game), fg=C_FG)

        missing = [p for p in (ARENA, DRIVER) if not os.path.exists(p)]
        if missing:
            self._set_badge("error", "文件缺失")
            self._set_status("BotTable/mods 缺少必要脚本，请重新解压完整文件夹。", "error")
            return

        if self.proc is not None:
            self._set_badge("running", "游戏运行中")
            return

        env = self._inspect_environment()
        pck = env["pck"]
        if not pck.get("valid"):
            self._set_badge("error", "程序异常")
            self._set_status(f"无法读取游戏文件：{pck.get('error', '未知错误')}", "error")
            return

        if not env["dirty"]:
            self._set_badge("clean", "原版就绪")
            self._set_status("游戏当前为干净原版状态，配置好座位即可开桌。", "ok")
        else:
            items: list[str] = []
            if pck.get("mp_debugging"):
                items.append("调试补丁")
            if pck.get("skipping_intro"):
                items.append("跳过开场补丁")
            if env["autoload"]:
                items.append("override.cfg 注入")
            if env["runtime"]:
                items.append("运行时配置")
            self._set_badge("patched", "存在补丁状态")
            self._set_status(
                f"检测到尚未还原的改动（{'、'.join(items)}）。可直接开桌，或点「还原为原版」恢复。",
                "warn",
            )

    # ---- 用户交互 ----
    def pick_dir(self) -> None:
        d = filedialog.askdirectory(title="选择 Buckshot Roulette_windows 目录")
        if not d:
            return
        if os.path.exists(os.path.join(d, EXE_NAME)):
            self.game = os.path.normpath(d)
            self.exe = os.path.join(self.game, EXE_NAME)
            self._refresh_status()
        else:
            messagebox.showwarning("目录不正确", f"该目录下未找到 {EXE_NAME}。")

    def _apply_exe_patches(self, *, mp_debugging: bool, skip_intro: bool) -> tuple[bool, str]:
        """优先直接同进程修改 exe；遇权限不足时支持 UAC 提权并回读校验。"""
        if not can_write_file(self.exe):
            action_name = "开启 Bot 牌桌补丁" if mp_debugging else "还原原版补丁"
            ans = messagebox.askyesno(
                "无法写入游戏主程序",
                f"当前无法直接修改 {EXE_NAME}（{action_name}）。\n\n"
                "常见原因：\n"
                "1. 游戏进程仍在后台运行（请先完全关闭游戏）；\n"
                "2. 游戏安装在需要管理员权限的目录（如 Program Files）。\n\n"
                "如果游戏已关闭，是否尝试以管理员身份（UAC）继续？",
            )
            if not ans:
                return False, "已取消：游戏主程序不可写"
            args = (
                ["apply", self.exe, "--skip-intro" if skip_intro else "--keep-intro"]
                if mp_debugging
                else ["restore", self.exe]
            )
            ok, msg = run_elevated_patcher(args)
            state = br_patch_tool.inspect_patch_state(self.exe)
            verified = (
                state.get("valid")
                and state.get("mp_debugging") is mp_debugging
                and state.get("skipping_intro") is skip_intro
            )
            if ok and verified:
                return True, ""
            return False, msg or "管理员提权后校验未通过，请确认游戏未在运行"

        try:
            br_patch_tool.apply_patches(self.exe, mp_debugging=mp_debugging, skip_intro=skip_intro)
            return True, ""
        except Exception as exc:
            return False, str(exc)

    def start(self) -> None:
        if self.proc is not None:
            return
        if not self.game or not os.path.exists(self.exe):
            messagebox.showerror("未找到游戏", "请先点击「更改目录」选择包含游戏主程序的文件夹。")
            return
        if not os.path.exists(ARENA) or not os.path.exists(DRIVER):
            messagebox.showerror("文件不完整", "缺少 BotTable/mods/bot_arena.gd 或 bot_driver.gd。")
            return

        total = self.total_var.get()
        spectating = self.mode_var.get() == "spectate"
        active_seats = list(ACTIVE_SEATS_BY_TOTAL[total])
        bots = []
        for s in active_seats:
            if s == 0 and not spectating:
                continue
            bots.append({"seat": s, "persona": LABEL_TO_PERSONA[self.slot_vars[s].get()]})

        match_customization = normalize_customization(self.preset_store.working_config)
        match_customization["skipping_intro"] = bool(self.skip_intro_var.get())
        self.preset_store.working_config["skipping_intro"] = match_customization["skipping_intro"]
        self.preset_store.save()

        runtime = {
            "bot_table_dir": BASE,
            "human_seat": 0,
            "human_autopilot": spectating,
            "human_controller": "bot" if spectating else "human",
            "active_seats": active_seats,
            "bots": bots,
            "match_customization": match_customization,
        }

        self._set_status("正在写入牌桌配置并应用补丁…", "info")
        self.update_idletasks()

        try:
            with open(os.path.join(self.game, RUNTIME_NAME), "w", encoding="utf-8") as fh:
                json.dump(runtime, fh, ensure_ascii=False, indent=2)
        except Exception as exc:
            self._set_status(f"写入配置失败：{exc}", "error")
            messagebox.showerror("写入配置失败", str(exc))
            return

        # skipping_intro 由 bot_arena.gd 在内存中原生注入，EXE 仅需开启 mp_debugging 一处补丁
        ok, err = self._apply_exe_patches(mp_debugging=True, skip_intro=False)
        if not ok:
            self._set_status(f"应用补丁失败：{err}", "error")
            messagebox.showerror("应用补丁失败", err[-400:] if err else "未知错误")
            self._refresh_status()
            return

        try:
            merge_override_cfg(self.game)
        except Exception as exc:
            self._set_status(f"写入 override.cfg 失败：{exc}", "error")
            messagebox.showerror("写入 override.cfg 失败", f"{exc}\n\n请确认游戏未在运行且目录可写。")
            self._refresh_status()
            return

        # 启动前清理可能残留的旧 HUD 状态文件
        self._cleanup_hud_files()

        try:
            self.proc = subprocess.Popen([self.exe], cwd=self.game)
        except Exception as exc:
            self.proc = None
            self._set_status(f"启动游戏失败：{exc}", "error")
            messagebox.showerror("启动游戏失败", str(exc))
            self._refresh_status()
            return

        # 仅纯观战模式启动原生高 DPI 鼠标穿透悬浮窗
        self._close_hud_overlay()
        if spectating and self.proc is not None:
            # HUD 快照落在 bot_table_dir（工作区），不在游戏目录
            self.hud_overlay = SpectatorHudOverlay(self, BASE, self.proc.pid)

        names = "、".join(b["persona"] for b in bots)
        desc = f"纯观战 {total} 人局（{names}）" if spectating else f"{total} 人局：你 + {names}"
        self._set_controls_locked(True)
        self._set_badge("running", "游戏运行中")
        self._set_status(f"已开桌：{desc}。等待游戏关闭后自动还原原版…", "info")
        self.after(1500, self._watch_game)

    def _close_hud_overlay(self) -> None:
        if self.hud_overlay is not None:
            self.hud_overlay.close()
            self.hud_overlay = None

    def _cleanup_hud_files(self) -> None:
        for fname in (
            HUD_STATE_NAME,
            HUD_STATE_NAME + ".tmp",
            "BotTableAgentState.json",
            "BotTableAgentState.json.tmp",
            "BotTableAgentAction.json",
            "BotTableAgentAction.json.tmp",
        ):
            for fp in (os.path.join(BASE, fname), os.path.join(self.game, fname) if self.game else ""):
                if fp and os.path.exists(fp):
                    try:
                        os.remove(fp)
                    except Exception:
                        pass

    def _watch_game(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is not None:
            self.proc = None
            self._close_hud_overlay()
            self._restoring_retries = 0
            self._set_status("游戏已关闭，正在等待文件解锁并自动还原为原版…", "info")
            self.after(800, self._auto_restore_tick)
            return
        self.after(1500, self._watch_game)

    def _auto_restore_tick(self) -> None:
        if not self.game:
            self._set_controls_locked(False)
            return
        if not can_write_file(self.exe) and self._restoring_retries < 10:
            self._restoring_retries += 1
            self.after(800, self._auto_restore_tick)
            return
        self._do_restore(auto=True)

    def restore(self) -> None:
        if self.proc is not None:
            messagebox.showinfo("游戏仍在运行", "请先关闭游戏窗口，启动器会自动还原为原版。")
            return
        self._do_restore(auto=False)

    def _do_restore(self, *, auto: bool) -> None:
        if not self.game:
            return

        exe_ok = True
        exe_err = ""
        pck = br_patch_tool.inspect_patch_state(self.exe)
        if pck.get("valid") and pck.get("any_patched"):
            if auto and not can_write_file(self.exe):
                exe_ok = False
                exe_err = "自动还原时无法写入游戏主程序（可能被占用或需要管理员权限）"
            else:
                exe_ok, exe_err = self._apply_exe_patches(mp_debugging=False, skip_intro=False)

        cleanup_errors: list[str] = []
        try:
            remove_bot_autoload(self.game)
        except Exception as exc:
            cleanup_errors.append(f"override.cfg: {exc}")
        runtime_path = os.path.join(self.game, RUNTIME_NAME)
        if os.path.exists(runtime_path):
            try:
                os.remove(runtime_path)
            except Exception as exc:
                cleanup_errors.append(f"{RUNTIME_NAME}: {exc}")
        self._close_hud_overlay()
        self._cleanup_hud_files()

        self._set_controls_locked(False)
        self._refresh_seat_rows()
        self._refresh_status()

        env = self._inspect_environment()
        if exe_ok and not cleanup_errors and not env.get("dirty"):
            if auto:
                self._set_status("游戏已退出，已自动还原为原版。", "ok")
            else:
                self._set_status("已彻底还原为原版。", "ok")
        else:
            detail = exe_err or "；".join(cleanup_errors) or "仍有残留项未清除"
            self._set_status(f"还原未完成：{detail}。请确认游戏已完全关闭后点击「还原为原版」。", "error")
            if auto:
                messagebox.showwarning(
                    "自动还原未完成",
                    f"游戏已退出，但自动还原未能完成：\n{detail}\n\n"
                    "请点击主界面的「还原为原版」手动完成还原。",
                )

    def _on_close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            ans = messagebox.askyesno(
                "游戏仍在运行",
                "游戏目前仍在运行中。\n\n"
                "现在关闭启动器将导致游戏退出后无法自动还原为原版\n"
                "（下次需重新打开启动器手动点「还原为原版」）。\n\n"
                "确定要立即关闭启动器吗？",
            )
            if not ans:
                return
        self._close_hud_overlay()
        self.destroy()


if __name__ == "__main__":
    _enable_dpi_awareness()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        Launcher().mainloop()
    except Exception as exc:
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("启动器运行异常", repr(exc))
        except Exception:
            pass
