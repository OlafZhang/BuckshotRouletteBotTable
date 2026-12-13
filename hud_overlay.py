"""恶魔轮盘 · 观战模式原生高 DPI 悬浮窗（Windows 鼠标穿透 + 自动贴合游戏右上角）。

工作原理：
  - 纯观战模式下，bot_driver.gd 每 ~0.2s 将牌桌实况写入游戏目录的 BotTableHud.json
  - 本模块以系统原生 DPI（1080p / 2K / 4K 矢量高清字）渲染右上角悬浮面板，
    彻底绕开游戏自身 960x540 viewport 拉伸糊字的问题
  - 通过 Win32 WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    实现 100% 鼠标穿透、不抢焦点、不占任务栏
  - 自动检测游戏前后台：切出游戏自动隐藏，切回游戏自动精准贴合游戏画面右上角
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
import sys
import tkinter as tk
from typing import Any

HUD_STATE_NAME = "BotTableHud.json"

# 深色暗黑工业风调色板
C_BG = "#101217"
C_CARD = "#171a21"
C_BORDER = "#2f3440"
C_SEP = "#252933"
C_FG = "#f3f4f6"
C_MUTED = "#9aa0ab"
C_DIM = "#636a76"
C_LIVE = "#ef4444"
C_LIVE_BG = "#451518"
C_BLANK = "#3b82f6"
C_BLANK_BG = "#142746"
C_GOLD = "#fbbf24"
C_GREEN = "#4ade80"
C_CYAN = "#7dd3fc"
C_DEAD = "#545a66"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _apply_clickthrough_styles(win: tk.Toplevel) -> None:
    """将 Tk Toplevel 设为鼠标完全穿透、不抢焦点、不占任务栏。"""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = win.winfo_id()
        # overrideredirect 窗口在 Tk 中句柄即顶级 HWND，保险起见取 GetParent 兜底
        parent = user32.GetParent(hwnd)
        target = parent if parent else hwnd
        ex = user32.GetWindowLongW(target, GWL_EXSTYLE)
        new_ex = ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(target, GWL_EXSTYLE, new_ex)
    except Exception:
        pass


def pid_alive(pid: int) -> bool:
    """进程是否还活着（用于游戏退出后自动收掉悬浮窗）。"""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False
    try:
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


def _get_foreground_game_rect(game_pid: int) -> tuple[int, int, int, int] | None:
    """若当前前台窗口属于 game_pid，返回其客户区屏幕坐标 (left, top, right, bottom)；否则返回 None。"""
    if sys.platform != "win32" or game_pid <= 0:
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) != int(game_pid):
            return None
        rect = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        tl = _POINT(rect.left, rect.top)
        br = _POINT(rect.right, rect.bottom)
        user32.ClientToScreen(hwnd, ctypes.byref(tl))
        user32.ClientToScreen(hwnd, ctypes.byref(br))
        if br.x - tl.x < 200 or br.y - tl.y < 150:
            return None
        return (tl.x, tl.y, br.x, br.y)
    except Exception:
        return None


class SpectatorHudOverlay(tk.Toplevel):
    """原生高 DPI 观战实况悬浮窗。"""

    def __init__(self, master: tk.Misc, game_dir: str, game_pid: int, *, force_show: bool = False) -> None:
        super().__init__(master)
        self.game_dir = game_dir
        self.state_path = os.path.join(game_dir, HUD_STATE_NAME)
        self.game_pid = game_pid
        self.force_show = force_show  # 仅离线测试使用

        self._closed = False
        self._last_mtime = -1.0
        self._last_state: dict[str, Any] | None = None
        self._visible_now = False
        self._last_geom = ""

        self.overrideredirect(True)
        self.configure(bg=C_BORDER)
        self.attributes("-topmost", True)
        try:
            self.attributes("-alpha", 0.90)
        except Exception:
            pass

        self._build_ui()
        self.withdraw()
        self.update_idletasks()
        _apply_clickthrough_styles(self)

        self.after(250, self._poll)

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=C_BG)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        body = tk.Frame(outer, bg=C_BG)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        # ---- 顶栏：标题 + 回合/方向徽章 ----
        hdr = tk.Frame(body, bg=C_BG)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="观战实况",
            bg=C_BG,
            fg=C_FG,
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(side="left")

        self.round_badge = tk.Label(
            hdr,
            text="第 1/3 回合 · ↻ 顺时针",
            bg=C_CARD,
            fg=C_GOLD,
            font=("Microsoft YaHei UI", 8, "bold"),
            padx=7,
            pady=2,
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        self.round_badge.pack(side="right")

        # ---- 副信息栏：初始血量 · 阶段 · 锯枪状态 ----
        sub = tk.Frame(body, bg=C_BG)
        sub.pack(fill="x", pady=(6, 0))
        self.info_lbl = tk.Label(
            sub,
            text="等待开局…",
            bg=C_BG,
            fg=C_MUTED,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self.info_lbl.pack(side="left")

        self.saw_badge = tk.Label(
            sub,
            text="锯枪 ×2",
            bg=C_LIVE_BG,
            fg="#fca5a5",
            font=("Microsoft YaHei UI", 8, "bold"),
            padx=6,
            pady=1,
            highlightbackground=C_LIVE,
            highlightthickness=1,
        )
        # 默认隐藏，锯枪时 pack

        # ---- 弹夹可视化区 ----
        self._add_sep(body)
        mag_hdr = tk.Frame(body, bg=C_BG)
        mag_hdr.pack(fill="x")
        self.mag_total_lbl = tk.Label(
            mag_hdr,
            text="弹夹：等待装填…",
            bg=C_BG,
            fg=C_FG,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        self.mag_total_lbl.pack(side="left")
        self.mag_counts_frame = tk.Frame(mag_hdr, bg=C_BG)
        self.mag_counts_frame.pack(side="right")
        self.live_cnt_lbl = tk.Label(
            self.mag_counts_frame,
            text="",
            bg=C_BG,
            fg=C_LIVE,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        self.live_cnt_lbl.pack(side="left", padx=(0, 8))
        self.blank_cnt_lbl = tk.Label(
            self.mag_counts_frame,
            text="",
            bg=C_BG,
            fg=C_BLANK,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        self.blank_cnt_lbl.pack(side="left")

        self.shells_frame = tk.Frame(body, bg=C_BG)
        self.shells_frame.pack(fill="x", pady=(6, 0))

        # ---- 座位列表区 ----
        self._add_sep(body)
        self.seats_frame = tk.Frame(body, bg=C_BG)
        self.seats_frame.pack(fill="x")

        # ---- 最近战况区 ----
        self._add_sep(body)
        self.feed_frame = tk.Frame(body, bg=C_BG)
        self.feed_frame.pack(fill="x")
        self.feed_labels: list[tk.Label] = []
        for _ in range(3):
            lbl = tk.Label(
                self.feed_frame,
                text="",
                bg=C_BG,
                fg=C_CYAN,
                font=("Microsoft YaHei UI", 8),
                anchor="w",
                justify="left",
                wraplength=310,
            )
            lbl.pack(fill="x", pady=1)
            self.feed_labels.append(lbl)

        # ---- 底栏快捷键提示 ----
        self._add_sep(body, pady=(6, 5))
        tk.Label(
            body,
            text="原生高清观战面板 · 按 H 隐藏/显示 · 鼠标自动穿透",
            bg=C_BG,
            fg=C_DIM,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x")

    def _add_sep(self, parent: tk.Widget, pady: tuple[int, int] = (7, 7)) -> None:
        tk.Frame(parent, bg=C_SEP, height=1).pack(fill="x", pady=pady)

    def _render_state(self, st: dict[str, Any]) -> None:
        cur_r = max(1, int(st.get("round", 1)))
        tot_r = max(1, int(st.get("total_rounds", 3)))
        order = "↻ 顺时针" if str(st.get("order", "CW")) == "CW" else "↺ 逆时针"
        self.round_badge.configure(text=f"第 {cur_r}/{tot_r} 场 · {order}")

        sh = int(st.get("starting_health", -1))
        hp_txt = f"初始 {sh} 血" if sh > 0 else "随机血量"
        stage = str(st.get("stage", "对枪中"))
        # agent 等待外部指令时显示倒计时，避免面板在 45 秒等待里完全定格
        wait_ms = int(st.get("agent_wait_ms", 0) or 0)
        wait_txt = f" · 等 AGENT {max(0, wait_ms // 1000)}s" if wait_ms > 0 else ""
        self.info_lbl.configure(text=f"{hp_txt} · {stage}{wait_txt}")

        if bool(st.get("sawed_off", False)):
            if not self.saw_badge.winfo_manager():
                self.saw_badge.pack(side="right")
        else:
            self.saw_badge.pack_forget()

        # 渲染弹夹
        seq = st.get("sequence") or []
        for child in self.shells_frame.winfo_children():
            child.destroy()

        if not seq:
            self.mag_total_lbl.configure(text="弹夹：等待装填…")
            self.live_cnt_lbl.configure(text="")
            self.blank_cnt_lbl.configure(text="")
            tk.Label(
                self.shells_frame,
                text="装填完成后自动显示弹序",
                bg=C_BG,
                fg=C_DIM,
                font=("Microsoft YaHei UI", 8),
            ).pack(side="left")
        else:
            live_n = sum(1 for x in seq if str(x) == "live")
            blank_n = sum(1 for x in seq if str(x) == "blank")
            unk_n = len(seq) - live_n - blank_n
            # Agent 模式下弹序含 '?'，顶部余弹数优先用公开信念里的 remaining_live/remaining_blank，
            # 避免刚装填时显示误导性的「0 实 0 空 · 6 ?」。
            rem_live = st.get("remaining_live")
            rem_blank = st.get("remaining_blank")
            if (
                unk_n > 0
                and rem_live is not None
                and rem_blank is not None
                and int(rem_live) >= 0
                and int(rem_blank) >= 0
            ):
                live_n = int(rem_live)
                blank_n = int(rem_blank)
            self.mag_total_lbl.configure(text=f"弹夹 {len(seq)} 发")
            self.live_cnt_lbl.configure(text=f"{live_n} 实")
            self.blank_cnt_lbl.configure(text=f"{blank_n} 空" + (f" · {unk_n} ?" if unk_n else ""))

            tk.Label(
                self.shells_frame,
                text="下发→",
                bg=C_BG,
                fg=C_GOLD,
                font=("Microsoft YaHei UI", 8, "bold"),
            ).pack(side="left", padx=(0, 6))

            for idx, shell in enumerate(seq[:10]):
                s = str(shell)
                if s == "live":
                    pill_bg, shell_bg, glyph = C_LIVE, C_LIVE, "实"
                elif s == "blank":
                    pill_bg, shell_bg, glyph = C_BLANK, C_BLANK, "空"
                else:
                    pill_bg, shell_bg, glyph = C_DIM, C_SURFACE_DIM, "?"
                border_col = C_GOLD if idx == 0 else shell_bg
                border_w = 2 if idx == 0 else 1
                box = tk.Frame(
                    self.shells_frame,
                    bg=border_col,
                    padx=border_w,
                    pady=border_w,
                )
                box.pack(side="left", padx=(0, 4))
                tk.Label(
                    box,
                    text=glyph,
                    bg=pill_bg,
                    fg="#ffffff",
                    font=("Microsoft YaHei UI", 8, "bold"),
                    width=2,
                    pady=1,
                ).pack()
            if len(seq) > 10:
                tk.Label(
                    self.shells_frame,
                    text=f"+{len(seq) - 10}",
                    bg=C_BG,
                    fg=C_MUTED,
                    font=("Consolas", 8),
                ).pack(side="left")

        # 渲染座位列表
        seats = st.get("seats") or []
        for child in self.seats_frame.winfo_children():
            child.destroy()

        if not seats:
            tk.Label(
                self.seats_frame,
                text="等待角色入座…",
                bg=C_BG,
                fg=C_DIM,
                font=("Microsoft YaHei UI", 8),
            ).pack(anchor="w")
        else:
            label_by_seat = {int(s.get("seat", -1)): str(s.get("label", "")) for s in seats}
            for s in seats:
                sid = int(s.get("seat", 0))
                name = str(s.get("label", f"s{sid}"))
                hp = int(s.get("hp", 0))
                max_hp = max(1, int(s.get("max_hp", 1)))
                items = int(s.get("items", 0))
                is_turn = bool(s.get("turn", False))
                jammed = bool(s.get("jammed", False))
                holding = bool(s.get("holding", False))
                focus = int(s.get("focus", -1))

                row_bg = "#1e222c" if (is_turn and hp > 0) else C_BG
                row = tk.Frame(self.seats_frame, bg=row_bg, padx=4, pady=2)
                row.pack(fill="x", pady=1)

                marker = "▶" if (is_turn and hp > 0) else " "
                tk.Label(
                    row,
                    text=marker,
                    bg=row_bg,
                    fg=C_GOLD if is_turn else C_DIM,
                    font=("Microsoft YaHei UI", 9, "bold"),
                    width=2,
                ).pack(side="left")

                name_fg = C_DEAD if hp <= 0 else (C_FG if is_turn else "#d5dae2")
                tk.Label(
                    row,
                    text=f"s{sid} {name}",
                    bg=row_bg,
                    fg=name_fg,
                    font=("Microsoft YaHei UI", 9, "bold" if is_turn and hp > 0 else "normal"),
                    width=11,
                    anchor="w",
                ).pack(side="left")

                if hp <= 0:
                    tk.Label(
                        row,
                        text="已出局",
                        bg=row_bg,
                        fg=C_DEAD,
                        font=("Microsoft YaHei UI", 8),
                    ).pack(side="left")
                else:
                    hp_fg = C_LIVE if hp <= 1 else (C_GOLD if hp * 2 <= max_hp else C_GREEN)
                    tk.Label(
                        row,
                        text=f"♥ {hp}/{max_hp}",
                        bg=row_bg,
                        fg=hp_fg,
                        font=("Consolas", 9, "bold"),
                        width=6,
                        anchor="w",
                    ).pack(side="left")

                    tk.Label(
                        row,
                        text=f"包{items}",
                        bg=row_bg,
                        fg=C_MUTED,
                        font=("Microsoft YaHei UI", 8),
                        width=4,
                        anchor="w",
                    ).pack(side="left")

                    # 状态徽标（右侧）
                    if holding:
                        tk.Label(
                            row,
                            text="举枪",
                            bg=C_LIVE_BG,
                            fg="#fca5a5",
                            font=("Microsoft YaHei UI", 7, "bold"),
                            padx=4,
                        ).pack(side="right", padx=(3, 0))
                    if jammed:
                        tk.Label(
                            row,
                            text="干扰",
                            bg="#3a2814",
                            fg=C_GOLD,
                            font=("Microsoft YaHei UI", 7, "bold"),
                            padx=4,
                        ).pack(side="right", padx=(3, 0))
                    if focus >= 0 and focus != sid and focus in label_by_seat:
                        tk.Label(
                            row,
                            text=f"→{label_by_seat[focus]}",
                            bg=row_bg,
                            fg=C_DIM,
                            font=("Microsoft YaHei UI", 8),
                        ).pack(side="right", padx=(4, 0))

        # 渲染战况流（最多 3 条）
        feed = list(st.get("feed") or [])[-3:]
        if not feed:
            feed = ["等待 Bot 行动…"]
        for i, lbl in enumerate(self.feed_labels):
            if i < len(feed):
                lbl.configure(text=f"· {feed[i]}", fg=C_CYAN if i == len(feed) - 1 else C_MUTED)
            else:
                lbl.configure(text="")

    def _reposition(self, game_rect: tuple[int, int, int, int] | None) -> None:
        self.update_idletasks()
        w = max(340, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        margin = 18
        if game_rect is not None:
            _left, top, right, _bottom = game_rect
            x = max(0, right - w - margin)
            y = max(0, top + margin)
        else:
            sw = self.winfo_screenwidth()
            x = max(0, sw - w - margin)
            y = margin
        geom = f"{w}x{h}+{x}+{y}"
        if geom != self._last_geom:
            self._last_geom = geom
            self.geometry(geom)

    def _poll(self) -> None:
        if self._closed:
            return
        try:
            # 游戏进程已经退出：没必要再等 stop，直接收掉面板。
            if not self.force_show and not pid_alive(self.game_pid):
                self.close()
                return
            # 1. 读取最新快照
            if os.path.exists(self.state_path):
                mt = os.path.getmtime(self.state_path)
                if mt != self._last_mtime:
                    try:
                        with open(self.state_path, encoding="utf-8") as fh:
                            data = json.load(fh)
                        if isinstance(data, dict):
                            self._last_mtime = mt
                            self._last_state = data
                            self._render_state(data)
                    except Exception:
                        pass

            # 2. 判断是否应当显示（需要游戏处于前台 且 快照允许可见）
            game_rect = _get_foreground_game_rect(self.game_pid)
            should_show = (
                self._last_state is not None
                and bool(self._last_state.get("visible", False))
                and (self.force_show or game_rect is not None)
            )

            if should_show:
                self._reposition(game_rect)
                if not self._visible_now:
                    self.deiconify()
                    self.attributes("-topmost", True)
                    _apply_clickthrough_styles(self)
                    self._visible_now = True
            else:
                if self._visible_now:
                    self.withdraw()
                    self._visible_now = False
        except Exception:
            pass
        if not self._closed:
            self.after(200, self._poll)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.destroy()
        except Exception:
            pass
