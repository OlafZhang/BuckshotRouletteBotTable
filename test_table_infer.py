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
