"""Buckshot Roulette 单文件 Godot PCK「同长度字节替换」补丁工具。

原理：
    游戏 exe 末尾嵌入未加密的 Godot 4 PCK，其中 .gd 脚本为明文源码。
    只要替换前后的 UTF-8 字节长度完全一致，就无需修改 PCK 文件表、偏移或 MD5，
    原地替换目标字节即可安全生效与还原。

既可被 bot_launcher.pyw 直接 import 调用，也可作为命令行工具使用：
    python br_patch_tool.py status  <exe>
    python br_patch_tool.py locate  <exe>
    python br_patch_tool.py apply   <exe> [--skip-intro | --keep-intro]
    python br_patch_tool.py patch   <exe>
    python br_patch_tool.py restore <exe>
    python br_patch_tool.py write   <exe> <脚本路径> <原文> <新文>
"""

from __future__ import annotations

import mmap
import os
import struct
import sys
from contextlib import contextmanager
from typing import Iterator

GLOBAL_VARS_RES = "res://scripts/GlobalVariables.gd"

MP_DEBUG_OFF = b"var mp_debugging = false"
MP_DEBUG_ON = b"var mp_debugging = true "

INTRO_SKIP_OFF = b"var skipping_intro = false"
INTRO_SKIP_ON = b"var skipping_intro  = true"

assert len(MP_DEBUG_OFF) == len(MP_DEBUG_ON)
assert len(INTRO_SKIP_OFF) == len(INTRO_SKIP_ON)


class PatchError(RuntimeError):
    """补丁读取、匹配或写入失败时抛出。"""


def read_pck_info(path: str) -> dict:
    """解析嵌入在 exe 末尾的 Godot PCK 文件表。调用方负责关闭 info['mm'] 与 info['file']。"""
    f = open(path, "rb")
    try:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    except Exception:
        f.close()
        raise
    try:
        size = len(mm)
        if size < 16 or bytes(mm[size - 4 : size]) != b"GDPC":
            raise PatchError("该 exe 末尾没有 GDPC 标记，不是单文件导出的 Godot 游戏包")
        pck_size = struct.unpack_from("<Q", mm, size - 12)[0]
        pck_start = size - 12 - pck_size
        if pck_start < 0 or pck_start + 100 > size:
            raise PatchError("PCK 头部偏移异常，无法安全解析")
        if bytes(mm[pck_start : pck_start + 4]) != b"GDPC":
            raise PatchError("PCK 头部缺少 GDPC 魔数，偏移校验失败")
        _ver, vmaj, vmin, vpat, flags = struct.unpack_from("<5I", mm, pck_start + 4)
        if _ver != 2:
            raise PatchError(f"不支持的 PCK 格式版本：{_ver}（仅支持 Godot 4 PCK v2）")
        if flags & 1:
            raise PatchError("该 PCK 目录已加密，不支持原位补丁")
        file_base = struct.unpack_from("<Q", mm, pck_start + 24)[0]
        count = struct.unpack_from("<I", mm, pck_start + 96)[0]

        entries: dict[str, tuple[int, int]] = {}
        p = pck_start + 100
        for _ in range(count):
            plen = struct.unpack_from("<I", mm, p)[0]
            p += 4
            name = mm[p : p + plen].split(b"\x00")[0].decode("utf-8", "replace")
            p += plen
            ofs, fsize = struct.unpack_from("<QQ", mm, p)
            p += 16 + 16 + 4
            entries[name] = (ofs, fsize)

        return {
            "size": size,
            "pck_start": pck_start,
            "pck_size": pck_size,
            "file_base": file_base,
            "godot": f"{vmaj}.{vmin}.{vpat}",
            "flags": flags,
            "count": count,
            "entries": entries,
            "mm": mm,
            "file": f,
        }
    except Exception:
        mm.close()
        f.close()
        raise


@contextmanager
def open_pck(path: str) -> Iterator[dict]:
    info = read_pck_info(path)
    try:
        yield info
    finally:
        info["mm"].close()
        info["file"].close()


def find_offset(info: dict, res_path: str) -> tuple[int, int]:
    if res_path not in info["entries"]:
        raise PatchError(f"PCK 中找不到脚本：{res_path}")
    ofs, size = info["entries"][res_path]
    return info["file_base"] + ofs, size


def _find_unique(data: bytes, needle: bytes) -> int:
    idx = data.find(needle)
    if idx < 0:
        return -1
    if data.find(needle, idx + 1) >= 0:
        raise PatchError(f"目标文本出现多处匹配，为保证安全拒绝修改：{needle!r}")
    return idx


def inspect_patch_state(exe: str) -> dict:
    """精确读取 exe 内 GlobalVariables.gd 的补丁状态。"""
    if not exe or not os.path.exists(exe):
        return {
            "valid": False,
            "mp_debugging": None,
            "skipping_intro": None,
            "any_patched": False,
            "error": "未找到游戏主程序",
        }
    try:
        with open_pck(exe) as info:
            abs_ofs, fsize = find_offset(info, GLOBAL_VARS_RES)
            data = bytes(info["mm"][abs_ofs : abs_ofs + fsize])
            mp_on = _find_unique(data, MP_DEBUG_ON) >= 0
            mp_off = _find_unique(data, MP_DEBUG_OFF) >= 0
            intro_on = _find_unique(data, INTRO_SKIP_ON) >= 0
            intro_off = _find_unique(data, INTRO_SKIP_OFF) >= 0

            mp_state: bool | None = True if mp_on else (False if mp_off else None)
            intro_state: bool | None = True if intro_on else (False if intro_off else None)
            return {
                "valid": True,
                "godot": info["godot"],
                "mp_debugging": mp_state,
                "skipping_intro": intro_state,
                "any_patched": bool(mp_state is True or intro_state is True),
                "error": "",
            }
    except Exception as exc:
        return {
            "valid": False,
            "mp_debugging": None,
            "skipping_intro": None,
            "any_patched": False,
            "error": str(exc),
        }


def patch_bytes(exe: str, res_path: str, old: bytes, new: bytes, *, idempotent: bool = False) -> bool:
    """原地执行同长度字节替换。返回 True 表示本次发生了写入，False 表示已是目标状态（仅 idempotent=True）。"""
    if len(old) != len(new):
        raise PatchError(f"替换长度必须一致：old={len(old)} new={len(new)}")

    with open_pck(exe) as info:
        abs_ofs, fsize = find_offset(info, res_path)
        data = bytes(info["mm"][abs_ofs : abs_ofs + fsize])
        idx = _find_unique(data, old)
        if idx < 0:
            if idempotent and _find_unique(data, new) >= 0:
                return False
            raise PatchError(f"{res_path} 中找不到目标文本 {old!r}")
        real_ofs = abs_ofs + idx

    with open(exe, "r+b") as fh:
        fh.seek(real_ofs)
        fh.write(new)
        fh.flush()
        os.fsync(fh.fileno())

    with open(exe, "rb") as fh:
        fh.seek(real_ofs)
        got = fh.read(len(new))
    if got != new:
        raise PatchError(f"回读校验失败：期望 {new!r}，实际 {got!r}")
    return True


def apply_patches(exe: str, *, mp_debugging: bool = True, skip_intro: bool = True) -> dict:
    """幂等地将 GlobalVariables.gd 设为目标补丁状态。"""
    changes: list[str] = []

    mp_old, mp_new = (MP_DEBUG_OFF, MP_DEBUG_ON) if mp_debugging else (MP_DEBUG_ON, MP_DEBUG_OFF)
    if patch_bytes(exe, GLOBAL_VARS_RES, mp_old, mp_new, idempotent=True):
        changes.append(f"mp_debugging={'true' if mp_debugging else 'false'}")

    in_old, in_new = (INTRO_SKIP_OFF, INTRO_SKIP_ON) if skip_intro else (INTRO_SKIP_ON, INTRO_SKIP_OFF)
    if patch_bytes(exe, GLOBAL_VARS_RES, in_old, in_new, idempotent=True):
        changes.append(f"skipping_intro={'true' if skip_intro else 'false'}")

    return {"ok": True, "changes": changes}


def restore_patches(exe: str) -> dict:
    """幂等地将 exe 补丁全部还原为原版状态。"""
    return apply_patches(exe, mp_debugging=False, skip_intro=False)


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main() -> None:
    _configure_utf8_stdio()
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return

    cmd = args[0]
    try:
        if cmd == "locate" and len(args) >= 2:
            with open_pck(args[1]) as info:
                print(f"文件大小   : {info['size']} (={info['size'] / 1048576:.1f} MB)")
                print(f"PCK 起点   : {info['pck_start']}")
                print(f"PCK 大小   : {info['pck_size']} (={info['pck_size'] / 1048576:.1f} MB)")
                print(f"数据区起点 : {info['file_base']}")
                print(f"Godot 版本 : {info['godot']}  flags=0x{info['flags']:x}")
                print(f"文件数     : {info['count']}")
                for target in (
                    GLOBAL_VARS_RES,
                    "res://scripts/MenuManager.gd",
                    "res://multiplayer/scripts/global scripts/MP_UserInstanceHandler.gd",
                ):
                    if target in info["entries"]:
                        ofs, fsize = find_offset(info, target)
                        print(f"  {target}  ->  abs {ofs}, size {fsize}")
                    else:
                        print(f"  {target}  -> 未找到")
        elif cmd == "status" and len(args) >= 2:
            state = inspect_patch_state(args[1])
            print(state)
        elif cmd == "apply" and len(args) >= 2:
            skip_intro = "--keep-intro" not in args[2:]
            res = apply_patches(args[1], mp_debugging=True, skip_intro=skip_intro)
            print("已应用补丁:", ", ".join(res["changes"]) if res["changes"] else "已是目标状态")
        elif cmd == "patch" and len(args) >= 2:
            changed = patch_bytes(args[1], GLOBAL_VARS_RES, MP_DEBUG_OFF, MP_DEBUG_ON, idempotent=True)
            print("已打补丁" if changed else "已是补丁状态")
        elif cmd == "restore" and len(args) >= 2:
            res = restore_patches(args[1])
            print("已还原原版:", ", ".join(res["changes"]) if res["changes"] else "已是原版状态")
        elif cmd == "write" and len(args) >= 5:
            exe, res_path, old_s, new_s = args[1], args[2], args[3], args[4]
            changed = patch_bytes(exe, res_path, old_s.encode("utf-8"), new_s.encode("utf-8"), idempotent=True)
            print("已写入" if changed else "已是目标状态")
        else:
            print(__doc__)
            sys.exit(2)
    except (PatchError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
