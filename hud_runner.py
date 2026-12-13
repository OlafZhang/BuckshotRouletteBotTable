"""独立运行的实况悬浮窗。

启动器在纯观战模式下会内嵌这个窗口；agent 接管模式由 `bot_agent.py play`
把它拉成一个独立进程，游戏运行时在右上角显示战况面板。

用法（一般不用手敲）：
    python hud_runner.py --game "<游戏目录>" --pid <游戏进程 PID>
"""

from __future__ import annotations

import argparse
import os
import sys
import tkinter as tk

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from hud_overlay import SpectatorHudOverlay  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="BotTable 实况悬浮窗")
    parser.add_argument("--game", required=True, help="游戏目录（读 BotTableHud.json）")
    parser.add_argument("--pid", type=int, required=True, help="游戏进程 PID")
    args = parser.parse_args()

    root = tk.Tk()
    root.withdraw()
    SpectatorHudOverlay(root, args.game, args.pid)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
