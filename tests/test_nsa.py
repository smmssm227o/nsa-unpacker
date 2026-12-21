# -*- coding: utf-8 -*-
"""nsa_unpacker 的单元测试。

不依赖任何真实游戏文件：测试里现造一个结构合法的极小 `.nsa`，
再用工具去解析它。跑：

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nsa_unpacker import Entry, NsaArchive, NsaError, main  # noqa: E402

HEADER = b"\x0b\xf5\x00\x01\x7c\x91"


def build_nsa(entries, path):
    """按 FORMAT.md 的结构造一个 .nsa。

    entries: [(name, payload, flag, full_size)]
    """
    index = bytearray()
    data = bytearray()
    offset = 0
    for name, payload, flag, full_size in entries:
        index += name.encode("cp932") + b"\x00"
        index += bytes([flag])
        index += offset.to_bytes(4, "big")
        index += len(payload).to_bytes(4, "big")
        index += full_size.to_bytes(4, "big")
        data += payload
        offset += len(payload)
    Path(path).write_bytes(HEADER + bytes(index) + bytes(data))
    return 6 + len(index)


SAMPLE_ENTRIES = [
    (r"bgm\a01.mp3", b"\xff\xfb\x90\x64" + b"A" * 60, 0, 64),
    (r"bgm\a02.mp3", b"\xff\xfb\x90\x64" + b"B" * 36, 0, 40),
    (r"scenario\ns.txt", b";script" + b"\x0d\x0a" * 5, 0, 17),
    (r"ｵｼﾄﾄ.txt", b"halfwidth katakana name", 0, 23),   # 0xB5 开头，回归测试用
    (r"cursor0.bmp", b"\x00\x80\x00\x20" + b"\x00" * 12, 1, 12344),
]


class NsaFormatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.archive_path = self.dir / "arc.nsa"
        self.data_offset = build_nsa(SAMPLE_ENTRIES, self.archive_path)

    def tearDown(self):
        self.tmp.cleanup()

    # -- 索引 ---------------------------------------------------------------

    def test_parse_index(self):
        with NsaArchive(self.archive_path) as arc:
            self.assertEqual(len(arc), len(SAMPLE_ENTRIES))
            self.assertEqual(arc.data_offset, self.data_offset)
            self.assertEqual([e.name for e in arc], [n for n, *_ in SAMPLE_ENTRIES])
            self.assertEqual(arc.header, HEADER)

    def test_entry_fields(self):
        with NsaArchive(self.archive_path) as arc:
            e = arc[r"bgm\a01.mp3"]
            self.assertEqual(e.flag, 0)
            self.assertEqual(e.offset, 0)
            self.assertEqual(e.size, 64)
            self.assertEqual(e.full_size, 64)
            self.assertEqual(e.suffix, ".mp3")
            self.assertFalse(e.packed)
            self.assertEqual(arc[r"bgm\a02.mp3"].offset, 64)   # 紧密排列

    def test_halfwidth_katakana_name_does_not_break_index(self):
        """文件名以 0xB5 这种 >0x7F 的字节开头时，索引不能提前结束。"""
        with NsaArchive(self.archive_path) as arc:
            self.assertIn(r"ｵｼﾄﾄ.txt", [e.name for e in arc])
            self.assertEqual(len(arc), 5)                      # 后面那条也不能丢

    def test_verify_ok(self):
        with NsaArchive(self.archive_path) as arc:
            rep = arc.verify()
        self.assertTrue(rep["ok"], rep["problems"])
        self.assertEqual(rep["entry_count"], len(SAMPLE_ENTRIES))
        self.assertEqual(rep["packed_entries"], 1)
        self.assertEqual(rep["stored_entries"], 4)
        self.assertEqual(rep["offset_gaps"], 0)

    # -- 读取 / 导出 --------------------------------------------------------

    def test_read_bytes(self):
        with NsaArchive(self.archive_path) as arc:
            self.assertEqual(arc.read(r"bgm\a01.mp3"), SAMPLE_ENTRIES[0][1])
            self.assertEqual(arc.read(arc[r"scenario\ns.txt"]), SAMPLE_ENTRIES[2][1])
            self.assertEqual(arc.read("scenario/ns.txt"), SAMPLE_ENTRIES[2][1])  # 正斜杠也认

    def test_read_packed_raises(self):
        with NsaArchive(self.archive_path) as arc:
            with self.assertRaises(NsaError):
                arc.read(r"cursor0.bmp")

    def test_extract_to(self):
        out = self.dir / "out"
        with NsaArchive(self.archive_path) as arc:
            p = arc.extract_to(arc[r"bgm\a01.mp3"], out, keep_tree=True)
            self.assertEqual(p.read_bytes(), SAMPLE_ENTRIES[0][1])
            self.assertTrue(str(p).endswith(os.path.join("bgm", "a01.mp3")))

    def test_extract_packed_gets_extension(self):
        out = self.dir / "out"
        with NsaArchive(self.archive_path) as arc:
            p = arc.extract_to(arc[r"cursor0.bmp"], out)
        self.assertEqual(p.name, "cursor0.bmp.packed")
        self.assertEqual(p.read_bytes(), SAMPLE_ENTRIES[4][1])

    def test_find_filters(self):
        with NsaArchive(self.archive_path) as arc:
            self.assertEqual(len(arc.find(ext=".mp3")), 2)
            self.assertEqual(len(arc.find(ext="mp3")), 2)          # 不带点也认
            self.assertEqual(len(arc.find(r"bgm/*")), 2)
            self.assertEqual(len(arc.find(pattern="*a01*")), 1)

    # -- 安全 ---------------------------------------------------------------

    def test_path_traversal_is_confined(self):
        """名字里带 .. 或盘符也不能写到输出目录外面。"""
        evil_path = self.dir / "evil.nsa"
        build_nsa([("..\\..\\windows\\evil.txt", b"pwn", 0, 3)], evil_path)
        out = self.dir / "out"
        with NsaArchive(evil_path) as arc:
            p = arc.extract_to(arc["..\\..\\windows\\evil.txt"], out)
        self.assertTrue(str(Path(p).resolve()).startswith(str(out.resolve())))
        self.assertFalse((self.dir.parent.parent / "windows" / "evil.txt").exists())

    # -- 错误处理 -----------------------------------------------------------

    def test_bad_magic(self):
        bad = self.dir / "bad.nsa"
        bad.write_bytes(b"NOTNSA" + b"\x00" * 100)
        with self.assertRaises(NsaError):
            NsaArchive(bad)

    def test_truncated_archive(self):
        data = self.archive_path.read_bytes()
        trunc = self.dir / "trunc.nsa"
        trunc.write_bytes(data[:-10])
        with self.assertRaises(NsaError):
            NsaArchive(trunc)

    # -- CLI ----------------------------------------------------------------

    def test_cli_list_json(self):
        out = self.dir / "index.json"
        with open(out, "w", encoding="utf-8") as fh:
            old, sys.stdout = sys.stdout, fh
            try:
                code = main(["list", str(self.archive_path), "--json"])
            finally:
                sys.stdout = old
        self.assertEqual(code, 0)
        items = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(items), len(SAMPLE_ENTRIES))
        self.assertEqual(items[0]["name"], r"bgm\a01.mp3")

    def test_cli_extract_and_verify(self):
        out = self.dir / "cli_out"
        self.assertEqual(main(["extract", str(self.archive_path), "-o", str(out), "--ext", ".mp3"]), 0)
        self.assertEqual(len(list(out.rglob("*.mp3"))), 2)
        self.assertEqual(main(["verify", str(self.archive_path)]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
