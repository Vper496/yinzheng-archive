"""语料快照对账脚本（蒋宇翔 · data/laws/raw）。

核验 data/laws/raw/chinese-law-corpus-ce5e48b 快照与上游声明一致：
laws=412（index 对账）、guiding-cases=278、gazette-cases=445；--manifest 生成文件级 SHA-256 清单。
只用标准库——快照核验不得依赖任何安装包，保证任何机器可复跑。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

SNAPSHOT = Path(__file__).resolve().parent / "raw" / "chinese-law-corpus-ce5e48b"
EXPECT = {"laws": 412, "guiding-cases": 278, "gazette-cases": 445}
# 各目录自带的对账文件（index/manifest），不计入内容文件数
INDEX_FILES = {"index.json", "manifest.json"}


def _json_files(d: Path) -> list[Path]:
    return sorted(p for p in d.glob("*.json") if p.is_file() and p.name not in INDEX_FILES)


def check_counts(snapshot: Path = SNAPSHOT) -> list[str]:
    """返回违例清单；空列表 = 对账全过。"""
    errors: list[str] = []
    for sub, expect in EXPECT.items():
        files = _json_files(snapshot / sub)
        if len(files) != expect:
            errors.append(f"{sub}/: 文件数 {len(files)} != 预期 {expect}")

    # laws/ 额外对账：index.json 的条目数与 slug 集合必须与实际文件一一对应
    index_path = snapshot / "laws" / "index.json"
    laws = [p for p in _json_files(snapshot / "laws") if p.name != "index.json"]
    if index_path.exists():
        entries = json.loads(index_path.read_text(encoding="utf-8"))
        slugs = {e["slug"] for e in entries}
        stems = {p.stem for p in laws}
        if len(entries) != 412:
            errors.append(f"laws/index.json: 条目数 {len(entries)} != 预期 412")
        if slugs != stems:
            errors.append(
                f"laws/: index slug 与文件名不对账（仅 index 有 {sorted(slugs - stems)[:5]}，"
                f"仅文件有 {sorted(stems - slugs)[:5]}）"
            )
    else:
        errors.append("laws/index.json 缺失")
    return errors


def write_manifest(snapshot: Path = SNAPSHOT, out: Path | None = None) -> Path:
    """生成文件级 SHA-256 清单（相对快照根，便于跨机比对）。"""
    out = out or snapshot.parent / "sha256sums.txt"
    lines = []
    for p in sorted(snapshot.rglob("*")):
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            lines.append(f"{digest}  {p.relative_to(snapshot).as_posix()}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    if not SNAPSHOT.exists():
        print(f"[verify] 快照目录不存在：{SNAPSHOT}", file=sys.stderr)
        return 1
    errors = check_counts()
    for e in errors:
        print(f"[verify] 不一致：{e}", file=sys.stderr)
    if "--manifest" in sys.argv:
        print(f"[verify] SHA-256 清单 → {write_manifest()}")
    if errors:
        return 1
    print(
        f"[verify] 对账全过：laws=412（index 对账含 slug 集合）+ guiding-cases=278 + gazette-cases=445 @ {SNAPSHOT.name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
