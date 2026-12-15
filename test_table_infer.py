"""Contrast test: old (>=) vs new (== with exact count) inference guard."""

import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

UNKNOWN, LIVE, BLANK = 0, 1, 2


def infer(table, live, blank, new):
    t = [dict(x) for x in table]
    if any(it["flipped"] % 2 == 1 for it in t):
        return t
    kl = sum(1 for it in t if it["value"] == LIVE)
    kb = sum(1 for it in t if it["value"] == BLANK)
    unk = sum(1 for it in t if it["value"] == UNKNOWN)
    if unk <= 0:
        return t
    if not new:
        if kl >= live:
            for it in t:
                if it["value"] == UNKNOWN:
                    it["value"] = BLANK
        elif kb >= blank:
            for it in t:
                if it["value"] == UNKNOWN:
                    it["value"] = LIVE
        return t
    if kl > live or kb > blank:
        return t
    if kl == live and unk == blank - kb:
        for it in t:
            if it["value"] == UNKNOWN:
                it["value"] = BLANK
    elif kb == blank and unk == live - kl:
        for it in t:
            if it["value"] == UNKNOWN:
                it["value"] = LIVE
    return t


def wrong(out, truth, before):
    """只统计"本来未知、被 infer 新标成确定值、且与真实不符"的位数。"""
    return sum(
        1
        for it, r, b in zip(out, truth, before)
        if b == UNKNOWN and it["value"] != UNKNOWN and it["value"] != r
    )


def cells(vals):
    return [{"value": v, "flipped": 0} for v in vals]


CASES = [
    ("belief all zero, table still has unknown slots", [0, 0, 0, 0], [1, 2, 1, 2], 0, 0),
    ("belief.live cut to 0, real still has live", [0, 0, 0], [1, 1, 2], 0, 2),
    ("belief.blank cut to 0, real still has blank", [0, 0, 0], [2, 2, 1], 2, 0),
    ("known counts exceed belief (desynced)", [1, 1, 0], [1, 2, 2], 1, 2),
    ("normal: all lives marked, rest are blanks", [1, 1, 0], [1, 1, 2], 2, 1),
    ("normal: all blanks marked, rest are lives", [2, 2, 0], [2, 2, 1], 2, 1),
]

print("%-46s %8s %8s" % ("case", "old_wrong", "new_wrong"))
print("-" * 66)
ot = nt = 0
for name, tbl, truth, live, blank in CASES:
    o = wrong(infer(cells(tbl), live, blank, False), truth, tbl)
    n = wrong(infer(cells(tbl), live, blank, True), truth, tbl)
    ot += o
    nt += n
    print("%-46s %8d %8d" % (name, o, n))
print("-" * 66)
print("%-46s %8d %8d" % ("TOTAL", ot, nt))

if nt > 0:
    print("\nFAIL：新版推断把 %d 个未知位标错，回归测试不通过" % nt)
    raise SystemExit(1)
print("\nOK：新版推断没有新增错误标注")


# ---- 统一原始坐标系（逆变器 / 放大镜 / 退弹）回归测试 ----
class SeatBelief:
    """与 mods/bot_driver.gd 保持 1:1 等价的信念状态机，用于离线回归验证。"""

    def __init__(self, live: int, blank: int):
        self.live = live
        self.blank = blank
        self.unreliable = False
        self.table = [{"value": UNKNOWN, "src": "", "flipped": 0} for _ in range(live + blank)]
        self.infer()

    def mark_unreliable(self):
        self.unreliable = True
        for x in self.table:
            if x["src"] == "inference":
                x["value"] = UNKNOWN
                x["src"] = ""

    def infer(self):
        if self.unreliable:
            return
        t = self.table
        if not t:
            return
        kl = sum(1 for it in t if it["value"] == LIVE)
        kb = sum(1 for it in t if it["value"] == BLANK)
        unk = sum(1 for it in t if it["value"] == UNKNOWN)
        if kl > self.live or kb > self.blank:
            for x in t:
                x["value"] = UNKNOWN
                x["src"] = ""
            return
        if unk <= 0:
            return
        if kl == self.live and unk == self.blank - kb:
            for it in t:
                if it["value"] == UNKNOWN:
                    it["value"] = BLANK
                    it["src"] = "inference"
        elif kb == self.blank and unk == self.live - kl:
            for it in t:
                if it["value"] == UNKNOWN:
                    it["value"] = LIVE
                    it["src"] = "inference"

    def invert(self):
        if self.table:
            self.table[0]["flipped"] += 1
        self.infer()

    def miss_invert(self):
        self.mark_unreliable()

    def magnifier(self, seen_actual: int):
        assert self.table
        flipped0 = (self.table[0]["flipped"] % 2) == 1
        orig_val = (BLANK if seen_actual == LIVE else LIVE) if flipped0 else seen_actual
        self.table[0]["value"] = orig_val
        self.table[0]["src"] = "magnifier"
        self.infer()

    def eject(self, actual_shell: int):
        flipped0 = bool(self.table) and (self.table[0]["flipped"] % 2 == 1)
        if actual_shell == LIVE:
            if flipped0:
                self.blank = max(0, self.blank - 1)
            else:
                self.live = max(0, self.live - 1)
        elif actual_shell == BLANK:
            if flipped0:
                self.live = max(0, self.live - 1)
            else:
                self.blank = max(0, self.blank - 1)
        self.table = self.table[1:]
        self.infer()

    def actual0(self) -> int:
        if not self.table:
            return UNKNOWN
        v = self.table[0]["value"]
        if v == UNKNOWN:
            if self.unreliable:
                return UNKNOWN
            if self.live <= 0 and self.blank > 0:
                v = BLANK
            elif self.blank <= 0 and self.live > 0:
                v = LIVE
            else:
                return UNKNOWN
        if self.table[0]["flipped"] % 2 == 1:
            return BLANK if v == LIVE else LIVE
        return v

    def p_live(self) -> float:
        act = self.actual0()
        if act != UNKNOWN:
            return 1.0 if act == LIVE else 0.0
        flipped0 = bool(self.table) and (self.table[0]["flipped"] % 2 == 1)
        kl_later = sum(1 for it in self.table[1:] if it["value"] == LIVE)
        kb_later = sum(1 for it in self.table[1:] if it["value"] == BLANK)
        rl = max(0, self.live - kl_later)
        rb = max(0, self.blank - kb_later)
        tot = rl + rb
        p = (rl / tot) if tot > 0 else 0.5
        if flipped0:
            p = 1.0 - p
        if self.unreliable:
            p = max(0.05, min(0.95, 0.5 + (p - 0.5) * 0.65))
        return p

    def has_unknown_phone_target(self) -> bool:
        n = len(self.table)
        if n <= 2:
            return False
        hi = min(n - 1, 6)
        for idx in range(2, hi + 1):
            if self.table[idx]["value"] == UNKNOWN:
                return True
        return False

    def believes_all_remaining_blank(self) -> bool:
        n = len(self.table)
        if n <= 0:
            return False
        for i in range(n):
            v = self.table[i]["value"]
            if v == UNKNOWN:
                if self.unreliable:
                    return False
                if self.live <= 0 and self.blank > 0 and self.live + self.blank > i:
                    v = BLANK
                elif self.blank <= 0 and self.live > 0 and self.live + self.blank > i:
                    v = LIVE
                else:
                    return False
            flipped = (self.table[i]["flipped"] % 2) == 1
            actual = (BLANK if v == LIVE else LIVE) if flipped else v
            if actual != BLANK:
                return False
        return True


def remote_is_beneficial(alive: list[int], me: int, target: int, order: str, target_will_skip: bool = False) -> bool:
    if len(alive) < 3 or me not in alive or target not in alive or target == me:
        return False
    if target_will_skip:
        return False
    n = len(alive)
    idx_t = alive.index(me)
    idx_target = alive.index(target)
    steps_cur = (idx_target - idx_t + n) % n if order == "CW" else (idx_t - idx_target + n) % n
    steps_rev = n - steps_cur
    return steps_rev > steps_cur


def _run_inverter_tests():
    # 1) 旁观者首发未知（1实2空），对手把空包翻成实弹打出 -> 剩 1实1空，绝不误推全空包
    b = SeatBelief(1, 2)
    b.invert()
    assert abs(b.p_live() - (2 / 3)) < 1e-6, f"未知弹翻转概率应为 2/3，实得 {b.p_live()}"
    b.eject(LIVE)
    assert (b.live, b.blank) == (1, 1), f"旁观者应剩 1实1空，实得 {(b.live, b.blank)}"
    assert b.actual0() == UNKNOWN and abs(b.p_live() - 0.5) < 1e-6

    # 2) 未知弹翻转概率取反（3实1空：原 0.75 -> 翻1次 0.25 -> 翻2次 0.75）
    b2 = SeatBelief(3, 1)
    assert abs(b2.p_live() - 0.75) < 1e-6
    b2.invert()
    assert abs(b2.p_live() - 0.25) < 1e-6
    b2.invert()
    assert abs(b2.p_live() - 0.75) < 1e-6

    # 3) 先逆变器、后放大镜看到当前实际是实弹 -> 不被二次取反
    b3 = SeatBelief(2, 2)
    b3.invert()
    b3.magnifier(LIVE)
    assert b3.table[0]["value"] == BLANK and b3.table[0]["flipped"] == 1
    assert b3.actual0() == LIVE and b3.p_live() == 1.0
    b3.eject(LIVE)
    assert (b3.live, b3.blank) == (2, 1), f"翻成实弹打出后应扣原始空包剩 2实1空，实得 {(b3.live, b3.blank)}"

    # 4) 已知空包连翻两次 -> 回到空包且原始配比不变
    b4 = SeatBelief(1, 2)
    b4.magnifier(BLANK)
    b4.invert()
    assert b4.actual0() == LIVE and b4.p_live() == 1.0
    b4.invert()
    assert b4.actual0() == BLANK and b4.p_live() == 0.0
    assert (b4.live, b4.blank) == (1, 2)

    # 5) 复盘日志现行案例：4实3空已打4实2空剩1空 -> 肾上腺素偷逆变器发动 -> 必须判实弹 P=1.0
    b5 = SeatBelief(4, 3)
    for s in (LIVE, BLANK, BLANK, LIVE, LIVE, LIVE):
        b5.eject(s)
    assert (b5.live, b5.blank) == (0, 1) and b5.actual0() == BLANK
    b5.invert()
    assert b5.actual0() == LIVE and b5.p_live() == 1.0
    b5.eject(LIVE)
    assert (b5.live, b5.blank) == (0, 0)

    # 6) 漏看逆变器 -> 标记 unreliable 并清 inference，下一发打出实弹绝不误推全空包
    b6 = SeatBelief(1, 2)
    b6.miss_invert()
    assert b6.unreliable is True
    b6.eject(LIVE)
    assert (b6.live, b6.blank) == (0, 2)
    assert b6.actual0() == UNKNOWN, f"漏看逆变器后不应下确定结论，实得 {b6.actual0()}"
    assert 0.05 <= b6.p_live() <= 0.95, f"漏看逆变器后概率应阻尼在 [0.05, 0.95]，实得 {b6.p_live()}"

    # 7) 电话抽检窗口 [2 .. min(n-1, 6)]：剩 3 发且第 3 发已知 -> 信息增量为 0
    b7 = SeatBelief(2, 1)
    b7.table[2]["value"] = LIVE
    b7.table[2]["src"] = "phone"
    assert b7.has_unknown_phone_target() is False
    # 8 发弹夹且前 7 发 [2..6] 均已知、仅第 8 发未知 -> 原版截断至第 7 发，窗口内无未知
    b8 = SeatBelief(4, 4)
    for idx in range(2, 7):
        b8.table[idx]["value"] = LIVE if idx % 2 == 0 else BLANK
        b8.table[idx]["src"] = "phone"
    assert b8.has_unknown_phone_target() is False
    b8.table[6]["value"] = UNKNOWN
    assert b8.has_unknown_phone_target() is True

    print("OK：统一原始坐标系、漏看逆变器防护与电话窗口全部 7 组回归测试通过")


def _run_remote_and_pinky_tests():
    # 1) 4 人局 CW (0->1->2->3)：下家 1 延后有利；对桌 2 无变化攒着；上家 3 反而提前攒着
    assert remote_is_beneficial([0, 1, 2, 3], 0, 1, "CW") is True
    assert remote_is_beneficial([0, 1, 2, 3], 0, 2, "CW") is False
    assert remote_is_beneficial([0, 1, 2, 3], 0, 3, "CW") is False
    # 2) 4 人局 CCW (0->3->2->1)：下家 3 延后有利；对桌 2、上家 1 攒着
    assert remote_is_beneficial([0, 1, 2, 3], 0, 3, "CCW") is True
    assert remote_is_beneficial([0, 1, 2, 3], 0, 2, "CCW") is False
    assert remote_is_beneficial([0, 1, 2, 3], 0, 1, "CCW") is False
    # 3) 3 人局 CW (0->1->3)：下家 1 延后有利；上家 3 攒着
    assert remote_is_beneficial([0, 1, 3], 0, 1, "CW") is True
    assert remote_is_beneficial([0, 1, 3], 0, 3, "CW") is False
    # 4) 2 人局与已受干扰跳过目标：一律攒着
    assert remote_is_beneficial([0, 2], 0, 2, "CW") is False
    assert remote_is_beneficial([0, 1, 2, 3], 0, 1, "CW", target_will_skip=True) is False

    # 5) Pinky 信念弹序剩余全空弹判断
    p1 = SeatBelief(0, 2)
    assert p1.believes_all_remaining_blank() is True
    # 已被逆变器翻成实弹 -> 不再全空
    p1.invert()
    assert p1.believes_all_remaining_blank() is False
    # 1实1空，仅第 0 发放大镜确认为空 -> 剩余不全空
    p2 = SeatBelief(1, 1)
    p2.magnifier(BLANK)
    assert p2.believes_all_remaining_blank() is False
    # 剩 1 发实弹但被翻成空弹 -> 实际剩余全空，打自己保下轮先手
    p3 = SeatBelief(1, 0)
    p3.invert()
    assert p3.believes_all_remaining_blank() is True
    # 漏看污染时未知不判全空；仅剩 1 发且放大镜证实为空弹时判全空
    p4 = SeatBelief(0, 2)
    p4.mark_unreliable()
    assert p4.believes_all_remaining_blank() is False
    p5 = SeatBelief(1, 1)
    p5.mark_unreliable()
    p5.eject(LIVE)
    p5.magnifier(BLANK)
    assert p5.believes_all_remaining_blank() is True

    print("OK：遥控器目的性延后与 Pinky 全空弹保先手回归测试全部通过")


_run_inverter_tests()
_run_remote_and_pinky_tests()
