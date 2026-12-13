"""恶魔轮盘 · 对局规则编辑器（深色模态弹窗）。

完整对齐原版联机大厅自定义能力：
  - 总回合数（1–3）与「三回合共用 / 分回合独立编辑」
  - 每回合初始血量（随机 / 固定 1–6）
  - 9 种多人道具启用开关、每人上限（1–8）、全桌上限（1–32）
  - 4 轮装填序列（每轮发道具数 随机/0–8；弹夹配比 随机/自定义 1–10 发）
  - 本地自定义预设保存与删除
"""

from __future__ import annotations

import copy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable

from presets_manager import (
    ITEM_DEF_BY_ID,
    ITEM_DEFS,
    PresetStore,
    check_deadlock_warnings,
    make_default_customization,
    normalize_customization,
    rounds_are_identical,
)

# 与主启动器一致的深色工业风色板
C_BG = "#141518"
C_CARD = "#1c1e24"
C_SUBCARD = "#21242c"
C_BORDER = "#2b2e37"
C_SURFACE = "#262934"
C_SURFACE_HOVER = "#323646"
C_SURFACE_DIM = "#181a20"
C_FG = "#f1f3f5"
C_FG_MUTED = "#9aa0ab"
C_FG_DIM = "#666c78"
C_ACCENT = "#c93b3b"
C_ACCENT_HOVER = "#df4b4b"
C_LIVE = "#ff6b6b"
C_BLANK = "#60a5fa"
C_HP = "#4ade80"


class DarkStepper(tk.Frame):
    """深色数字微调控件（支持点击 -/+ 与鼠标滚轮）。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        value: int = 0,
        min_val: int = 0,
        max_val: int = 10,
        width_chars: int = 3,
        fg: str = C_FG,
        on_change: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=C_SURFACE, highlightbackground=C_BORDER, highlightthickness=1)
        self._value = value
        self._min = min_val
        self._max = max_val
        self._fg = fg
        self._enabled = True
        self._on_change = on_change

        self.btn_minus = tk.Label(
            self,
            text="−",
            bg=C_SURFACE,
            fg=C_FG,
            font=("Microsoft YaHei UI", 9, "bold"),
            width=2,
            cursor="hand2",
        )
        self.btn_minus.pack(side="left", fill="y")

        self.val_lbl = tk.Label(
            self,
            text=str(value),
            bg=C_SURFACE_DIM,
            fg=fg,
            font=("Consolas", 9, "bold"),
            width=width_chars,
            pady=2,
        )
        self.val_lbl.pack(side="left", fill="both", expand=True)

        self.btn_plus = tk.Label(
            self,
            text="+",
            bg=C_SURFACE,
            fg=C_FG,
            font=("Microsoft YaHei UI", 9, "bold"),
            width=2,
            cursor="hand2",
        )
        self.btn_plus.pack(side="left", fill="y")

        self.btn_minus.bind("<Button-1>", lambda _e: self._step(-1))
        self.btn_plus.bind("<Button-1>", lambda _e: self._step(1))
        for w in (self, self.btn_minus, self.val_lbl, self.btn_plus):
            w.bind("<MouseWheel>", self._on_wheel)
        self._bind_hover(self.btn_minus)
        self._bind_hover(self.btn_plus)
        self._render()

    def _bind_hover(self, lbl: tk.Label) -> None:
        lbl.bind("<Enter>", lambda _e: lbl.configure(bg=C_SURFACE_HOVER) if self._enabled else None)
        lbl.bind("<Leave>", lambda _e: lbl.configure(bg=C_SURFACE if self._enabled else C_SURFACE_DIM))

    def _on_wheel(self, event) -> None:
        if not self._enabled:
            return
        delta = 1 if event.delta > 0 else -1
        self._step(delta)

    def _step(self, delta: int) -> None:
        if not self._enabled:
            return
        nv = max(self._min, min(self._max, self._value + delta))
        if nv != self._value:
            self._value = nv
            self._render()
            if self._on_change:
                self._on_change(self._value)

    def set_value(self, value: int, *, min_val: int | None = None, max_val: int | None = None) -> None:
        if min_val is not None:
            self._min = min_val
        if max_val is not None:
            self._max = max_val
        self._value = max(self._min, min(self._max, int(value)))
        self._render()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._render()

    def get_value(self) -> int:
        return self._value

    def _render(self) -> None:
        if self._enabled:
            self.configure(bg=C_SURFACE, highlightbackground=C_BORDER)
            self.val_lbl.configure(text=str(self._value), bg=C_SURFACE_DIM, fg=self._fg)
            m_fg = C_FG if self._value > self._min else C_FG_DIM
            p_fg = C_FG if self._value < self._max else C_FG_DIM
            self.btn_minus.configure(bg=C_SURFACE, fg=m_fg, cursor="hand2" if self._value > self._min else "arrow")
            self.btn_plus.configure(bg=C_SURFACE, fg=p_fg, cursor="hand2" if self._value < self._max else "arrow")
        else:
            self.configure(bg=C_SURFACE_DIM, highlightbackground="#22252d")
            self.val_lbl.configure(text="—" if self._value < 0 else str(self._value), bg=C_SURFACE_DIM, fg=C_FG_DIM)
            self.btn_minus.configure(bg=C_SURFACE_DIM, fg="#454954", cursor="arrow")
            self.btn_plus.configure(bg=C_SURFACE_DIM, fg="#454954", cursor="arrow")


class PresetEditorDialog(tk.Toplevel):
    """对局规则编辑器模态窗口。"""

    def __init__(
        self,
        parent: tk.Tk,
        store: PresetStore,
        initial_config: dict[str, Any],
        on_apply: Callable[[dict[str, Any], str | None], None],
    ) -> None:
        super().__init__(parent)
        self.title("对局规则编辑器 · Bot 牌桌")
        self.configure(bg=C_BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.store = store
        self.on_apply = on_apply
        self.config_data: dict[str, Any] = normalize_customization(copy.deepcopy(initial_config))
        self.saved_as_name: str | None = None
        self.editing_round = 0
        self._updating_ui = False

        self.rounds_var = tk.IntVar(value=self.config_data["number_of_rounds"])
        self.sync_rounds_var = tk.BooleanVar(value=rounds_are_identical(self.config_data))
        self.hp_random_var = tk.BooleanVar(value=True)

        self.item_vars: dict[int, tk.BooleanVar] = {}
        self.item_rows: dict[int, dict[str, Any]] = {}
        self.seq_rows: list[dict[str, Any]] = []
        self.tab_buttons: list[tk.Label] = []

        self._build_ui()
        self._load_round_to_ui()
        self._refresh_tabs()
        self._refresh_delete_btn()
        self._fit_and_center(parent)

        self.bind("<Escape>", lambda _e: self.destroy())

    def _make_panel(self, parent: tk.Widget) -> tk.Frame:
        box = tk.Frame(parent, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1)
        return box

    def _build_ui(self) -> None:
        root = tk.Frame(self, bg=C_BG)
        root.pack(fill="both", expand=True, padx=16, pady=14)

        # ---- 顶栏：总回合数 + 三回合同步 + 回合页签 ----
        top = self._make_panel(root)
        top.pack(fill="x", pady=(0, 10))
        top_in = tk.Frame(top, bg=C_CARD)
        top_in.pack(fill="x", padx=14, pady=10)

        r1 = tk.Frame(top_in, bg=C_CARD)
        r1.pack(fill="x")
        ttk.Label(r1, text="总回合数：", style="Section.TLabel").pack(side="left", padx=(0, 6))
        for n in (1, 2, 3):
            ttk.Radiobutton(
                r1,
                text=f"{n} 回合",
                variable=self.rounds_var,
                value=n,
                command=self._on_rounds_changed,
            ).pack(side="left", padx=(0, 10))

        ttk.Checkbutton(
            r1,
            text="三回合共用同一套规则",
            variable=self.sync_rounds_var,
            command=self._on_sync_toggled,
        ).pack(side="right")

        r2 = tk.Frame(top_in, bg=C_CARD)
        r2.pack(fill="x", pady=(8, 0))
        ttk.Label(r2, text="编辑回合：", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        for idx in range(3):
            tab = tk.Label(
                r2,
                text=f"第 {idx + 1} 回合",
                bg=C_SURFACE,
                fg=C_FG,
                font=("Microsoft YaHei UI", 9, "bold"),
                padx=14,
                pady=4,
                cursor="hand2",
                highlightbackground=C_BORDER,
                highlightthickness=1,
            )
            tab.pack(side="left", padx=(0, 8))
            tab.bind("<Button-1>", lambda _e, i=idx: self._select_round(i))
            self.tab_buttons.append(tab)

        self.round_hint_lbl = ttk.Label(r2, text="", style="Dim.TLabel")
        self.round_hint_lbl.pack(side="right")

        # ---- 初始血量栏 ----
        hp_panel = self._make_panel(root)
        hp_panel.pack(fill="x", pady=(0, 10))
        hp_in = tk.Frame(hp_panel, bg=C_CARD)
        hp_in.pack(fill="x", padx=14, pady=9)

        ttk.Label(hp_in, text="初始血量：", style="Section.TLabel").pack(side="left", padx=(0, 8))
        ttk.Checkbutton(
            hp_in,
            text="随机（按原版人数 3–5 血）",
            variable=self.hp_random_var,
            command=self._on_hp_random_toggled,
        ).pack(side="left", padx=(0, 16))

        ttk.Label(hp_in, text="固定血量：", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.hp_stepper = DarkStepper(
            hp_in,
            value=4,
            min_val=1,
            max_val=6,
            width_chars=2,
            fg=C_HP,
            on_change=self._on_hp_step_changed,
        )
        self.hp_stepper.pack(side="left")
        self.hp_visual = tk.Label(
            hp_in,
            text="",
            bg=C_CARD,
            fg=C_HP,
            font=("Microsoft YaHei UI", 10, "bold"),
            padx=10,
        )
        self.hp_visual.pack(side="left")

        # ---- 中部双栏 ----
        mid = tk.Frame(root, bg=C_BG)
        mid.pack(fill="both", expand=True, pady=(0, 10))
        mid.columnconfigure(0, weight=1, uniform="col")
        mid.columnconfigure(1, weight=1, uniform="col")

        # 左栏：9 种道具池
        left_box = self._make_panel(mid)
        left_box.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        left = tk.Frame(left_box, bg=C_CARD)
        left.pack(fill="both", expand=True, padx=12, pady=10)

        lh = tk.Frame(left, bg=C_CARD)
        lh.pack(fill="x", pady=(0, 8))
        ttk.Label(lh, text="可用道具池与限额（9 种）", style="Section.TLabel").pack(side="left")
        for txt, cmd in (
            ("默认限额", self._items_reset_limits),
            ("全禁", lambda: self._items_toggle_all(False)),
            ("全选", lambda: self._items_toggle_all(True)),
        ):
            btn = tk.Label(
                lh,
                text=txt,
                bg=C_SURFACE,
                fg=C_FG_MUTED,
                font=("Microsoft YaHei UI", 8),
                padx=7,
                pady=2,
                cursor="hand2",
                highlightbackground=C_BORDER,
                highlightthickness=1,
            )
            btn.pack(side="right", padx=(4, 0))
            btn.bind("<Button-1>", lambda _e, fn=cmd: fn())
            btn.bind("<Enter>", lambda _e, b=btn: b.configure(bg=C_SURFACE_HOVER, fg=C_FG))
            btn.bind("<Leave>", lambda _e, b=btn: b.configure(bg=C_SURFACE, fg=C_FG_MUTED))

        tbl = tk.Frame(left, bg=C_CARD)
        tbl.pack(fill="both", expand=True)
        tbl.columnconfigure(0, minsize=34)
        tbl.columnconfigure(1, weight=1)
        tbl.columnconfigure(2, minsize=86)
        tbl.columnconfigure(3, minsize=86)

        for col, title in enumerate(("启用", "道具", "每人上限", "全桌上限")):
            ttk.Label(tbl, text=title, style="Dim.TLabel").grid(
                row=0, column=col, sticky="w" if col <= 1 else "n", pady=(0, 5)
            )

        for row_idx, item_def in enumerate(ITEM_DEFS, start=1):
            iid = item_def["id"]
            var = tk.BooleanVar(value=True)
            self.item_vars[iid] = var

            chk = ttk.Checkbutton(
                tbl,
                text="",
                variable=var,
                command=lambda i=iid: self._on_item_changed(i),
            )
            chk.grid(row=row_idx, column=0, sticky="w", pady=3)

            name_text = f"{item_def['name']}"
            if iid == 10:
                name_text += " (3人+)"
            lbl_name = tk.Label(
                tbl,
                text=name_text,
                bg=C_CARD,
                fg=C_FG,
                font=("Microsoft YaHei UI", 9),
                anchor="w",
            )
            lbl_name.grid(row=row_idx, column=1, sticky="w", pady=3, padx=(0, 6))

            st_per = DarkStepper(
                tbl,
                value=item_def["max_per_player"],
                min_val=1,
                max_val=8,
                width_chars=2,
                on_change=lambda _v, i=iid: self._on_item_changed(i),
            )
            st_per.grid(row=row_idx, column=2, pady=3)

            st_tbl = DarkStepper(
                tbl,
                value=item_def["max_on_table"],
                min_val=1,
                max_val=32,
                width_chars=2,
                on_change=lambda _v, i=iid: self._on_item_changed(i),
            )
            st_tbl.grid(row=row_idx, column=3, pady=3)

            self.item_rows[iid] = {
                "var": var,
                "label": lbl_name,
                "per": st_per,
                "table": st_tbl,
            }

        # 右栏：4 轮装填序列
        right_box = self._make_panel(mid)
        right_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        right = tk.Frame(right_box, bg=C_CARD)
        right.pack(fill="both", expand=True, padx=12, pady=10)

        rh = tk.Frame(right, bg=C_CARD)
        rh.pack(fill="x", pady=(0, 8))
        ttk.Label(rh, text="装填与发牌序列（4 轮循环）", style="Section.TLabel").pack(side="left")
        btn_rnd_all = tk.Label(
            rh,
            text="全部随机",
            bg=C_SURFACE,
            fg=C_FG_MUTED,
            font=("Microsoft YaHei UI", 8),
            padx=7,
            pady=2,
            cursor="hand2",
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        btn_rnd_all.pack(side="right")
        btn_rnd_all.bind("<Button-1>", lambda _e: self._seqs_reset_random())
        btn_rnd_all.bind("<Enter>", lambda _e: btn_rnd_all.configure(bg=C_SURFACE_HOVER, fg=C_FG))
        btn_rnd_all.bind("<Leave>", lambda _e: btn_rnd_all.configure(bg=C_SURFACE, fg=C_FG_MUTED))

        for sidx in range(4):
            scard = tk.Frame(right, bg=C_SUBCARD, highlightbackground=C_BORDER, highlightthickness=1)
            scard.pack(fill="x", pady=(0, 7))
            sin = tk.Frame(scard, bg=C_SUBCARD)
            sin.pack(fill="x", padx=10, pady=7)

            # 第一行：轮次 + 发道具
            sr1 = tk.Frame(sin, bg=C_SUBCARD)
            sr1.pack(fill="x", pady=(0, 5))
            tk.Label(
                sr1,
                text=f"第 {sidx + 1} 轮",
                bg=C_SUBCARD,
                fg=C_FG,
                font=("Microsoft YaHei UI", 9, "bold"),
                width=6,
                anchor="w",
            ).pack(side="left")

            tk.Label(sr1, text="发道具：", bg=C_SUBCARD, fg=C_FG_MUTED, font=("Microsoft YaHei UI", 9)).pack(side="left")
            item_rnd_var = tk.BooleanVar(value=True)
            chk_item_rnd = tk.Checkbutton(
                sr1,
                text="随机",
                variable=item_rnd_var,
                command=lambda idx=sidx: self._on_seq_item_rnd(idx),
                bg=C_SUBCARD,
                fg=C_FG,
                activebackground=C_SUBCARD,
                activeforeground=C_FG,
                selectcolor=C_SURFACE_DIM,
                font=("Microsoft YaHei UI", 9),
                bd=0,
                highlightthickness=0,
            )
            chk_item_rnd.pack(side="left", padx=(0, 8))

            st_items = DarkStepper(
                sr1,
                value=3,
                min_val=0,
                max_val=8,
                width_chars=2,
                on_change=lambda _v, idx=sidx: self._on_seq_items_step(idx),
            )
            st_items.pack(side="left")
            tk.Label(sr1, text="件", bg=C_SUBCARD, fg=C_FG_DIM, font=("Microsoft YaHei UI", 8)).pack(side="left", padx=(4, 0))

            # 第二行：子弹配比
            sr2 = tk.Frame(sin, bg=C_SUBCARD)
            sr2.pack(fill="x")
            tk.Label(sr2, text="弹夹：", bg=C_SUBCARD, fg=C_FG_MUTED, font=("Microsoft YaHei UI", 9), width=6, anchor="w").pack(side="left")

            shell_rnd_var = tk.BooleanVar(value=True)
            chk_shell_rnd = tk.Checkbutton(
                sr2,
                text="随机",
                variable=shell_rnd_var,
                command=lambda idx=sidx: self._on_seq_shell_rnd(idx),
                bg=C_SUBCARD,
                fg=C_FG,
                activebackground=C_SUBCARD,
                activeforeground=C_FG,
                selectcolor=C_SURFACE_DIM,
                font=("Microsoft YaHei UI", 9),
                bd=0,
                highlightthickness=0,
            )
            chk_shell_rnd.pack(side="left", padx=(0, 8))

            tk.Label(sr2, text="实", bg=C_SUBCARD, fg=C_LIVE, font=("Microsoft YaHei UI", 9, "bold")).pack(side="left", padx=(0, 3))
            st_live = DarkStepper(
                sr2,
                value=2,
                min_val=0,
                max_val=10,
                width_chars=2,
                fg=C_LIVE,
                on_change=lambda _v, idx=sidx: self._on_seq_shell_step(idx, "live"),
            )
            st_live.pack(side="left", padx=(0, 8))

            tk.Label(sr2, text="空", bg=C_SUBCARD, fg=C_BLANK, font=("Microsoft YaHei UI", 9, "bold")).pack(side="left", padx=(0, 3))
            st_blank = DarkStepper(
                sr2,
                value=2,
                min_val=0,
                max_val=10,
                width_chars=2,
                fg=C_BLANK,
                on_change=lambda _v, idx=sidx: self._on_seq_shell_step(idx, "blank"),
            )
            st_blank.pack(side="left")

            total_lbl = tk.Label(
                sr2,
                text="随机",
                bg=C_SUBCARD,
                fg=C_FG_DIM,
                font=("Consolas", 8),
                anchor="e",
            )
            total_lbl.pack(side="right")

            self.seq_rows.append(
                {
                    "item_rnd": item_rnd_var,
                    "st_items": st_items,
                    "shell_rnd": shell_rnd_var,
                    "st_live": st_live,
                    "st_blank": st_blank,
                    "total_lbl": total_lbl,
                }
            )

        # ---- 底部操作栏 ----
        foot = tk.Frame(root, bg=C_BG)
        foot.pack(fill="x")

        ttk.Button(foot, text="另存为预设…", style="Secondary.TButton", command=self._save_as_preset).pack(side="left", padx=(0, 6))
        self.btn_delete = ttk.Button(foot, text="删除当前预设", style="Secondary.TButton", command=self._delete_current_preset)
        self.btn_delete.pack(side="left", padx=(0, 6))
        ttk.Button(foot, text="恢复原版默认", style="Secondary.TButton", command=self._reset_default).pack(side="left")

        ttk.Button(foot, text="应用此规则", style="Primary.TButton", command=self._apply_and_close).pack(side="right", padx=(8, 0))
        ttk.Button(foot, text="取消", style="Secondary.TButton", command=self.destroy).pack(side="right")

    def _fit_and_center(self, parent: tk.Tk) -> None:
        self.update_idletasks()
        w = max(780, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, min(sw - w, px))
        y = max(0, min(sh - h, py))
        self.geometry(f"{w}x{h}+{x}+{y}")

    # ---- 回合数据读写与同步 ----
    def _current_round(self) -> dict[str, Any]:
        return self.config_data["round_property_array"][self.editing_round]

    def _sync_if_needed(self) -> None:
        if not self.sync_rounds_var.get():
            return
        src = self._current_round()
        for ridx in range(3):
            if ridx == self.editing_round:
                continue
            cloned = copy.deepcopy(src)
            cloned["round_index"] = ridx
            self.config_data["round_property_array"][ridx] = cloned

    def _on_rounds_changed(self) -> None:
        n = self.rounds_var.get()
        self.config_data["number_of_rounds"] = n
        if self.editing_round >= n:
            self.editing_round = n - 1
            self._load_round_to_ui()
        self._refresh_tabs()

    def _on_sync_toggled(self) -> None:
        if self.sync_rounds_var.get():
            self._sync_if_needed()
            self.editing_round = 0
            self._load_round_to_ui()
        self._refresh_tabs()

    def _select_round(self, idx: int) -> None:
        if self.sync_rounds_var.get() or idx >= self.rounds_var.get():
            return
        self.editing_round = idx
        self._load_round_to_ui()
        self._refresh_tabs()

    def _refresh_tabs(self) -> None:
        n = self.rounds_var.get()
        sync = self.sync_rounds_var.get()
        for i, tab in enumerate(self.tab_buttons):
            if sync:
                if i == 0:
                    tab.configure(
                        text="全部回合通用",
                        bg=C_ACCENT,
                        fg="#ffffff",
                        highlightbackground=C_ACCENT,
                        cursor="arrow",
                    )
                else:
                    tab.configure(
                        text=f"第 {i + 1} 回合（同步）",
                        bg=C_SURFACE_DIM,
                        fg=C_FG_DIM,
                        highlightbackground=C_BORDER,
                        cursor="arrow",
                    )
            else:
                if i >= n:
                    tab.configure(
                        text=f"第 {i + 1} 回合（未用）",
                        bg=C_SURFACE_DIM,
                        fg=C_FG_DIM,
                        highlightbackground=C_BORDER,
                        cursor="arrow",
                    )
                elif i == self.editing_round:
                    tab.configure(
                        text=f"第 {i + 1} 回合",
                        bg=C_ACCENT,
                        fg="#ffffff",
                        highlightbackground=C_ACCENT,
                        cursor="hand2",
                    )
                else:
                    tab.configure(
                        text=f"第 {i + 1} 回合",
                        bg=C_SURFACE,
                        fg=C_FG,
                        highlightbackground=C_BORDER,
                        cursor="hand2",
                    )
        self.round_hint_lbl.configure(
            text="当前修改将自动应用到全部回合" if sync else f"正在单独编辑第 {self.editing_round + 1} 回合"
        )

    def _load_round_to_ui(self) -> None:
        self._updating_ui = True
        try:
            r = self._current_round()
            # 血量
            sh = int(r["starting_health"])
            is_rand_hp = sh <= 0
            self.hp_random_var.set(is_rand_hp)
            self.hp_stepper.set_value(4 if is_rand_hp else sh)
            self.hp_stepper.set_enabled(not is_rand_hp)
            self._render_hp_visual()

            # 道具池
            by_id = {it["item_id"]: it for it in r["item_properties"]}
            for item_def in ITEM_DEFS:
                iid = item_def["id"]
                it = by_id[iid]
                row = self.item_rows[iid]
                on = bool(it["is_ingame"])
                row["var"].set(on)
                row["label"].configure(fg=C_FG if on else C_FG_DIM)
                row["per"].set_value(int(it["max_per_player"]))
                row["table"].set_value(int(it["max_on_table"]))
                row["per"].set_enabled(on)
                row["table"].set_enabled(on)

            # 4 轮装填
            for sidx in range(4):
                sq = r["shell_load_properties"][sidx]
                row = self.seq_rows[sidx]

                ni = int(sq["number_of_items"])
                is_rand_i = ni < 0
                row["item_rnd"].set(is_rand_i)
                row["st_items"].set_value(3 if is_rand_i else ni)
                row["st_items"].set_enabled(not is_rand_i)

                nl = int(sq["number_of_lives"])
                nb = int(sq["number_of_blanks"])
                is_rand_s = nl < 0 or nb < 0
                row["shell_rnd"].set(is_rand_s)
                if is_rand_s:
                    row["st_live"].set_value(2, min_val=0, max_val=10)
                    row["st_blank"].set_value(2, min_val=0, max_val=10)
                    row["st_live"].set_enabled(False)
                    row["st_blank"].set_enabled(False)
                    row["total_lbl"].configure(text="原版弹池", fg=C_FG_DIM)
                else:
                    self._apply_shell_bounds(sidx, nl, nb)
        finally:
            self._updating_ui = False

    def _render_hp_visual(self) -> None:
        if self.hp_random_var.get():
            self.hp_visual.configure(text="? 格电量", fg=C_FG_DIM)
        else:
            v = self.hp_stepper.get_value()
            self.hp_visual.configure(text="⚡" * v + f"  ({v} 点)", fg=C_HP)

    # ---- 血量回调 ----
    def _on_hp_random_toggled(self) -> None:
        if self._updating_ui:
            return
        is_rand = self.hp_random_var.get()
        self.hp_stepper.set_enabled(not is_rand)
        self._current_round()["starting_health"] = -1 if is_rand else self.hp_stepper.get_value()
        self._render_hp_visual()
        self._sync_if_needed()

    def _on_hp_step_changed(self, val: int) -> None:
        if self._updating_ui:
            return
        self._current_round()["starting_health"] = val
        self._render_hp_visual()
        self._sync_if_needed()

    # ---- 道具回调 ----
    def _on_item_changed(self, item_id: int) -> None:
        if self._updating_ui:
            return
        row = self.item_rows[item_id]
        on = bool(row["var"].get())
        row["label"].configure(fg=C_FG if on else C_FG_DIM)
        row["per"].set_enabled(on)
        row["table"].set_enabled(on)
        for it in self._current_round()["item_properties"]:
            if it["item_id"] == item_id:
                it["is_ingame"] = on
                it["max_per_player"] = row["per"].get_value()
                it["max_on_table"] = row["table"].get_value()
                break
        self._sync_if_needed()

    def _items_toggle_all(self, state: bool) -> None:
        for it in self._current_round()["item_properties"]:
            it["is_ingame"] = state
        self._sync_if_needed()
        self._load_round_to_ui()

    def _items_reset_limits(self) -> None:
        for it in self._current_round()["item_properties"]:
            dflt = ITEM_DEF_BY_ID[it["item_id"]]
            it["max_per_player"] = dflt["max_per_player"]
            it["max_on_table"] = dflt["max_on_table"]
        self._sync_if_needed()
        self._load_round_to_ui()

    # ---- 装填序列回调 ----
    def _apply_shell_bounds(self, sidx: int, nl: int, nb: int) -> None:
        row = self.seq_rows[sidx]
        min_live = 1 if nb == 0 else 0
        min_blank = 1 if nl == 0 else 0
        max_live = 10 - nb
        max_blank = 10 - nl
        row["st_live"].set_enabled(True)
        row["st_blank"].set_enabled(True)
        row["st_live"].set_value(nl, min_val=min_live, max_val=max_live)
        row["st_blank"].set_value(nb, min_val=min_blank, max_val=max_blank)
        total = nl + nb
        color = "#fbbf24" if nl == 0 else C_FG_MUTED
        row["total_lbl"].configure(text=f"共 {total}/10 发", fg=color)

    def _on_seq_item_rnd(self, sidx: int) -> None:
        if self._updating_ui:
            return
        row = self.seq_rows[sidx]
        is_rand = row["item_rnd"].get()
        row["st_items"].set_enabled(not is_rand)
        self._current_round()["shell_load_properties"][sidx]["number_of_items"] = (
            -1 if is_rand else row["st_items"].get_value()
        )
        self._sync_if_needed()

    def _on_seq_items_step(self, sidx: int) -> None:
        if self._updating_ui:
            return
        self._current_round()["shell_load_properties"][sidx]["number_of_items"] = (
            self.seq_rows[sidx]["st_items"].get_value()
        )
        self._sync_if_needed()

    def _on_seq_shell_rnd(self, sidx: int) -> None:
        if self._updating_ui:
            return
        row = self.seq_rows[sidx]
        sq = self._current_round()["shell_load_properties"][sidx]
        if row["shell_rnd"].get():
            sq["number_of_lives"] = -1
            sq["number_of_blanks"] = -1
            row["st_live"].set_enabled(False)
            row["st_blank"].set_enabled(False)
            row["total_lbl"].configure(text="原版弹池", fg=C_FG_DIM)
        else:
            nl, nb = 2, 2
            sq["number_of_lives"] = nl
            sq["number_of_blanks"] = nb
            self._apply_shell_bounds(sidx, nl, nb)
        self._sync_if_needed()

    def _on_seq_shell_step(self, sidx: int, which: str) -> None:
        if self._updating_ui:
            return
        row = self.seq_rows[sidx]
        nl = row["st_live"].get_value()
        nb = row["st_blank"].get_value()
        if nl + nb < 1:
            if which == "live":
                nl = 1
            else:
                nb = 1
        elif nl + nb > 10:
            if which == "live":
                nb = 10 - nl
            else:
                nl = 10 - nb
        sq = self._current_round()["shell_load_properties"][sidx]
        sq["number_of_lives"] = nl
        sq["number_of_blanks"] = nb
        self._apply_shell_bounds(sidx, nl, nb)
        self._sync_if_needed()

    def _seqs_reset_random(self) -> None:
        for sq in self._current_round()["shell_load_properties"]:
            sq["number_of_items"] = -1
            sq["number_of_lives"] = -1
            sq["number_of_blanks"] = -1
        self._sync_if_needed()
        self._load_round_to_ui()

    # ---- 预设保存 / 删除 / 重置 / 应用 ----
    def _refresh_delete_btn(self) -> None:
        cur_name = self.saved_as_name or self.store.selected_name
        can_del = cur_name in self.store.custom_presets
        self.btn_delete.configure(state="normal" if can_del else "disabled")

    def _save_as_preset(self) -> None:
        default_name = self.store.selected_name if self.store.selected_name in self.store.custom_presets else ""
        name = simpledialog.askstring(
            "另存为预设",
            "输入自定义预设名称（保存在 BotTable/presets.json）：",
            initialvalue=default_name,
            parent=self,
        )
        if name is None:
            return
        ok, err = self.store.save_custom_preset(name, self.config_data)
        if not ok:
            messagebox.showwarning("无法保存预设", err, parent=self)
            return
        self.saved_as_name = name.strip()
        self._refresh_delete_btn()
        messagebox.showinfo("预设已保存", f"已保存为「{self.saved_as_name}」。", parent=self)

    def _delete_current_preset(self) -> None:
        target = self.saved_as_name or self.store.selected_name
        if target not in self.store.custom_presets:
            return
        if not messagebox.askyesno("删除预设", f"确定要删除自定义预设「{target}」吗？", parent=self):
            return
        self.store.delete_custom_preset(target)
        self.saved_as_name = None
        self.config_data = copy.deepcopy(self.store.working_config)
        self.rounds_var.set(self.config_data["number_of_rounds"])
        self.sync_rounds_var.set(rounds_are_identical(self.config_data))
        self.editing_round = 0
        self._load_round_to_ui()
        self._refresh_tabs()
        self._refresh_delete_btn()

    def _reset_default(self) -> None:
        self.config_data = make_default_customization()
        self.saved_as_name = None
        self.rounds_var.set(3)
        self.sync_rounds_var.set(True)
        self.editing_round = 0
        self._load_round_to_ui()
        self._refresh_tabs()

    def _apply_and_close(self) -> None:
        warns = check_deadlock_warnings(self.config_data)
        if warns:
            ans = messagebox.askyesno(
                "死局风险提示",
                "\n".join(warns) + "\n\n仍要应用这套规则吗？",
                parent=self,
            )
            if not ans:
                return
        self.on_apply(normalize_customization(self.config_data), self.saved_as_name)
        self.destroy()
