"""可复现的合成扫描件 OCR 能力探针；不调用案审模型或真实卷宗。"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

LINES = [
    "合成测试材料：询问笔录（非真实卷宗）",
    "询问时间：2024年3月5日14时30分。",
    "询问地点：某市某单位会议室。",
    "问：请说明收到款项的时间、金额和用途。",
    "答：2024年3月7日收到79.5万元，分三笔转入。",
    "第一笔260000元，第二笔265000元，第三笔270000元。",
    "合同编号HT-2024-001，凭证编号A001。",
    "资金总额795000.00元，另有手续费125.50元。",
    "本材料仅用于测试文字识别，不作为案件证据。",
]
FIELDS = [
    "2024年3月5日",
    "14时30分",
    "2024年3月7日",
    "79.5万元",
    "260000元",
    "265000元",
    "270000元",
    "HT-2024-001",
    "795000.00元",
    "125.50元",
]


def normalize(text: str) -> str:
    # 只排除布局空白，不将易混淆数字、标点或汉字视为相同。
    return "".join(text.split())


def distance(left: str, right: str) -> int:
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        nxt = [i]
        for j, b in enumerate(right, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (a != b)))
        row = nxt
    return row[-1]


def generate(folder: Path, font_path: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    specs = []

    def emit(name: str, image: Image.Image, expected: str, fields: list[str], dpi: int = 300):
        image.save(folder / f"{name}.png")
        image.convert("RGB").save(folder / f"{name}.pdf", resolution=dpi)
        specs.append(
            {
                "name": name,
                "expected": expected,
                "fields": fields,
                "pdf_sha256": hashlib.sha256((folder / f"{name}.pdf").read_bytes()).hexdigest(),
            }
        )

    def page(size: int = 42) -> Image.Image:
        image = Image.new("RGB", (2480, 3508), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(font_path), size)
        for i, line in enumerate(LINES):
            draw.text((180, 250 + i * 115), line, font=font, fill="black")
        return image

    base = page()
    expected = "\n".join(LINES)
    emit("01_clear_300dpi", base, expected, FIELDS)
    emit("02_small_font", page(26), expected, FIELDS)
    emit("03_low_resolution_75dpi", base.resize((620, 877)), expected, FIELDS, dpi=75)
    emit("04_blurred", base.filter(ImageFilter.GaussianBlur(2.2)), expected, FIELDS)
    emit(
        "05_skew_3deg",
        base.rotate(3, resample=Image.Resampling.BICUBIC, fillcolor="white"),
        expected,
        FIELDS,
    )
    emit("06_rotated_90deg", base.rotate(90, expand=True), expected, FIELDS)

    table = Image.new("RGB", (2480, 3508), "white")
    draw = ImageDraw.Draw(table)
    font = ImageFont.truetype(str(font_path), 42)
    rows = [
        ("序号", "日期", "金额", "摘要"),
        ("1", "2024年3月5日", "260000.00元", "合同款"),
        ("2", "2024年3月6日", "265000.00元", "服务费"),
        ("3", "2024年3月7日", "270000.00元", "尾款"),
        ("合计", "2024年3月7日", "795000.00元", "三笔合计"),
    ]
    xs = [140, 420, 1120, 1820, 2350]
    for i, row in enumerate(rows):
        y = 350 + i * 140
        for j, text in enumerate(row):
            draw.text((xs[j] + 20, y + 40), text, font=font, fill="black")
        draw.line([(xs[0], y), (xs[-1], y)], fill="black", width=3)
    bottom = 350 + len(rows) * 140
    draw.line([(xs[0], bottom), (xs[-1], bottom)], fill="black", width=3)
    for x in xs:
        draw.line([(x, 350), (x, bottom)], fill="black", width=3)
    emit(
        "07_table",
        table,
        "\n".join("\t".join(row) for row in rows),
        ["2024年3月5日", "260000.00元", "265000.00元", "270000.00元", "795000.00元"],
    )

    columns = Image.new("RGB", (2480, 3508), "white")
    draw = ImageDraw.Draw(columns)
    left = [
        "左栏：材料来源",
        "合同编号HT-2024-001",
        "日期2024年3月5日",
        "收款人：甲某",
        "用途：合同款",
    ]
    right = [
        "右栏：付款记录",
        "凭证编号A001",
        "日期2024年3月7日",
        "金额795000.00元",
        "手续费125.50元",
    ]
    for x, lines in [(180, left), (1300, right)]:
        for i, text in enumerate(lines):
            draw.text((x, 300 + i * 120), text, font=font, fill="black")
    emit(
        "08_two_columns",
        columns,
        "\n".join(left + right),
        ["HT-2024-001", "A001", "2024年3月5日", "2024年3月7日", "795000.00元", "125.50元"],
    )
    (folder / "samples.json").write_text(
        json.dumps(
            {
                "font": font_path.name,
                "scope": "synthetic printed pages; no handwriting or real dossier",
                "samples": specs,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def evaluate(folder: Path, out: Path) -> None:
    from app.config import _load_env_file
    from app.ingest.pdf import parse_pdf

    _load_env_file()
    if out.exists():
        raise FileExistsError(f"结果文件已存在，请使用新路径：{out}")
    definitions = json.loads((folder / "samples.json").read_text(encoding="utf-8"))
    results = []
    for index, sample in enumerate(definitions["samples"], 1):
        path = folder / f"{sample['name']}.pdf"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["pdf_sha256"]
        start = time.perf_counter()
        error = None
        try:
            materials = parse_pdf(path, "A", index)
            actual = "".join(m.text for m in materials)
            pages = sorted({m.page for m in materials})
        except Exception as exc:
            actual, pages = "", []
            error = str(exc)
        expected_norm, actual_norm = normalize(sample["expected"]), normalize(actual)
        edits = distance(expected_norm, actual_norm)
        present = [f for f in sample["fields"] if normalize(f) in actual_norm]
        result = {
            "name": sample["name"],
            "elapsed_s": round(time.perf_counter() - start, 3),
            "expected_chars": len(expected_norm),
            "edit_distance": edits,
            "character_error_rate": round(edits / len(expected_norm), 4),
            "fields_exact": len(present),
            "fields_total": len(sample["fields"]),
            "missing_or_changed_fields": [f for f in sample["fields"] if f not in present],
            "pages": pages,
            "error": error,
            "actual_text": actual,
            "expected_text": sample["expected"],
            "pdf_sha256": sample["pdf_sha256"],
        }
        results.append(result)
        print(
            json.dumps(
                {
                    k: result[k]
                    for k in [
                        "name",
                        "elapsed_s",
                        "character_error_rate",
                        "fields_exact",
                        "fields_total",
                        "error",
                    ]
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    report = {
        "platform": platform.platform(),
        "versions": {m: importlib.metadata.version(m) for m in ["pypdf", "pypdfium2", "Pillow"]},
        "metric": "Levenshtein character error rate after whitespace removal; punctuation retained",
        "limitations": "8 synthetic printed pages, one font; not a real-world accuracy estimate; reading order included in CER",
        "results": results,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.generate:
        generate(args.samples, args.font)
    else:
        if args.out is None:
            parser.error("--out is required for evaluation")
        evaluate(args.samples, args.out)
