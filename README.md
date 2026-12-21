# nsa_unpacker

![tests](https://github.com/smmssm227o/nsa-unpacker/actions/workflows/tests.yml/badge.svg)


NScripter 引擎 `.nsa` 资源归档的查看与解包工具。**纯 Python 标准库，零依赖**，
一个文件就能跑。

`.nsa` 是《月姫》《ひぐらしのなく頃に》《Narcissu》《片轮少女》等大量日本 AVG
使用的打包格式，官方从未公开文档。本工具基于对真实归档的逐字节比对逆向而来，
格式说明全部写在 [FORMAT.md](FORMAT.md) 里（含 hexdump 与可验证的不变量）。

```console
$ python nsa_unpacker.py info arc.nsa
文件          : arc.nsa
文件大小      : 232.46MB (243752412 字节)
文件头        : 0b f5 00 01 7c 91
条目数        : 3061
数据区起点    : 97425 字节（索引长度 95.14KB）
已用数据区    : 232.37MB
原样存放条目  : 2951
打包存放条目  : 110
校验结果      : ✅ 结构一致
扩展名分布    : .ogg×2604, .jpg×305, .bmp×110, .mp3×37, .wav×4, .txt×1
```

## 为什么写这个

给一个汉化版游戏整理 BGM 的时候，需要从 232MB 的 `arc.nsa` 里把 37 首 mp3 挑出来，
手边没有能用的工具：老脚本是 Python 2 的、有的只支持特定版本、有的按错误字段宽度
解析会在若干条之后错位。于是把格式重新推了一遍，顺手整理成能自检的工具。

正确性验证方式：导出 `bgm\3_1.mp3` 后，与游戏「音乐鉴赏」里听到的曲目逐字节比对
（MD5 一致）；并对整份归档做三条不变量校验（见 FORMAT.md 第 3 节），全部通过。

## 安装

不需要安装。复制 `nsa_unpacker.py` 到任何有 Python 3.10+ 的机器上即可：

```bash
python nsa_unpacker.py --version
```

## 用法

```bash
# 1. 先看归档概况，顺便自检结构
python nsa_unpacker.py info    game/arc.nsa
python nsa_unpacker.py verify  game/arc.nsa

# 2. 列清单（默认人类可读，* 标记打包存放的条目）
python nsa_unpacker.py list    game/arc.nsa
python nsa_unpacker.py list    game/arc.nsa --ext .mp3
python nsa_unpacker.py list    game/arc.nsa --filter 'bgm/*'
python nsa_unpacker.py list    game/arc.nsa --json > index.json
python nsa_unpacker.py list    game/arc.nsa --csv  > index.csv

# 3. 导出
python nsa_unpacker.py extract game/arc.nsa -o out --ext .mp3 -v
python nsa_unpacker.py extract game/arc.nsa -o out --filter 'bgm/*' --keep-tree
python nsa_unpacker.py extract game/arc.nsa -o out --raw-packed   # 连打包条目也导出原始流
```

`extract` 默认只导出**原样存放**的条目（音频、文本、jpg 都属于这一类）；
打包存放的 110 个 `.bmp` 会提示跳过，加 `--raw-packed` 才能导出成 `.packed` 原始比特流。

作为库使用：

```python
from nsa_unpacker import NsaArchive

with NsaArchive("game/arc.nsa") as arc:
    print(len(arc), "entries")
    for e in arc.find(ext=".mp3"):
        print(f"{e.size:>10,}  {e.name}")
    data = arc.read(r"bgm\3_1.mp3")          # 读到内存
    path = arc.extract_to(arc[r"bgm\3_1.mp3"], out_dir=Path("out"))
```

## 支持情况

| 项目 | 状态 |
| --- | --- |
| 索引解析（3061 条、偏移、大小） | ✅ 完整，含结构自检 |
| `flag=0` 原样存放条目（2951 条：mp3 / ogg / wav / jpg / txt） | ✅ 完整导出，MD5 已验证 |
| `flag=1` 打包存放条目（110 条，全是小 bmp） | ⚠️ 只能导出原始比特流，解包算法尚未破解 |
| 文件名编码 | CP932（日文 Shift-JIS）；遇到非日文文件名会保留原始字节的可读近似 |
| 其它游戏 / 其它版本 | 未知。请先跑 `verify`，三条不变量都成立才说明结构一致 |

## 安全

`extract` 落盘前会把归档内路径归一化：去掉 `..`、去掉盘符、禁止绝对路径，
防止恶意归档往系统目录写文件（zip-slip 类问题）。归档内路径一律视为相对
输出目录的相对路径。

## 免责声明

本工具**只解析你自己提供的本地归档文件的结构，不包含、不下载、不分发任何游戏资源**。

请仅用于：

- 备份你合法拥有的游戏里的资源；
- 提取你自己创作并打包过的素材；
- 对文件格式做研究、写兼容工具。

`.nsa` 里装的内容（剧本、美术、音乐）著作权归各游戏的原作者 / 发行商 / 汉化组所有，
本工具不提供任何使用授权。请勿将导出的资源用于商业用途或公开再分发。

## 许可

代码以 [MIT](LICENSE) 释出。`FORMAT.md` 的格式说明同样以 MIT 释出，欢迎引用。
