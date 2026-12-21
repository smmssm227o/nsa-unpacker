#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nsa_unpacker —— NScripter `.nsa` 归档解包工具

`.nsa` 是 NScripter 引擎（《月姫》《ひぐらし》《Narcissu》等大量同人 / 商业 AVG 使用）
的资源打包格式。官方从未公开过格式文档，本工具基于对实际归档的逆向得出，
结构说明见 FORMAT.md。

用法::

    python nsa_unpacker.py info    game/arc.nsa
    python nsa_unpacker.py list    game/arc.nsa --ext .mp3
    python nsa_unpacker.py list    game/arc.nsa --json > index.json
    python nsa_unpacker.py extract game/arc.nsa -o out --ext .mp3
    python nsa_unpacker.py verify  game/arc.nsa

纯标准库实现，Python 3.10+ 即可（CI 覆盖 3.10 / 3.12 / 3.13），无需安装任何依赖。

版权声明：本工具只解析你自己拥有的归档文件的结构，不附带、不下载任何游戏资源。
请仅将其用于备份自己合法拥有的游戏、提取自己创作的素材，或做格式研究。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

__version__ = "1.0.0"
__all__ = ["NsaArchive", "Entry", "NsaError", "main"]

# ---------------------------------------------------------------------------
# 格式常量（对照 FORMAT.md 阅读）
# ---------------------------------------------------------------------------

MAGIC = b"\x0b\xf5"          # 文件头前 2 字节
HEADER_SIZE = 6              # 文件头总长度
META_SIZE = 13               # 每个条目在文件名之后的固定字段长度
INDEX_ENCODING = "cp932"     # 条目文件名编码（日文 Shift-JIS 变体）
FLAG_STORED = 0              # 原样存放
FLAG_PACKED = 1              # 打包 / 压缩存放
CHUNK = 1 << 20              # 流式复制的缓冲大小


class NsaError(Exception):
    """归档结构不合法时抛出。"""


@dataclass(frozen=True)
class Entry:
    """索引中的一条记录。"""

    name: str          # 归档内路径，形如 ``bgm\\3_1.mp3``（反斜杠分隔）
    flag: int          # 0 = 原样存放，1 = 打包存放
    offset: int        # 相对数据区起点的偏移
    size: int          # 在归档中实际占用的字节数
    full_size: int     # 解包后的原始字节数

    @property
    def packed(self) -> bool:
        return self.flag != FLAG_STORED

    @property
    def suffix(self) -> str:
        return Path(self.name.replace("\\", "/")).suffix.lower()


class NsaArchive:
    """一个只读的 `.nsa` 归档。

    典型用法::

        with NsaArchive("arc.nsa") as arc:
            for e in arc:
                print(e.name, e.size)
            data = arc.read("bgm\\\\3_1.mp3")
    """

    def __init__(self, path: os.PathLike | str) -> None:
        self.path = Path(path)
        self._fp = open(self.path, "rb")
        try:
            self._load()
        except Exception:
            self._fp.close()
            raise

    # -- 加载 ---------------------------------------------------------------

    def _load(self) -> None:
        self.file_size = os.path.getsize(self.path)
        header = self._fp.read(HEADER_SIZE)
        if len(header) < HEADER_SIZE or header[:2] != MAGIC:
            raise NsaError(
                f"{self.path} 不是 NScripter .nsa 归档"
                f"（文件头 {header[:2].hex()}，期望 {MAGIC.hex()}）"
            )
        self.header = header
        self.entries, self.data_offset = self._read_index()

        if self.entries:
            last_end = self.entries[-1].offset + self.entries[-1].size
            if self.data_offset + last_end > self.file_size:
                raise NsaError(
                    "索引声明的数据超出文件末尾，归档可能被截断："
                    f"需要 {self.data_offset + last_end} 字节，实际 {self.file_size} 字节"
                )

    def _read_index(self) -> Tuple[List[Entry], int]:
        """顺序解析索引，返回 (条目列表, 数据区起始偏移)。

        终止条件：条目偏移必须严格等于上一条的 ``offset + size``（本格式中数据区
        是紧密排列的）。一旦不满足，说明已经走出索引、进入数据区，回退本次读取。
        这个判据比“遇到不可打印字节就停”稳健得多——文件名本身可能是 CP932 的
        半角片假名（如 ``ｵｼﾄﾄ.txt``，首字节 0xB5 > 0x7F），也可能是 0xFF。
        """
        fp = self._fp
        fp.seek(HEADER_SIZE)
        entries: List[Entry] = []

        while True:
            start = fp.tell()
            raw_name = bytearray()
            while True:
                ch = fp.read(1)
                if not ch:                       # 文件提前结束
                    fp.seek(start)
                    return entries, start
                if ch == b"\x00":
                    break
                raw_name += ch

            if not raw_name:                     # 空的文件名 = 索引结束标记
                return entries, start

            meta = fp.read(META_SIZE)
            if len(meta) < META_SIZE:
                fp.seek(start)
                return entries, start

            flag = meta[0]
            offset = int.from_bytes(meta[1:5], "big")
            size = int.from_bytes(meta[5:9], "big")
            full_size = int.from_bytes(meta[9:13], "big")

            expected = (entries[-1].offset + entries[-1].size) if entries else 0
            if offset != expected or flag not in (FLAG_STORED, FLAG_PACKED) or size > full_size:
                fp.seek(start)                   # 已经越过索引，回退
                return entries, start

            entries.append(
                Entry(
                    name=raw_name.decode(INDEX_ENCODING, "replace"),
                    flag=flag,
                    offset=offset,
                    size=size,
                    full_size=full_size,
                )
            )

    # -- 读取 ---------------------------------------------------------------

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def __enter__(self) -> "NsaArchive":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        if not self._fp.closed:
            self._fp.close()

    def find(self, pattern: Optional[str] = None, ext: Optional[str] = None) -> List[Entry]:
        """按通配符 / 扩展名筛选条目。"""
        result = []
        for e in self.entries:
            if ext and e.suffix != (ext if ext.startswith(".") else "." + ext).lower():
                continue
            if pattern and not fnmatch.fnmatch(e.name.replace("\\", "/").lower(), pattern.lower()):
                continue
            result.append(e)
        return result

    def read(self, name_or_entry: "str | Entry") -> bytes:
        """读取一条记录的完整数据（仅支持原样存放的条目）。"""
        entry = name_or_entry if isinstance(name_or_entry, Entry) else self[name_or_entry]
        if entry.packed:
            raise NsaError(
                f"{entry.name} 是打包存放（flag=1），本工具暂不支持解包，"
                f"可用 extract --raw-packed 导出原始比特流"
            )
        self._fp.seek(self.data_offset + entry.offset)
        data = self._fp.read(entry.size)
        if len(data) != entry.size:
            raise NsaError(f"{entry.name} 读取不完整：{len(data)}/{entry.size}")
        return data

    def __getitem__(self, name: str) -> Entry:
        key = name.replace("/", "\\")
        for e in self.entries:
            if e.name == key:
                return e
        raise KeyError(name)

    def extract_to(self, entry: Entry, out_dir: Path, keep_tree: bool = True) -> Path:
        """把一条记录写到磁盘，返回落盘路径。"""
        target = out_dir / self._safe_relpath(entry.name, keep_tree)
        target.parent.mkdir(parents=True, exist_ok=True)

        self._fp.seek(self.data_offset + entry.offset)
        remaining = entry.size
        with open(target, "wb") as fo:
            while remaining > 0:
                chunk = self._fp.read(min(CHUNK, remaining))
                if not chunk:
                    raise NsaError(f"{entry.name} 数据被截断")
                fo.write(chunk)
                remaining -= len(chunk)

        if entry.packed:                        # 打包条目：补个后缀，避免误当成真文件
            renamed = target.with_name(target.name + ".packed")
            target.replace(renamed)
            return renamed
        return target

    @staticmethod
    def _safe_relpath(name: str, keep_tree: bool) -> Path:
        """把归档内路径转换为安全的相对路径（防路径穿越 / 绝对路径）。"""
        parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
        parts = [p.replace(":", "_") for p in parts]        # 去掉 C: 之类
        if not parts:
            parts = ["unnamed"]
        return Path(*parts) if keep_tree else Path(parts[-1])

    # -- 自检 ---------------------------------------------------------------

    def verify(self) -> dict:
        """检查索引完整性，返回一份可直接打印/序列化的报告。"""
        problems: List[str] = []
        gaps = 0
        expect = 0
        for e in self.entries:
            if e.offset != expect:
                gaps += 1
                problems.append(f"偏移不连续：{e.name} offset={e.offset}，期望 {expect}")
            expect = e.offset + e.size
        used = expect
        if self.data_offset + used != self.file_size:
            problems.append(
                f"数据区占用 {used} 字节 + 索引 {self.data_offset} 字节 = "
                f"{self.data_offset + used}，与文件大小 {self.file_size} 不一致"
            )
        packed = [e for e in self.entries if e.packed]
        return {
            "path": str(self.path),
            "file_size": self.file_size,
            "header": self.header.hex(" "),
            "entry_count": len(self.entries),
            "data_offset": self.data_offset,
            "index_bytes": self.data_offset - HEADER_SIZE,
            "data_bytes": used,
            "stored_entries": len(self.entries) - len(packed),
            "packed_entries": len(packed),
            "offset_gaps": gaps,
            "problems": problems,
            "ok": not problems,
        }


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.2f}{unit}"
        n /= 1024.0
    return f"{n:.2f}GB"


def _print_report(rep: dict) -> None:
    print(f"文件          : {rep['path']}")
    print(f"文件大小      : {_human(rep['file_size'])} ({rep['file_size']} 字节)")
    print(f"文件头        : {rep['header']}")
    print(f"条目数        : {rep['entry_count']}")
    print(f"数据区起点    : {rep['data_offset']} 字节（索引长度 {_human(rep['index_bytes'])}）")
    print(f"已用数据区    : {_human(rep['data_bytes'])}")
    print(f"原样存放条目  : {rep['stored_entries']}")
    print(f"打包存放条目  : {rep['packed_entries']}")
    print(f"校验结果      : {'✅ 结构一致' if rep['ok'] else '❌ 发现问题'}")
    for p in rep["problems"][:10]:
        print(f"  - {p}")


def cmd_info(args) -> int:
    with NsaArchive(args.archive) as arc:
        rep = arc.verify()
        _print_report(rep)
        exts: dict = {}
        for e in arc:
            exts[e.suffix or "(无扩展名)"] = exts.get(e.suffix or "(无扩展名)", 0) + 1
        print("扩展名分布    : " + ", ".join(f"{k}×{v}" for k, v in sorted(exts.items(), key=lambda kv: -kv[1])))
    return 0


def cmd_list(args) -> int:
    with NsaArchive(args.archive) as arc:
        items = arc.find(args.filter, args.ext)
        if args.flag:
            want = args.flag == "packed"
            items = [e for e in items if e.packed == want]
        if args.json:
            print(json.dumps([e.__dict__ for e in items], ensure_ascii=False, indent=2))
        elif args.csv:
            print("name,flag,offset,size,full_size")
            for e in items:
                print(f'"{e.name}",{e.flag},{e.offset},{e.size},{e.full_size}')
        else:
            for e in items:
                mark = "*" if e.packed else " "
                print(f"{mark} {e.size:>10,}  {e.offset:>12,}  {e.name}")
            print(f"\n共 {len(items)} 条（* 表示打包存放，需 --raw-packed 才能导出）")
    return 0


def cmd_extract(args) -> int:
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    with NsaArchive(args.archive) as arc:
        items = arc.find(args.filter, args.ext)
        if args.flag:
            want = args.flag == "packed"
            items = [e for e in items if e.packed == want]
        if not items:
            print("没有匹配的条目", file=sys.stderr)
            return 1
        if not args.raw_packed:
            items = [e for e in items if not e.packed]

        total = 0
        for i, e in enumerate(items, 1):
            path = arc.extract_to(e, out_dir, keep_tree=args.keep_tree)
            total += e.size
            if args.verbose:
                print(f"[{i}/{len(items)}] {path}  ({_human(e.size)})")
        skipped = len(arc.find(args.filter, args.ext)) - len(items)
        print(f"已导出 {len(items)} 个文件，合计 {_human(total)} → {out_dir}")
        if skipped > 0:
            print(f"跳过 {skipped} 个打包存放的条目（加 --raw-packed 可导出其原始比特流）")
    return 0


def cmd_verify(args) -> int:
    with NsaArchive(args.archive) as arc:
        rep = arc.verify()
        _print_report(rep)
    return 0 if rep["ok"] else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nsa_unpacker",
        description="NScripter .nsa 归档查看 / 解包工具（纯标准库）",
        epilog="格式说明见 FORMAT.md；仅供备份自己合法拥有的游戏与格式研究使用。",
    )
    p.add_argument("--version", action="version", version=f"nsa_unpacker {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def add_common(sp):
        sp.add_argument("archive", help="arc.nsa 路径")
        sp.add_argument("--filter", help="文件名通配符，如 'bgm/*' 或 '*e01*'")
        sp.add_argument("--ext", help="只处理某个扩展名，如 .mp3")
        sp.add_argument("--flag", choices=("stored", "packed"), help="按存放方式筛选")

    sp = sub.add_parser("info", help="显示归档概况与扩展名统计")
    sp.add_argument("archive", help="arc.nsa 路径")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("list", help="列出条目，可导出 JSON / CSV 清单")
    add_common(sp)
    sp.add_argument("--json", action="store_true", help="输出 JSON")
    sp.add_argument("--csv", action="store_true", help="输出 CSV")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("extract", help="导出文件")
    add_common(sp)
    sp.add_argument("-o", "--out", default="nsa_out", help="输出目录（默认 nsa_out）")
    sp.add_argument("--keep-tree", action="store_true", help="保留归档内的目录结构")
    sp.add_argument("--raw-packed", action="store_true", help="连打包存放的条目也导出（存为 .packed 原始流）")
    sp.add_argument("-v", "--verbose", action="store_true")
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("verify", help="只做结构自检")
    sp.add_argument("archive", help="arc.nsa 路径")
    sp.set_defaults(func=cmd_verify)
    return p


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        return args.func(args)
    except NsaError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"错误：找不到文件 {exc.filename}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
