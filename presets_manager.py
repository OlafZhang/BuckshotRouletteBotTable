"""恶魔轮盘 Bot 牌桌 —— 对局规则预设数据模型与持久化管理。

数据结构与游戏原版 `GlobalVariables.active_match_customization_dictionary` 100% 对齐：
{
    "number_of_rounds": 1..3,
    "skipping_intro": bool,
    "round_property_array": [
        {
            "round_index": 0..2,
            "starting_health": -1 (随机) | 1..6,
            "item_properties": [
                {"item_id": int, "max_per_player": 1..8, "max_on_table": 1..32, "is_ingame": bool},
                ...
            ],
            "shell_load_properties": [
                {"sequence_index": 0..3, "number_of_blanks": -1|0..10, "number_of_lives": -1|0..10, "number_of_items": -1|0..8},
                ...
            ]
        },
        ...
    ]
}
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any

BASE = os.path.dirname(os.path.abspath(__file__))
PRESETS_FILE = os.path.join(BASE, "presets.json")

# 原版多人模式全部 9 种道具（顺序与默认上限严格对应 MP_MatchCustomization.gd）
ITEM_DEFS: list[dict[str, Any]] = [
    {"id": 1, "name": "手锯", "hint": "伤害翻倍", "max_per_player": 2, "max_on_table": 32},
    {"id": 2, "name": "放大镜", "hint": "查看当前弹", "max_per_player": 2, "max_on_table": 32},
    {"id": 3, "name": "干扰器", "hint": "跳过目标回合", "max_per_player": 1, "max_on_table": 1},
    {"id": 4, "name": "香烟", "hint": "恢复 1 点血", "max_per_player": 1, "max_on_table": 32},
    {"id": 5, "name": "啤酒", "hint": "退掉当前弹", "max_per_player": 8, "max_on_table": 32},
    {"id": 6, "name": "一次性电话", "hint": "预告后续弹", "max_per_player": 8, "max_on_table": 32},
    {"id": 8, "name": "肾上腺素", "hint": "偷取对手道具", "max_per_player": 4, "max_on_table": 32},
    {"id": 9, "name": "逆变器", "hint": "反转实空属性", "max_per_player": 4, "max_on_table": 32},
    {"id": 10, "name": "遥控器", "hint": "3人+ 反转顺序", "max_per_player": 1, "max_on_table": 2},
]

ITEM_DEF_BY_ID: dict[int, dict[str, Any]] = {d["id"]: d for d in ITEM_DEFS}


def make_default_round(round_index: int) -> dict[str, Any]:
    return {
        "round_index": int(round_index),
        "starting_health": -1,
        "item_properties": [
            {
                "item_id": d["id"],
                "max_per_player": d["max_per_player"],
                "max_on_table": d["max_on_table"],
                "is_ingame": True,
            }
            for d in ITEM_DEFS
        ],
        "shell_load_properties": [
            {
                "sequence_index": seq_idx,
                "number_of_blanks": -1,
                "number_of_lives": -1,
                "number_of_items": -1,
            }
            for seq_idx in range(4)
        ],
    }


def make_default_customization() -> dict[str, Any]:
    return {
        "number_of_rounds": 3,
        "skipping_intro": True,
        "round_property_array": [make_default_round(i) for i in range(3)],
    }


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        iv = int(val)
    except Exception:
        return default
    return max(lo, min(hi, iv))


def normalize_customization(raw: dict[str, Any] | None) -> dict[str, Any]:
    """将任意输入规范化为严格合法、可直接注入原版 Godot 的字典结构。"""
    base = make_default_customization()
    if not isinstance(raw, dict):
        return base

    base["number_of_rounds"] = _clamp_int(raw.get("number_of_rounds", 3), 1, 3, 3)
    base["skipping_intro"] = bool(raw.get("skipping_intro", True))

    raw_rounds = raw.get("round_property_array")
    by_ridx: dict[int, dict[str, Any]] = {}
    if isinstance(raw_rounds, list):
        for r in raw_rounds:
            if isinstance(r, dict):
                ridx = _clamp_int(r.get("round_index", -1), 0, 2, -1)
                if ridx in (0, 1, 2):
                    by_ridx[ridx] = r

    for ridx in range(3):
        src_r = by_ridx.get(ridx)
        dst_r = base["round_property_array"][ridx]
        if not src_r:
            continue

        sh = src_r.get("starting_health", -1)
        try:
            sh_i = int(sh)
        except Exception:
            sh_i = -1
        dst_r["starting_health"] = -1 if sh_i <= 0 else max(1, min(6, sh_i))

        # 道具池
        src_items = src_r.get("item_properties")
        item_map: dict[int, dict[str, Any]] = {}
        if isinstance(src_items, list):
            for it in src_items:
                if isinstance(it, dict) and "item_id" in it:
                    try:
                        iid = int(it["item_id"])
                    except Exception:
                        continue
                    item_map[iid] = it
        for dst_it in dst_r["item_properties"]:
            iid = dst_it["item_id"]
            src_it = item_map.get(iid)
            if not src_it:
                continue
            dflt = ITEM_DEF_BY_ID[iid]
            dst_it["is_ingame"] = bool(src_it.get("is_ingame", True))
            dst_it["max_per_player"] = _clamp_int(src_it.get("max_per_player", dflt["max_per_player"]), 1, 8, dflt["max_per_player"])
            dst_it["max_on_table"] = _clamp_int(src_it.get("max_on_table", dflt["max_on_table"]), 1, 32, dflt["max_on_table"])

        # 装填序列
        src_seqs = src_r.get("shell_load_properties")
        seq_map: dict[int, dict[str, Any]] = {}
        if isinstance(src_seqs, list):
            for sq in src_seqs:
                if isinstance(sq, dict) and "sequence_index" in sq:
                    sidx = _clamp_int(sq.get("sequence_index", -1), 0, 3, -1)
                    if sidx in (0, 1, 2, 3):
                        seq_map[sidx] = sq
        for dst_sq in dst_r["shell_load_properties"]:
            src_sq = seq_map.get(dst_sq["sequence_index"])
            if not src_sq:
                continue
            try:
                ni = int(src_sq.get("number_of_items", -1))
            except Exception:
                ni = -1
            dst_sq["number_of_items"] = -1 if ni < 0 else min(8, ni)

            try:
                nl = int(src_sq.get("number_of_lives", -1))
                nb = int(src_sq.get("number_of_blanks", -1))
            except Exception:
                nl, nb = -1, -1

            if nl < 0 or nb < 0:
                dst_sq["number_of_lives"] = -1
                dst_sq["number_of_blanks"] = -1
            else:
                nl = max(0, min(10, nl))
                nb = max(0, min(10, nb))
                if nl + nb == 0:
                    nl = 1
                elif nl + nb > 10:
                    nb = max(0, 10 - nl)
                dst_sq["number_of_lives"] = nl
                dst_sq["number_of_blanks"] = nb

    return base


def rounds_are_identical(cfg: dict[str, Any]) -> bool:
    """判断 3 个回合是否共享完全相同的血量/道具/装填规则。"""
    rounds = cfg.get("round_property_array", [])
    if len(rounds) < 3:
        return True
    def _strip(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "starting_health": r["starting_health"],
            "item_properties": r["item_properties"],
            "shell_load_properties": r["shell_load_properties"],
        }
    r0 = _strip(rounds[0])
    return _strip(rounds[1]) == r0 and _strip(rounds[2]) == r0


def is_default_rule(cfg: dict[str, Any]) -> bool:
    """忽略 skipping_intro，判断对局规则是否与原版默认完全一致。"""
    a = copy.deepcopy(normalize_customization(cfg))
    b = make_default_customization()
    a["skipping_intro"] = True
    b["skipping_intro"] = True
    return a == b


def _build_builtin_presets() -> dict[str, dict[str, Any]]:
    presets: dict[str, dict[str, Any]] = {}

    # 1. 原版标准规则
    presets["原版标准规则"] = make_default_customization()

    # 2. 纯枪法 · 零道具
    no_items = make_default_customization()
    for r in no_items["round_property_array"]:
        for it in r["item_properties"]:
            it["is_ingame"] = False
        for sq in r["shell_load_properties"]:
            sq["number_of_items"] = 0
    presets["纯枪法 · 零道具"] = no_items

    # 3. 道具狂欢 · 满配桌
    party = make_default_customization()
    for r in party["round_property_array"]:
        r["starting_health"] = 5
        for it in r["item_properties"]:
            iid = it["item_id"]
            if iid == 1:
                it["max_per_player"], it["max_on_table"] = 4, 32
            elif iid == 3:
                it["max_per_player"], it["max_on_table"] = 2, 4
            elif iid == 4:
                it["max_per_player"], it["max_on_table"] = 2, 32
            elif iid == 8:
                it["max_per_player"], it["max_on_table"] = 6, 32
        for sq in r["shell_load_properties"]:
            sq["number_of_items"] = 6
    presets["道具狂欢 · 满配桌"] = party

    # 4. 一血生死局
    one_hp = make_default_customization()
    for r in one_hp["round_property_array"]:
        r["starting_health"] = 1
        for it in r["item_properties"]:
            if it["item_id"] in (1, 4):  # 1 血下香烟与手锯无意义，禁用更紧凑
                it["is_ingame"] = False
    presets["一血生死局"] = one_hp

    # 5. 侦察与算计
    mind = make_default_customization()
    keep_ids = {2, 5, 6, 9, 10}
    for r in mind["round_property_array"]:
        for it in r["item_properties"]:
            it["is_ingame"] = it["item_id"] in keep_ids
        for sq in r["shell_load_properties"]:
            sq["number_of_items"] = 4
    presets["侦察与算计"] = mind

    return presets


BUILTIN_PRESETS: dict[str, dict[str, Any]] = _build_builtin_presets()
BUILTIN_NAMES: list[str] = list(BUILTIN_PRESETS.keys())


def summarize_customization(cfg: dict[str, Any]) -> str:
    """生成单行清晰的人话规则摘要，用于主启动器展示。"""
    c = normalize_customization(cfg)
    n_rounds = c["number_of_rounds"]
    active_rounds = c["round_property_array"][:n_rounds]

    # 血量描述
    hps = {r["starting_health"] for r in active_rounds}
    if hps == {-1}:
        hp_str = "随机血量"
    elif len(hps) == 1:
        hp_str = f"固定 {next(iter(hps))} 血"
    else:
        hp_str = "分回合血量"

    # 道具启用数
    enabled_counts = [sum(1 for it in r["item_properties"] if it["is_ingame"]) for r in active_rounds]
    if len(set(enabled_counts)) == 1:
        ec = enabled_counts[0]
        item_str = "禁用道具" if ec == 0 else (f"全道具({ec}/9)" if ec == 9 else f"{ec}/9 道具")
    else:
        item_str = f"分回合道具({min(enabled_counts)}–{max(enabled_counts)}/9)"

    # 装填/发牌
    all_rand_shells = all(
        sq["number_of_lives"] == -1 or sq["number_of_blanks"] == -1
        for r in active_rounds
        for sq in r["shell_load_properties"]
    )
    item_nums = {sq["number_of_items"] for r in active_rounds for sq in r["shell_load_properties"]}
    if item_nums == {-1}:
        deal_str = "随机发牌"
    elif len(item_nums) == 1:
        v = next(iter(item_nums))
        deal_str = "不发道具" if v == 0 else f"每轮 {v} 件"
    else:
        deal_str = "定制发牌"

    shell_str = "随机弹夹" if all_rand_shells else "定制弹夹"
    return f"{n_rounds} 回合 · {hp_str} · {item_str} · {deal_str} · {shell_str}"


def check_deadlock_warnings(cfg: dict[str, Any]) -> list[str]:
    """检测可能导致死局或极难结束的对局配置，返回温和警告列表。"""
    c = normalize_customization(cfg)
    warns: list[str] = []
    for ridx in range(c["number_of_rounds"]):
        r = c["round_property_array"][ridx]
        inv_on = any(it["item_id"] == 9 and it["is_ingame"] for it in r["item_properties"])
        seqs = r["shell_load_properties"]
        no_items_dealt = all(sq["number_of_items"] == 0 for sq in seqs)
        all_zero_live = all(
            sq["number_of_lives"] == 0 and sq["number_of_blanks"] > 0
            for sq in seqs
        )
        if all_zero_live and (not inv_on or no_items_dealt):
            warns.append(f"第 {ridx + 1} 回合全部 4 轮均为 0 实弹且无法获得逆变器，场上将无人掉血导致无法结束回合。")
    return warns


class PresetStore:
    """管理内置预设 + 用户本地 presets.json 自定义预设与最近使用状态。"""

    def __init__(self, path: str = PRESETS_FILE) -> None:
        self.path = path
        self.custom_presets: dict[str, dict[str, Any]] = {}
        self.selected_name: str = BUILTIN_NAMES[0]
        self.working_config: dict[str, Any] = copy.deepcopy(BUILTIN_PRESETS[BUILTIN_NAMES[0]])
        self.load()

    def load(self) -> None:
        self.custom_presets = {}
        self.selected_name = BUILTIN_NAMES[0]
        self.working_config = copy.deepcopy(BUILTIN_PRESETS[BUILTIN_NAMES[0]])
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return
        if not isinstance(data, dict):
            return

        raw_custom = data.get("custom_presets")
        if isinstance(raw_custom, dict):
            for name, cfg in raw_custom.items():
                clean_name = str(name).strip()
                if clean_name and clean_name not in BUILTIN_PRESETS and isinstance(cfg, dict):
                    self.custom_presets[clean_name] = normalize_customization(cfg)

        sel = str(data.get("selected_name", BUILTIN_NAMES[0])).strip()
        if sel in BUILTIN_PRESETS or sel in self.custom_presets:
            self.selected_name = sel
        elif sel == "自定义（未保存）":
            self.selected_name = sel

        raw_work = data.get("working_config")
        if isinstance(raw_work, dict):
            self.working_config = normalize_customization(raw_work)
        else:
            self.working_config = self.get_preset(self.selected_name)

    def save(self) -> None:
        payload = {
            "version": 1,
            "selected_name": self.selected_name,
            "working_config": normalize_customization(self.working_config),
            "custom_presets": {
                k: normalize_customization(v) for k, v in self.custom_presets.items()
            },
        }
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def all_names(self) -> list[str]:
        names = list(BUILTIN_NAMES) + sorted(self.custom_presets.keys())
        if self.selected_name == "自定义（未保存）":
            names.append("自定义（未保存）")
        return names

    def is_builtin(self, name: str) -> bool:
        return name in BUILTIN_PRESETS

    def get_preset(self, name: str) -> dict[str, Any]:
        if name in BUILTIN_PRESETS:
            return copy.deepcopy(BUILTIN_PRESETS[name])
        if name in self.custom_presets:
            return copy.deepcopy(self.custom_presets[name])
        return copy.deepcopy(self.working_config)

    def select_preset(self, name: str) -> dict[str, Any]:
        if name in BUILTIN_PRESETS or name in self.custom_presets:
            self.selected_name = name
            self.working_config = self.get_preset(name)
            self.save()
        return copy.deepcopy(self.working_config)

    def set_working_config(self, cfg: dict[str, Any], *, matched_name: str | None = None) -> None:
        norm = normalize_customization(cfg)
        self.working_config = norm
        if matched_name and (matched_name in BUILTIN_PRESETS or matched_name in self.custom_presets):
            self.selected_name = matched_name
        else:
            # 尝试匹配已有预设（忽略 skipping_intro）
            found = None
            cmp_a = copy.deepcopy(norm)
            cmp_a["skipping_intro"] = True
            for name in list(BUILTIN_NAMES) + sorted(self.custom_presets.keys()):
                cmp_b = self.get_preset(name)
                cmp_b["skipping_intro"] = True
                if cmp_a == cmp_b:
                    found = name
                    break
            self.selected_name = found if found else "自定义（未保存）"
        self.save()

    def save_custom_preset(self, name: str, cfg: dict[str, Any]) -> tuple[bool, str]:
        clean = name.strip()
        if not clean:
            return False, "预设名称不能为空。"
        if clean in BUILTIN_PRESETS or clean == "自定义（未保存）":
            return False, f"「{clean}」是系统保留名称，请换一个名字。"
        if len(clean) > 32:
            return False, "预设名称最多 32 个字符。"
        norm = normalize_customization(cfg)
        self.custom_presets[clean] = norm
        self.selected_name = clean
        self.working_config = copy.deepcopy(norm)
        self.save()
        return True, ""

    def delete_custom_preset(self, name: str) -> bool:
        if name not in self.custom_presets:
            return False
        del self.custom_presets[name]
        if self.selected_name == name:
            self.selected_name = BUILTIN_NAMES[0]
            self.working_config = copy.deepcopy(BUILTIN_PRESETS[BUILTIN_NAMES[0]])
        self.save()
        return True
