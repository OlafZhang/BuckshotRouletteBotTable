"""实时跟读旁观日志：BotTableSpectate.jsonl -> 可读的事件流。

驱动在游戏目录里逐行追加 jsonl（人类自己玩也记）。
本脚本轮询该文件，把新增事件转成可读文本打印，供 agent 旁观和事后复盘。

用法：python spectate_watch.py [日志路径]
"""

import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LOG = os.path.join(BASE, "BotTableSpectate.jsonl")

LOG = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_LOG

ROUND_SEP = "=" * 46


def emit(line: str) -> None:
    line = line.strip()
    if not line:
        return
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        print(line, flush=True)
        return

    if d.get("kind") == "open":
        bots = d.get("bots") or []
        who = "、".join(
            f"s{b.get('seat')}={b.get('persona')}" for b in bots if isinstance(b, dict)
        )
        print(ROUND_SEP, flush=True)
        print(
            f"[开局] 人类坐 s{d.get('human_seat')}"
            f"（控制方式 {d.get('human_controller')}）"
            f" 共 {d.get('rounds')} 场",
            flush=True,
        )
        print(f"[对手] {who}", flush=True)
        print(ROUND_SEP, flush=True)
        return

    rnd = d.get("r")
    text = d.get("text", "")
    if text.startswith("——"):
        print(f"\n{ROUND_SEP}\n{text}\n{ROUND_SEP}", flush=True)
    elif rnd is not None and rnd >= 0:
        print(f"  [R{int(rnd) + 1}] {text}", flush=True)
    else:
        print(f"  {text}", flush=True)


def main() -> None:
    print(f"[watch] 监视 {LOG}", flush=True)
    seen = 0
    header = None
    first_run = True
    waiting_notice = False
    while True:
        try:
            with open(LOG, encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except FileNotFoundError:
            if not waiting_notice:
                print("[watch] 等待游戏写入日志…", flush=True)
                waiting_notice = True
            time.sleep(2)
            continue
        except OSError as exc:
            print(f"[watch] 读取出错：{exc}", flush=True)
            time.sleep(2)
            continue

        waiting_notice = False
        if not lines:  # 文件刚被截断、表头还没落盘
            time.sleep(1.5)
            continue

        # 表头（kind=open）每次都带新的时间戳。它一变就说明是新开一局；
        # 只比较行数会在“新局比旧局长”时错位（旧局 3 行、新局已写 5 行）。
        first = lines[0]
        if header is None or first != header:
            if not first_run:
                print("\n[watch] —— 检测到新的一局，从头跟读 ——", flush=True)
            header = first
            first_run = False
            seen = 0
        for line in lines[seen:]:
            emit(line)
        seen = len(lines)
        time.sleep(1.5)


if __name__ == "__main__":
    main()
