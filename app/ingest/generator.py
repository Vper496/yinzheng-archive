"""docx 合成生成器（P0-4 尾巴）：materials.json → 一组真 Word 卷宗文件。

与 parser.parse_docx 互为逆变换：generate → parse 还原出同一组 Material
（material_id 按 D18 **数值等价**对账——原案例 padded 编号 A-01-001 与回读规范形 A-1-1 等价；
text/doc_type 逐字一致；title 以文件名主干为准——文件名带编号
前缀时与原 title 不逐字相同，属卷宗现实；meta 为解析侧加权槽位，以
materials.json 为准，不参与还原创比）。
纪律（D18）：段落按 seq **数值**排序，禁一切 material_id/seq 字符串排序。

用法：
  python -m app.ingest.generator data/cases/A/materials.json [--out DIR]
  python -m app.ingest.generator --all            # 生成 A/B/C 三案例到各自 docx/
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from docx import Document

from .parser import parse_docx

CASES_ROOT = Path("data/cases")


def generate_docx(materials: list[dict], out_dir: str | Path) -> list[Path]:
    """一组 Material dict → 按 source_file 分组，每组一个 docx。返回生成路径。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    by_doc: dict[str, list[dict]] = {}
    for m in materials:
        by_doc.setdefault(m["source_file"], []).append(m)
    written: list[Path] = []
    for source_file in sorted(by_doc):
        group = sorted(by_doc[source_file], key=lambda m: m["seq"])  # seq 数值序（D18）
        doc = Document()
        for m in group:
            doc.add_paragraph(m["text"])
        path = out_dir / Path(source_file).name
        doc.save(str(path))
        written.append(path)
    return written


def generate_case(materials_json: str | Path, out_dir: str | Path | None = None) -> list[Path]:
    """案例级入口：materials.json → out_dir（默认 data/cases/{case_id}/docx/）。"""
    materials_json = Path(materials_json)
    materials = json.loads(materials_json.read_text(encoding="utf-8"))
    if out_dir is None:
        out_dir = materials_json.parent / "docx"
    return generate_docx(materials, out_dir)


def roundtrip_verify(materials_json: str | Path, out_dir: str | Path | None = None) -> list[str]:
    """生成→解析→与原 materials 对账。返回差异清单（空=完全一致）。

    比对 material_id / text / doc_type（title 主干差异不报——文件名编号前缀属正常）。
    """
    materials_json = Path(materials_json)
    materials = json.loads(materials_json.read_text(encoding="utf-8"))
    case_id = materials[0]["case_id"]
    if out_dir is None:
        out_dir = materials_json.parent / "docx"

    by_doc: dict[str, list[dict]] = {}
    for m in materials:
        by_doc.setdefault(m["source_file"], []).append(m)

    diffs: list[str] = []
    for source_file, group in by_doc.items():
        doc_seq = int(group[0]["material_id"].split("-")[1])
        path = Path(out_dir) / Path(source_file).name
        if not path.exists():
            diffs.append(f"缺文件：{path}")
            continue
        # 显式传 doc_type：不依赖文件名猜测，逆变换口径唯一
        parsed = parse_docx(path, case_id, doc_seq, doc_type=group[0]["doc_type"])
        expected = sorted(group, key=lambda m: m["seq"])
        if len(parsed) != len(expected):
            diffs.append(f"{source_file}：段数 {len(parsed)} ≠ {len(expected)}")
            continue
        for orig, got in zip(expected, parsed, strict=True):
            # D18：编号不定长，padded（A-01-001）与 unpadded（A-1-1）数值等价即一致
            o_seg = [int(x) for x in orig["material_id"].split("-")[1:]]
            g_seg = [int(x) for x in got.material_id.split("-")[1:]]
            if o_seg != g_seg:
                diffs.append(f"{source_file}：编号 {orig['material_id']} → {got.material_id}")
            if orig["text"] != got.text:
                diffs.append(f"{source_file}：原文不一致 @ {got.material_id}")
            if orig["doc_type"] != got.doc_type:
                diffs.append(f"{source_file}：类型 {orig['doc_type']} → {got.doc_type}")
    return diffs


def main() -> None:
    ap = argparse.ArgumentParser(prog="印证·案例docx生成器")
    ap.add_argument("materials", nargs="?", help="materials.json 路径（或用 --all）")
    ap.add_argument("--all", action="store_true", help="生成 A/B/C 三案例")
    ap.add_argument("--out", default=None, help="输出目录（默认 data/cases/{id}/docx/）")
    args = ap.parse_args()

    targets: list[Path] = []
    if args.all:
        targets = [CASES_ROOT / c / "materials.json" for c in ("A", "B", "C")]
    elif args.materials:
        targets = [Path(args.materials)]
    else:
        ap.error("请给 materials.json 路径或 --all")

    for mj in targets:
        if not mj.exists():
            print(f"[skip] {mj} 不存在")
            continue
        written = generate_case(mj, args.out)
        diffs = roundtrip_verify(mj, args.out)
        status = "✅ 逆变换对账全过" if not diffs else f"⚠️ {len(diffs)} 处差异"
        print(f"[{mj.parent.name}] 生成 {len(written)} 个 docx → {written[0].parent if written else '-'} ｜ {status}")
        for d in diffs[:10]:
            print(f"    {d}")


if __name__ == "__main__":
    main()
